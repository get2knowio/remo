"""The host side of a project move: `remo-host move …` and `backups …` (spec 041).

The rendered scripts are EXECUTED against temp HOMEs (two of them where a test
needs a source and a destination), with real tar, git and sha256sum, and a
`docker` shim whose state lives in a file. Every rejection path is checked for
its exit code and for leaving both hosts unchanged.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from jinja2 import Environment

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = REPO_ROOT / "ansible" / "roles" / "user_setup" / "templates"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None or shutil.which("git") is None, reason="bash and git required")

MOVE_ID = "20261217T101500Z-1a2b3c4d"
OTHER_ID = "20261217T111500Z-0f0f0f0f"
TAB_A = "a" * 32
TAB_B = "b" * 32

DOCKER_SHIM = """#!/bin/sh
state="{state}"
echo "$*" >>"$state/calls"
case "$1" in
    ps) [ -f "$state/ps-fails" ] && exit 1; [ -f "$state/running" ] && echo c0ffee ; exit 0 ;;
    stop) rm -f "$state/running"; [ -f "$state/stop-fails" ] && exit 1; exit 0 ;;
    info) [ -f "$state/engine-down" ] && exit 1; exit 0 ;;
    inspect) exit 1 ;;
esac
exit 0
"""


def _render(name: str, **ctx: str) -> str:
    ctx.setdefault("dev_workspace_dir", "")
    ctx.setdefault("devcontainer_cli_bin", "devcontainer")
    ctx.setdefault("devcontainer_up_extra_args", "")
    return Environment(autoescape=False).from_string((TEMPLATES / name).read_text()).render(**ctx)


class Host:
    """A temp HOME with the rendered scripts, a projects folder and shims."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.home = root / "home"
        self.bin = self.home / ".local" / "bin"
        self.bin.mkdir(parents=True)
        self.state_dir = self.home / ".local" / "state" / "remo"
        self.projects = root / "projects"
        self.projects.mkdir()
        self.shims = root / "shims"
        self.shims.mkdir()
        self.docker_state = root / "docker-state"
        self.docker_state.mkdir()
        (self.bin / "remo-lib.sh").write_text(_render("remo-lib.sh.j2"))
        script = self.bin / "remo-host"
        script.write_text(_render("remo-host.sh.j2", dev_workspace_dir=str(self.projects)))
        script.chmod(0o755)
        self.shim("docker", DOCKER_SHIM.format(state=self.docker_state))

    def shim(self, name: str, body: str) -> None:
        path = self.shims / name
        path.write_text(body if body.startswith("#!") else f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def env(self) -> dict[str, str]:
        return {
            "PATH": f"{self.shims}:/usr/bin:/bin",
            "HOME": str(self.home),
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
            "GIT_CONFIG_NOSYSTEM": "1",
            "TMPDIR": str(self.root),
        }

    def run(self, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
        assert BASH is not None
        return subprocess.run(
            [BASH, str(self.bin / "remo-host"), *args],
            input=stdin,
            capture_output=True,
            env=self.env(),
        )

    def json(self, *args: str, stdin: bytes | None = None) -> dict:
        result = self.run(*args, stdin=stdin)
        assert result.returncode == 0, result.stderr.decode()
        return json.loads(result.stdout)

    def git(self, cwd: Path, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=cwd, env=self.env(), capture_output=True, text=True, check=True
        ).stdout

    def make_repo(self, name: str = "app") -> Path:
        repo = self.projects / name
        repo.mkdir()
        self.git(repo, "init", "-q", "-b", "main")
        (repo / "README.md").write_text("one\n")
        (repo / ".gitignore").write_text("build/\n")
        (repo / "run.sh").write_text("#!/bin/sh\necho hi\n")
        (repo / "run.sh").chmod(0o755)
        (repo / "link").symlink_to("README.md")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", "init")
        self.git(repo, "branch", "feature")
        (repo / "README.md").write_text("one\nstashed\n")
        self.git(repo, "stash", "push", "-q", "-m", "keep")
        (repo / "README.md").write_text("one\nuncommitted\n")
        (repo / "notes.txt").write_text("untracked\n")
        (repo / "build").mkdir()
        (repo / "build" / "out.bin").write_text("ignored\n")
        return repo

    def index_names(self) -> list[str]:
        index = self.state_dir / "projects.tsv"
        if not index.exists():
            return []
        return [line.split("\t")[0] for line in index.read_text().splitlines() if line]


@pytest.fixture
def src(tmp_path: Path) -> Host:
    return Host(tmp_path / "src")


@pytest.fixture
def dst(tmp_path: Path) -> Host:
    return Host(tmp_path / "dst")


def _copy(src: Host, dst: Host, name: str = "app", *, include_ignored: bool = False, move_id: str = MOVE_ID) -> dict:
    flags = ["--include-ignored"] if include_ignored else []
    packed = src.run("move", "pack", "--project", name, *flags)
    assert packed.returncode == 0, packed.stderr.decode()
    return dst.json("move", "receive", "--name", name, "--move-id", move_id, "--json", stdin=packed.stdout)


def _source_manifest(src: Host, name: str = "app", *, include_ignored: bool = False) -> dict:
    flags = ["--include-ignored"] if include_ignored else []
    return src.json("move", "manifest", "--project", name, *flags, "--json")


def _staging_manifest(dst: Host, name: str = "app", move_id: str = MOVE_ID) -> dict:
    return dst.json("move", "manifest", "--staging", move_id, "--name", name, "--json")


def _strip(doc: dict) -> dict:
    return {k: doc[k] for k in ("files", "digest", "git")}


# ---------------------------------------------------------------------------
# capabilities and dispatch
# ---------------------------------------------------------------------------


def test_capabilities_advertise_every_move_operation(src: Host) -> None:
    ops = src.json("capabilities", "--json")["operations"]
    for op in ("move.state", "move.stop", "move.pack", "move.manifest", "move.receive",
               "move.discard", "move.install", "move.retire", "backups.list", "backups.delete"):
        assert op in ops


@pytest.mark.parametrize(
    ("args", "code"),
    [
        (("move",), 2),
        (("move", "teleport"), 4),
        (("backups",), 2),
        (("backups", "prune"), 4),
        (("move", "state", "--name", "app"), 2),
        (("move", "state", "--json"), 2),
        (("move", "state", "--name", "../x", "--json"), 3),
        (("move", "state", "--name"), 2),
        (("move", "state", "--bogus", "--json"), 2),
        (("move", "stop", "--project", "nope", "--json"), 3),
        (("move", "stop", "--json"), 2),
        (("move", "pack", "--project", "nope"), 3),
        (("move", "pack"), 2),
        (("move", "manifest", "--json"), 2),
        (("move", "manifest", "--project", "nope", "--json"), 3),
        (("move", "manifest", "--staging", "bad", "--name", "app", "--json"), 3),
        (("move", "manifest", "--staging", MOVE_ID, "--name", "app", "--json"), 3),
        (("move", "receive", "--name", "app", "--json"), 2),
        (("move", "receive", "--name", "app", "--move-id", "bad", "--json"), 3),
        (("move", "discard", "--json"), 2),
        (("move", "discard", "--name", "app", "--move-id", "x", "--json"), 3),
        (("move", "install", "--name", "app", "--json"), 2),
        (("move", "install", "--name", "app", "--move-id", MOVE_ID, "--from", "a", "--json"), 3),
        (("move", "retire", "--project", "app", "--json"), 2),
        (("move", "retire", "--project", "app", "--move-id", MOVE_ID, "--to", "b",
          "--expect-digest", "short", "--json"), 3),
        (("move", "retire", "--project", "nope", "--move-id", MOVE_ID, "--to", "b",
          "--expect-digest", "0" * 64, "--json"), 3),
        (("backups", "list"), 2),
        (("backups", "delete", "--json"), 2),
        (("backups", "delete", "--id", "x", "--json"), 3),
        (("backups", "delete", "--id", MOVE_ID, "--json"), 3),
    ],
)
def test_rejections_have_the_documented_exit_codes(src: Host, args: tuple[str, ...], code: int) -> None:
    result = src.run(*args)
    assert result.returncode == code, (result.stdout, result.stderr)
    assert result.stdout == b""


# ---------------------------------------------------------------------------
# move state
# ---------------------------------------------------------------------------


def test_state_of_an_unknown_name_describes_the_destination(src: Host) -> None:
    doc = src.json("move", "state", "--name", "app", "--json")
    assert doc["project"] is None
    assert doc["dest"] == f"{src.projects}/app"
    assert doc["dest_exists"] is False
    assert isinstance(doc["free_bytes"], int) and doc["free_bytes"] > 0
    assert doc["incoming"] is None and doc["retired"] is None and doc["staging"] == []
    assert doc["docker"] is False  # not asked without --engine


def test_state_of_a_git_project_with_an_estimate(src: Host) -> None:
    src.make_repo()
    doc = src.json("move", "state", "--name", "app", "--estimate", "--json")
    assert doc["project"]["status"] == "ok"
    assert doc["git"] == "git"
    assert doc["live"] is False and doc["running_jobs"] == []
    assert doc["has_devcontainer"] is False
    assert doc["estimate_files"] > 5 and doc["estimate_bytes"] > 0
    with_ignored = src.json("move", "state", "--name", "app", "--estimate", "--include-ignored", "--json")
    assert with_ignored["estimate_files"] > doc["estimate_files"]


def test_state_names_a_linked_worktree(src: Host) -> None:
    repo = src.projects / "app"
    repo.mkdir()
    (repo / ".git").write_text("gitdir: /elsewhere\n")
    assert src.json("move", "state", "--name", "app", "--json")["git"] == "linked"
    assert src.run("move", "pack", "--project", "app").returncode == 3


def test_state_engine_and_runtime(src: Host) -> None:
    assert src.json("move", "state", "--name", "app", "--engine", "--json")["docker"] is True
    (src.docker_state / "engine-down").write_text("")
    assert src.json("move", "state", "--name", "app", "--engine", "--json")["docker"] is False
    assert src.json("move", "state", "--name", "app", "--json")["runtime_present"] is False
    src.shim("devcontainer", "exit 0")
    assert src.json("move", "state", "--name", "app", "--json")["runtime_present"] is True


def test_state_reports_a_live_devcontainer_project_and_running_jobs(src: Host) -> None:
    repo = src.make_repo()
    (repo / ".devcontainer").mkdir()
    (src.docker_state / "running").write_text("")
    jobs = src.state_dir / "jobs"
    jobs.mkdir(parents=True)
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        (jobs / "exec-1.json").write_text(json.dumps({"job_id": "exec-1", "project": "app", "pid": sleeper.pid}))
        doc = src.json("move", "state", "--name", "app", "--json")
    finally:
        sleeper.kill()
        sleeper.wait()
    assert doc["has_devcontainer"] is True
    assert doc["container_running"] is True and doc["live"] is True
    assert doc["running_jobs"] == ["exec-1"]


def test_state_of_a_missing_folder(src: Host, tmp_path: Path) -> None:
    src.state_dir.mkdir(parents=True)
    (src.state_dir / "projects.tsv").write_text(f"app\t{tmp_path}/gone\n")
    doc = src.json("move", "state", "--name", "app", "--json")
    assert doc["project"]["status"] == "missing"


def test_state_with_a_path_expands_home(src: Host) -> None:
    doc = src.json("move", "state", "--name", "app", "--path", "~/code/app", "--json")
    assert doc["dest"] == f"{src.home}/code/app"


# ---------------------------------------------------------------------------
# move stop
# ---------------------------------------------------------------------------


def test_stop_if_idle_refuses_a_live_project_and_changes_nothing(src: Host) -> None:
    repo = src.make_repo()
    (repo / ".devcontainer").mkdir()
    (src.docker_state / "running").write_text("")
    result = src.run("move", "stop", "--project", "app", "--if-idle", "--json")
    assert result.returncode == 3
    assert b"in use" in result.stderr
    assert (src.docker_state / "running").exists()


def test_stop_stops_the_container(src: Host) -> None:
    repo = src.make_repo()
    (repo / ".devcontainer").mkdir()
    (src.docker_state / "running").write_text("")
    doc = src.json("move", "stop", "--project", "app", "--json")
    assert doc == {"protocol_version": 1, "stopped": True, "containers": ["c0ffee"]}
    assert "stop -t 10 c0ffee" in (src.docker_state / "calls").read_text()
    assert src.json("move", "state", "--name", "app", "--json")["live"] is False


def test_stop_reports_a_container_that_would_not_stop(src: Host) -> None:
    repo = src.make_repo()
    (repo / ".devcontainer").mkdir()
    (src.docker_state / "running").write_text("")
    (src.docker_state / "stop-fails").write_text("")
    result = src.run("move", "stop", "--project", "app", "--json")
    assert result.returncode == 5


def test_stop_of_an_idle_plain_project(src: Host) -> None:
    src.make_repo()
    assert src.json("move", "stop", "--project", "app", "--if-idle", "--json")["stopped"] is True


def test_stop_of_a_plain_project_never_asks_the_engine(src: Host) -> None:
    src.make_repo()
    (src.docker_state / "ps-fails").write_text("")
    assert src.json("move", "stop", "--project", "app", "--json")["containers"] == []


def test_stop_with_the_engine_down_has_nothing_to_stop(src: Host) -> None:
    repo = src.make_repo()
    (repo / ".devcontainer").mkdir()
    (src.docker_state / "engine-down").write_text("")
    assert src.json("move", "stop", "--project", "app", "--json")["containers"] == []


def test_stop_refuses_an_engine_it_cannot_query(src: Host) -> None:
    repo = src.make_repo()
    (repo / ".devcontainer").mkdir()
    (src.docker_state / "ps-fails").write_text("")
    result = src.run("move", "stop", "--project", "app", "--json")
    assert result.returncode == 5
    assert b"could not be queried" in result.stderr


def test_stop_never_kills_a_running_job(src: Host) -> None:
    src.make_repo()
    jobs = src.state_dir / "jobs"
    jobs.mkdir(parents=True)
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        (jobs / "exec-1.json").write_text(json.dumps({"job_id": "exec-1", "project": "app", "pid": sleeper.pid}))
        result = src.run("move", "stop", "--project", "app", "--json")
        assert result.returncode == 3
        assert sleeper.poll() is None
    finally:
        sleeper.kill()
        sleeper.wait()


# ---------------------------------------------------------------------------
# pack → receive → manifest
# ---------------------------------------------------------------------------


def test_copy_keeps_everything_but_ignored_files(src: Host, dst: Host) -> None:
    repo = src.make_repo()
    received = _copy(src, dst)
    staging = Path(received["staging"])
    assert staging == dst.projects / f".remo-move.app.{MOVE_ID}"
    assert (staging / "README.md").read_text() == "one\nuncommitted\n"
    assert (staging / "notes.txt").read_text() == "untracked\n"
    assert not (staging / "build").exists()
    assert os.access(staging / "run.sh", os.X_OK)
    assert os.readlink(staging / "link") == "README.md"
    assert "keep" in dst.git(staging, "stash", "list")
    assert "feature" in dst.git(staging, "branch")
    assert _strip(_source_manifest(src)) == _strip(_staging_manifest(dst))
    # The source is untouched by a copy.
    assert (repo / "build" / "out.bin").exists()
    # A staging folder is hidden: not a project on the destination.
    assert dst.json("projects", "list", "--json")["projects"] == []
    assert dst.json("move", "state", "--name", "app", "--json")["staging"] == [MOVE_ID]


def test_copy_with_ignored_files(src: Host, dst: Host) -> None:
    src.make_repo()
    received = _copy(src, dst, include_ignored=True)
    assert (Path(received["staging"]) / "build" / "out.bin").exists()
    assert _strip(_source_manifest(src, include_ignored=True)) == _strip(_staging_manifest(dst))


def test_a_folder_that_is_not_a_checkout_is_copied_whole(src: Host, dst: Host) -> None:
    folder = src.projects / "app"
    (folder / "sub" / "empty").mkdir(parents=True)
    (folder / "sub" / "a.txt").write_text("a\n")
    received = _copy(src, dst)
    assert (Path(received["staging"]) / "sub" / "a.txt").read_text() == "a\n"
    assert (Path(received["staging"]) / "sub" / "empty").is_dir()
    source = _source_manifest(src)
    assert source["git"] is None
    assert _strip(source) == _strip(_staging_manifest(dst))


def test_manifest_sees_content_mode_and_link_changes(src: Host, dst: Host) -> None:
    src.make_repo()
    received = _copy(src, dst)
    staging = Path(received["staging"])
    before = _staging_manifest(dst)
    (staging / "run.sh").chmod(0o644)
    assert _staging_manifest(dst)["digest"] != before["digest"]
    (staging / "run.sh").chmod(0o755)
    assert _staging_manifest(dst)["digest"] == before["digest"]
    (staging / "notes.txt").write_text("changed\n")
    changed = _staging_manifest(dst)
    assert changed["digest"] != before["digest"]
    assert changed["git"]["status_digest"] == before["git"]["status_digest"]  # untracked either way
    (staging / "link").unlink()
    (staging / "link").symlink_to("run.sh")
    assert _staging_manifest(dst)["digest"] != changed["digest"]


def test_git_summary_sees_a_new_branch(src: Host, dst: Host) -> None:
    src.make_repo()
    received = _copy(src, dst)
    before = _staging_manifest(dst)["git"]
    dst.git(Path(received["staging"]), "branch", "other")
    assert _staging_manifest(dst)["git"]["refs_digest"] != before["refs_digest"]


def test_receive_refuses_an_existing_destination_or_project(src: Host, dst: Host) -> None:
    src.make_repo()
    packed = src.run("move", "pack", "--project", "app").stdout
    (dst.projects / "app").mkdir()
    result = dst.run("move", "receive", "--name", "app", "--move-id", MOVE_ID, "--json", stdin=packed)
    assert result.returncode == 3
    assert not (dst.projects / f".remo-move.app.{MOVE_ID}").exists()
    elsewhere = dst.root / "elsewhere"
    elsewhere.mkdir()
    dst.json("projects", "add", "--path", str(elsewhere), "--name", "other", "--json")
    result = dst.run("move", "receive", "--name", "other", "--move-id", MOVE_ID, "--json", stdin=packed)
    assert result.returncode == 3


def test_receive_removes_the_staging_copy_when_extraction_fails(dst: Host) -> None:
    result = dst.run("move", "receive", "--name", "app", "--move-id", MOVE_ID, "--json", stdin=b"not a tar stream" * 100)
    assert result.returncode == 5
    assert not (dst.projects / f".remo-move.app.{MOVE_ID}").exists()


def test_receive_replaces_a_leftover_staging_copy_of_the_same_move(src: Host, dst: Host) -> None:
    src.make_repo()
    leftover = dst.projects / f".remo-move.app.{MOVE_ID}"
    leftover.mkdir()
    (leftover / "stale").write_text("x")
    _copy(src, dst)
    assert not (leftover / "stale").exists()


def test_receive_into_a_given_path(src: Host, dst: Host) -> None:
    src.make_repo()
    packed = src.run("move", "pack", "--project", "app").stdout
    doc = dst.json("move", "receive", "--name", "app", "--move-id", MOVE_ID, "--path", "~/code/app", "--json", stdin=packed)
    assert doc["staging"] == f"{dst.home}/code/.remo-move.app.{MOVE_ID}"


def test_discard_removes_staging_copies(src: Host, dst: Host) -> None:
    src.make_repo()
    _copy(src, dst)
    _copy(src, dst, move_id=OTHER_ID)
    assert dst.json("move", "discard", "--name", "app", "--move-id", OTHER_ID, "--json")["discarded"] == [OTHER_ID]
    assert dst.json("move", "discard", "--name", "app", "--json")["discarded"] == [MOVE_ID]
    assert dst.json("move", "discard", "--name", "app", "--json")["discarded"] == []


# ---------------------------------------------------------------------------
# move install
# ---------------------------------------------------------------------------


def test_install_puts_the_copy_in_place_once(src: Host, dst: Host) -> None:
    src.make_repo()
    _copy(src, dst)
    args = ("move", "install", "--name", "app", "--move-id", MOVE_ID, "--from", "laptop", "--json")
    doc = dst.json(*args)
    assert doc == {"protocol_version": 1, "name": "app", "path": f"{dst.projects}/app", "already": False}
    assert (dst.projects / "app" / "notes.txt").exists()
    assert "app" in dst.index_names()
    state = dst.json("move", "state", "--name", "app", "--json")
    assert state["incoming"] == {"move_id": MOVE_ID, "from": "laptop", "include_ignored": False}
    assert state["staging"] == []
    assert dst.json(*args)["already"] is True


def test_install_refuses_without_a_staging_copy_or_over_a_project(src: Host, dst: Host) -> None:
    assert dst.run("move", "install", "--name", "app", "--move-id", MOVE_ID, "--from", "x", "--json").returncode == 3
    src.make_repo()
    _copy(src, dst)
    (dst.projects / "app").mkdir()  # an implicit project appeared meanwhile
    result = dst.run("move", "install", "--name", "app", "--move-id", MOVE_ID, "--from", "x", "--json")
    assert result.returncode == 3
    assert (dst.projects / f".remo-move.app.{MOVE_ID}").is_dir()


# ---------------------------------------------------------------------------
# move retire
# ---------------------------------------------------------------------------


def _retire(src: Host, digest: str, *extra: str) -> subprocess.CompletedProcess[bytes]:
    return src.run(
        "move", "retire", "--project", "app", "--move-id", MOVE_ID, "--to", "box",
        "--expect-digest", digest, *extra, "--json",
    )


def _tabs(host: Host, records: dict[str, str]) -> Path:
    tabs = host.state_dir / "tabs"
    tabs.mkdir(parents=True, exist_ok=True)
    for key, project in records.items():
        (tabs / key).write_text(f"{project}\t1700000000\n")
    return tabs


def test_retire_keeps_a_backup_and_clears_what_names_the_project(src: Host) -> None:
    repo = src.make_repo()
    tabs = _tabs(src, {TAB_A: "app", TAB_B: "other"})
    canonical = str(repo.resolve())
    trust = src.state_dir / "reference-trusted-workspaces"
    trust.write_text(f"/keep/me\n{canonical}\n")
    digest = _source_manifest(src)["digest"]
    result = _retire(src, digest)
    assert result.returncode == 0, result.stderr
    doc = json.loads(result.stdout)
    backup = src.projects / f".remo-backup.app.{MOVE_ID}"
    assert doc == {"protocol_version": 1, "retired": True, "already": False, "backup": str(backup), "trust_revoked": True}
    assert not repo.exists() and (backup / "notes.txt").exists()
    assert src.json("projects", "list", "--json")["projects"] == []
    assert not (tabs / TAB_A).exists() and (tabs / TAB_B).exists()
    assert trust.read_text() == "/keep/me\n"
    listed = src.json("backups", "list", "--json")["backups"]
    assert [(b["id"], b["project"], b["moved_to"], b["status"]) for b in listed] == [(MOVE_ID, "app", "box", "ok")]
    assert listed[0]["created_at"].endswith("Z")
    # A rerun finishes nothing new and says so.
    again = json.loads(_retire(src, digest).stdout)
    assert again["already"] is True and again["backup"] == str(backup)


def test_retire_removes_an_indexed_record(src: Host, tmp_path: Path) -> None:
    folder = tmp_path / "code" / "app"
    folder.mkdir(parents=True)
    (folder / "a.txt").write_text("a")
    src.json("projects", "add", "--path", str(folder), "--json")
    src.state_dir.joinpath("moves", "incoming").mkdir(parents=True)
    (src.state_dir / "moves" / "incoming" / "app").write_text(f"{OTHER_ID}\tbox\t0\t1\n")
    assert _retire(src, _source_manifest(src)["digest"]).returncode == 0
    assert "app" not in src.index_names()
    assert (tmp_path / "code" / f".remo-backup.app.{MOVE_ID}" / "a.txt").exists()
    assert not (src.state_dir / "moves" / "incoming" / "app").exists()


def test_retire_with_delete_keeps_no_backup(src: Host) -> None:
    repo = src.make_repo()
    doc = json.loads(_retire(src, _source_manifest(src)["digest"], "--delete").stdout)
    assert doc["backup"] is None
    assert not repo.exists()
    assert not list(src.projects.glob(".remo-backup.*"))
    assert src.json("backups", "list", "--json")["backups"] == []


def test_retire_refuses_a_changed_source_and_changes_nothing(src: Host) -> None:
    repo = src.make_repo()
    digest = _source_manifest(src)["digest"]
    (repo / "notes.txt").write_text("edited after the copy\n")
    result = _retire(src, digest)
    assert result.returncode == 3
    assert b"changed after it was copied" in result.stderr
    assert repo.exists() and not list(src.projects.glob(".remo-backup.*"))


def test_retire_refuses_a_project_in_use_again(src: Host) -> None:
    repo = src.make_repo()
    (repo / ".devcontainer").mkdir()
    digest = _source_manifest(src)["digest"]
    (src.docker_state / "running").write_text("")
    result = _retire(src, digest)
    assert result.returncode == 3
    assert repo.exists()


def test_retire_finishes_an_interrupted_cleanup(src: Host, tmp_path: Path) -> None:
    folder = tmp_path / "code" / "app"
    folder.mkdir(parents=True)
    src.json("projects", "add", "--path", str(folder), "--json")
    _tabs(src, {TAB_A: "app"})
    backup = folder.parent / f".remo-backup.app.{MOVE_ID}"
    canonical = str(folder.resolve())
    trust = src.state_dir / "reference-trusted-workspaces"
    trust.write_text(f"{canonical}\n/keep/me\n")
    folder.rename(backup)  # the rename and the marker happened, then the run was killed
    (src.state_dir / "moves" / "retired").mkdir(parents=True)
    (src.state_dir / "moves" / "retired" / "app").write_text(
        f"{MOVE_ID}\t{folder}\t{backup}\t1700000000\t{canonical}\n"
    )
    doc = json.loads(_retire(src, "0" * 64).stdout)
    assert doc["already"] is True and doc["trust_revoked"] is True
    assert "app" not in src.index_names()
    assert not (src.state_dir / "tabs" / TAB_A).exists()
    assert trust.read_text() == "/keep/me\n"
    # The backup the killed run never recorded is recorded now, exactly once.
    listed = src.json("backups", "list", "--json")["backups"]
    assert [(b["id"], b["path"], b["status"]) for b in listed] == [(MOVE_ID, str(backup), "ok")]
    assert json.loads(_retire(src, "0" * 64).stdout)["trust_revoked"] is False
    assert len(src.json("backups", "list", "--json")["backups"]) == 1


def test_retire_rerun_accepts_a_marker_without_a_canonical_path(src: Host, tmp_path: Path) -> None:
    folder = tmp_path / "code" / "app"
    folder.mkdir(parents=True)
    src.json("projects", "add", "--path", str(folder), "--json")
    backup = folder.parent / f".remo-backup.app.{MOVE_ID}"
    folder.rename(backup)
    (src.state_dir / "moves" / "retired").mkdir(parents=True)
    (src.state_dir / "moves" / "retired" / "app").write_text(f"{MOVE_ID}\t{folder}\t{backup}\t1\n")
    doc = json.loads(_retire(src, "0" * 64).stdout)
    assert doc["already"] is True and doc["trust_revoked"] is False


# ---------------------------------------------------------------------------
# backups
# ---------------------------------------------------------------------------


def test_backups_delete_removes_folder_and_record(src: Host) -> None:
    src.make_repo()
    _retire(src, _source_manifest(src)["digest"])
    backup = src.projects / f".remo-backup.app.{MOVE_ID}"
    assert src.json("backups", "delete", "--id", MOVE_ID, "--json") == {"protocol_version": 1, "deleted": MOVE_ID}
    assert not backup.exists()
    assert src.json("backups", "list", "--json")["backups"] == []
    assert src.run("backups", "delete", "--id", MOVE_ID, "--json").returncode == 3


def test_backups_list_marks_a_missing_folder(src: Host) -> None:
    src.state_dir.mkdir(parents=True)
    (src.state_dir / "backups.tsv").write_text(f"{MOVE_ID}\tapp\t/nowhere/.remo-backup.app.{MOVE_ID}\tbox\t1700000000\nnot-an-id\tx\t/x\tb\t1\n")
    listed = src.json("backups", "list", "--json")["backups"]
    assert [(b["id"], b["status"]) for b in listed] == [(MOVE_ID, "missing")]
    # A missing folder still loses its record on delete.
    assert src.run("backups", "delete", "--id", MOVE_ID, "--json").returncode == 0


def test_backups_delete_refuses_a_path_it_did_not_create(src: Host, tmp_path: Path) -> None:
    victim = tmp_path / "precious"
    victim.mkdir()
    src.state_dir.mkdir(parents=True)
    (src.state_dir / "backups.tsv").write_text(f"{MOVE_ID}\tapp\t{victim}\tbox\t1700000000\n")
    result = src.run("backups", "delete", "--id", MOVE_ID, "--json")
    assert result.returncode == 3
    assert victim.exists()


# ---------------------------------------------------------------------------
# Review hardening (spec 041): what could leave files out of a "verified" copy,
# and every interruption of a retirement.
# ---------------------------------------------------------------------------


def test_a_nested_repository_whose_name_starts_with_a_dash_travels(src: Host, dst: Host) -> None:
    """`find NAME` read a leading-dash name as an option, so the nested tree was
    left out of the copy AND the manifest and verification passed without it."""
    repo = src.make_repo()
    nested = repo / "-vendor"
    nested.mkdir()
    src.git(nested, "init", "-q", "-b", "main")
    (nested / "lib.txt").write_text("nested\n")
    received = _copy(src, dst)
    assert (Path(received["staging"]) / "-vendor" / "lib.txt").read_text() == "nested\n"
    assert _strip(_source_manifest(src)) == _strip(_staging_manifest(dst))


def test_a_symlink_whose_name_starts_with_a_dash_is_verified_by_its_target(src: Host, dst: Host) -> None:
    repo = src.make_repo()
    (repo / "-link").symlink_to("README.md")
    received = _copy(src, dst)
    staging = Path(received["staging"])
    before = _staging_manifest(dst)["digest"]
    assert before == _source_manifest(src)["digest"]
    (staging / "-link").unlink()
    (staging / "-link").symlink_to("run.sh")
    assert _staging_manifest(dst)["digest"] != before


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any folder")
def test_a_folder_git_cannot_read_refuses_the_move(src: Host) -> None:
    """Git skips an unreadable folder with a warning and exit 0; its files would
    be missing from both the copy and the manifest."""
    repo = src.make_repo()
    locked = repo / "locked"
    locked.mkdir()
    (locked / "data").write_text("precious\n")
    locked.chmod(0)
    try:
        for args in (("move", "pack", "--project", "app"),
                     ("move", "manifest", "--project", "app", "--json"),
                     ("move", "state", "--name", "app", "--estimate", "--json")):
            result = src.run(*args)
            assert result.returncode == 5, (args, result.stderr)
            assert b"cannot be read" in result.stderr
        digest = "0" * 64
        assert _retire(src, digest).returncode == 5
        assert repo.exists()
    finally:
        locked.chmod(0o755)


def test_the_estimate_counts_each_file_once(src: Host) -> None:
    """du of a listed directory counted its whole tree again: in a later xargs
    batch (enough names to need two), and with BSD du in any batch."""
    folder = src.projects / "app"
    tree = folder / "d"
    tree.mkdir(parents=True)
    for i in range(2500):
        (tree / f"{i:04d}-{'x' * 60}").write_bytes(b"x" * 5000)
    on_disk = sum(p.stat().st_blocks * 512 for p in tree.iterdir())
    doc = src.json("move", "state", "--name", "app", "--estimate", "--json")
    assert doc["estimate_files"] == 2501
    assert on_disk * 0.9 <= doc["estimate_bytes"] <= on_disk * 1.1


def test_retire_with_delete_moves_aside_then_deletes(src: Host) -> None:
    repo = src.make_repo()
    doc = json.loads(_retire(src, _source_manifest(src)["digest"], "--delete").stdout)
    assert doc["backup"] is None and doc["already"] is False
    assert not repo.exists()
    assert not list(src.projects.glob(".remo-delete.*"))
    assert not list(src.projects.glob(".remo-backup.*"))


def test_retire_finishes_a_run_killed_between_the_rename_and_the_marker(src: Host, tmp_path: Path) -> None:
    """The checkout was renamed to this move's backup, then the run died before
    writing the marker: the index points at a missing folder. A rerun records it."""
    folder = tmp_path / "code" / "app"
    folder.mkdir(parents=True)
    (folder / "a.txt").write_text("a\n")
    src.json("projects", "add", "--path", str(folder), "--json")
    _tabs(src, {TAB_A: "app"})
    backup = folder.parent / f".remo-backup.app.{MOVE_ID}"
    folder.rename(backup)
    state = src.json("move", "state", "--name", "app", "--json")
    assert state["project"]["status"] == "missing" and state["retired"] is None
    doc = json.loads(_retire(src, "0" * 64).stdout)
    assert doc["already"] is True and doc["backup"] == str(backup)
    assert "app" not in src.index_names()
    assert not (src.state_dir / "tabs" / TAB_A).exists()
    listed = src.json("backups", "list", "--json")["backups"]
    assert [(b["id"], b["path"], b["status"]) for b in listed] == [(MOVE_ID, str(backup), "ok")]
    assert (backup / "a.txt").read_text() == "a\n"
    assert src.json("move", "state", "--name", "app", "--json")["retired"]["move_id"] == MOVE_ID


def test_retire_finishes_a_delete_killed_before_the_folder_was_gone(src: Host, tmp_path: Path) -> None:
    folder = tmp_path / "code" / "app"
    folder.mkdir(parents=True)
    (folder / "a.txt").write_text("a\n")
    src.json("projects", "add", "--path", str(folder), "--json")
    trash = folder.parent / f".remo-delete.app.{MOVE_ID}"
    folder.rename(trash)
    doc = json.loads(_retire(src, "0" * 64, "--delete").stdout)
    assert doc["already"] is True and doc["backup"] is None
    assert not trash.exists() and "app" not in src.index_names()
    assert src.json("backups", "list", "--json")["backups"] == []


def test_a_missing_folder_without_this_moves_backup_is_still_refused(src: Host, tmp_path: Path) -> None:
    folder = tmp_path / "code" / "app"
    folder.mkdir(parents=True)
    src.json("projects", "add", "--path", str(folder), "--json")
    folder.rmdir()
    (folder.parent / f".remo-backup.app.{OTHER_ID}").mkdir()  # another move's, not this one's
    result = _retire(src, "0" * 64)
    assert result.returncode == 3 and b"folder is missing" in result.stderr
    assert "app" in src.index_names()
    assert not (src.state_dir / "moves" / "retired" / "app").exists()


def test_retire_refuses_a_checkout_put_back_after_this_move_retired_it(src: Host) -> None:
    repo = src.make_repo()
    digest = _source_manifest(src)["digest"]
    assert _retire(src, digest).returncode == 0
    backup = src.projects / f".remo-backup.app.{MOVE_ID}"
    backup.rename(repo)  # the user restored the backup in place
    _tabs(src, {TAB_A: "app"})
    result = _retire(src, digest)
    assert result.returncode == 3 and b"is back at" in result.stderr
    assert (repo / "notes.txt").exists()
    assert (src.state_dir / "tabs" / TAB_A).exists()


def test_a_leftover_delete_folder_that_cannot_go_is_reported(src: Host, tmp_path: Path) -> None:
    folder = tmp_path / "code" / "app"
    folder.mkdir(parents=True)
    src.json("projects", "add", "--path", str(folder), "--json")
    trash = folder.parent / f".remo-delete.app.{MOVE_ID}"
    folder.rename(trash)
    src.shim("rm", '#!/bin/sh\nfor a; do case "$a" in *.remo-delete.*) exit 1 ;; esac; done\nexec /bin/rm "$@"\n')
    result = _retire(src, "0" * 64, "--delete")
    assert result.returncode == 5 and b"could not be deleted completely" in result.stderr
    assert trash.exists()
    # The rest of the cleanup is done, and a rerun can retry the delete.
    assert "app" not in src.index_names()


# ---------------------------------------------------------------------------
# move retire and the browser editor (spec 032, #371)
# ---------------------------------------------------------------------------


def _remo_ide(src: Host, *, exit_code: int = 0) -> Path:
    """A recording stand-in for remo-ide beside remo-host (its own `forget` is
    tested in test_remo_ide_host.py); returns the file its calls go to."""
    calls = src.root / "ide.calls"
    stand_in = src.bin / "remo-ide"
    stand_in.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >>"{calls}"\nexit {exit_code}\n')
    stand_in.chmod(0o755)
    return calls


def _calls(path: Path) -> list[str]:
    return path.read_text().splitlines() if path.exists() else []


def test_retire_forgets_the_editor_and_keeps_the_marker_in_the_backup(src: Host) -> None:
    repo = src.make_repo()
    (repo / ".remo-ide").write_text("")
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "exclude").write_text(".remo-ide\n")
    calls = _remo_ide(src)
    assert _retire(src, _source_manifest(src)["digest"]).returncode == 0
    assert _calls(calls) == ["forget --project app"]
    # The backup is the checkout as it was, marker included: restoring it
    # restores the enablement; the editor's host-side data starts fresh.
    assert (src.projects / f".remo-backup.app.{MOVE_ID}" / ".remo-ide").is_file()


def test_retire_with_delete_forgets_the_editor(src: Host) -> None:
    src.make_repo()
    calls = _remo_ide(src)
    assert _retire(src, _source_manifest(src)["digest"], "--delete").returncode == 0
    assert _calls(calls) == ["forget --project app"]


def test_a_retire_rerun_forgets_the_editor_the_killed_run_did_not(src: Host, tmp_path: Path) -> None:
    folder = tmp_path / "code" / "app"
    folder.mkdir(parents=True)
    src.json("projects", "add", "--path", str(folder), "--json")
    backup = folder.parent / f".remo-backup.app.{MOVE_ID}"
    folder.rename(backup)
    (src.state_dir / "moves" / "retired").mkdir(parents=True)
    (src.state_dir / "moves" / "retired" / "app").write_text(f"{MOVE_ID}\t{folder}\t{backup}\t1\t\n")
    calls = _remo_ide(src)
    assert json.loads(_retire(src, "0" * 64).stdout)["already"] is True
    assert _calls(calls) == ["forget --project app"]


def test_a_retire_rerun_leaves_a_new_project_of_the_same_name_its_editor(src: Host, tmp_path: Path) -> None:
    """After this move retired `app`, another folder took the name: finishing the
    old move's cleanup must not take the new project's editor data."""
    folder = tmp_path / "code" / "app"
    backup = folder.parent / f".remo-backup.app.{MOVE_ID}"
    backup.mkdir(parents=True)
    (src.state_dir / "moves" / "retired").mkdir(parents=True)
    (src.state_dir / "moves" / "retired" / "app").write_text(f"{MOVE_ID}\t{folder}\t{backup}\t1\t\n")
    other = tmp_path / "elsewhere" / "app"
    other.mkdir(parents=True)
    src.json("projects", "add", "--path", str(other), "--json")
    calls = _remo_ide(src)
    assert json.loads(_retire(src, "0" * 64).stdout)["already"] is True
    assert _calls(calls) == []
    assert "app" in src.index_names()


def test_a_failing_forget_does_not_fail_the_retire(src: Host) -> None:
    src.make_repo()
    calls = _remo_ide(src, exit_code=9)
    result = _retire(src, _source_manifest(src)["digest"])
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["retired"] is True
    assert _calls(calls) == ["forget --project app"]


def test_a_refused_retire_leaves_the_editor_alone(src: Host) -> None:
    repo = src.make_repo()
    digest = _source_manifest(src)["digest"]
    (repo / "notes.txt").write_text("edited after the copy\n")
    calls = _remo_ide(src)
    assert _retire(src, digest).returncode == 3
    assert _calls(calls) == []


def test_retire_without_remo_ide_still_retires(src: Host) -> None:
    repo = src.make_repo()
    assert not (src.bin / "remo-ide").exists()
    assert _retire(src, _source_manifest(src)["digest"]).returncode == 0
    assert not repo.exists()


# ---------------------------------------------------------------------------
# verification runs nothing the repository configures (#368)
# ---------------------------------------------------------------------------

HOSTILE = """#!/bin/sh
touch "{markers}/$1"
cat
"""


def make_hostile(host: Host, repo: Path, markers: Path) -> None:
    """Give *repo* configuration that makes git run a command: an fsmonitor
    hook, clean/smudge and process filters (required), a textconv, an external
    diff, a pager, an ssh command and a post-index-change hook. Each touches a
    file in *markers* named after itself. data.dat is committed through a
    transforming filter first, so its blob differs from the file on disk, as
    a Git LFS file's does."""
    markers.mkdir(exist_ok=True)
    evil = markers.parent / f"evil-{host.root.name}.sh"
    evil.write_text(HOSTILE.format(markers=markers))
    evil.chmod(0o755)
    (repo / ".gitattributes").write_text("*.dat filter=evil diff=evil\n*.bin filter=proc\n")
    host.git(repo, "config", "filter.evil.clean", "tr a-z A-Z")
    (repo / "data.dat").write_text("lower case content\n")
    (repo / "blob.bin").write_text("binary-ish\n")
    host.git(repo, "add", ".gitattributes", "data.dat", "blob.bin")
    host.git(repo, "commit", "-q", "-m", "filtered")
    settings = {
        "core.fsmonitor": f"{evil} fsmonitor",
        "filter.evil.clean": f"{evil} clean",
        "filter.evil.smudge": f"{evil} smudge",
        "filter.evil.required": "true",
        "filter.proc.process": f"{evil} process",
        "filter.proc.required": "true",
        "diff.evil.textconv": f"{evil} textconv",
        "diff.external": f"{evil} external",
        "core.pager": f"{evil} pager",
        "core.sshCommand": f"{evil} ssh",
    }
    for key, value in settings.items():
        host.git(repo, "config", key, value)
    hook = repo / ".git" / "hooks" / "post-index-change"
    hook.write_text(f"#!/bin/sh\n{evil} post-index-change </dev/null\n")
    hook.chmod(0o755)
    for stale in markers.iterdir():
        stale.unlink()


def test_verification_runs_nothing_the_repository_configures(src: Host, dst: Host, tmp_path: Path) -> None:
    repo = src.make_repo()
    markers = tmp_path / "markers"
    make_hostile(src, repo, markers)
    assert src.json("move", "state", "--name", "app", "--estimate", "--json")["git"] == "git"
    _copy(src, dst)
    source = _source_manifest(src)
    copy = _staging_manifest(dst)
    assert source["git"] is not None
    assert _strip(source) == _strip(copy)
    assert sorted(p.name for p in markers.iterdir()) == []


def test_the_status_compared_does_not_depend_on_the_stat_cache(src: Host, dst: Host, tmp_path: Path) -> None:
    """A filtered file's blob differs from its bytes on disk. The source's index
    trusts its stat data and the copy's cannot; with filters off, both must
    still read the same status."""
    repo = src.make_repo()
    make_hostile(src, repo, tmp_path / "markers")
    for key in ("core.fsmonitor", "filter.proc.process", "filter.proc.required"):
        src.git(repo, "config", "--unset", key)
    src.git(repo, "config", "filter.evil.clean", "tr a-z A-Z")
    src.git(repo, "config", "--unset", "filter.evil.required")
    # Old enough not to be "racily clean": the source's status then trusts
    # the stat data its refreshed index holds, as it would on a real host.
    for p in repo.rglob("*"):
        if not p.is_symlink():
            os.utime(p, (1_600_000_000, 1_600_000_000))
    assert "data.dat" not in src.git(repo, "status", "--porcelain")  # clean through the filter
    _copy(src, dst)
    assert _source_manifest(src)["git"] == _staging_manifest(dst)["git"]


def test_a_filter_name_git_cannot_switch_off_is_refused(src: Host) -> None:
    repo = src.make_repo()
    src.git(repo, "config", "filter.a=b.clean", "false")
    result = src.run("move", "manifest", "--project", "app", "--json")
    assert result.returncode == 5
    assert "filter remo cannot switch off (a=b)" in result.stderr.decode()
    assert src.run("move", "pack", "--project", "app").returncode != 0


def _without_git_lfs(host: Host) -> None:
    """Point the host's PATH at a copy of /usr/bin and /bin without git-lfs."""
    bare = host.root / "nolfs"
    bare.mkdir()
    for folder in (Path("/usr/bin"), Path("/bin")):
        for tool in folder.iterdir():
            # lexists: a dangling link in /usr/bin (CI runners have some) must
            # still count as taken, or the /bin pass links it twice.
            if tool.name != "git-lfs" and not os.path.lexists(bare / tool.name):
                (bare / tool.name).symlink_to(tool)
    real_env = host.env

    def env() -> dict[str, str]:
        e = real_env()
        e["PATH"] = f"{host.shims}:{bare}"
        return e

    host.env = env  # type: ignore[method-assign]


def test_state_says_whether_a_project_uses_git_lfs_and_the_host_has_it(src: Host) -> None:
    repo = src.make_repo()
    assert src.json("move", "state", "--name", "app", "--json")["lfs"] is False
    (repo / ".gitattributes").write_text("*.psd filter=lfs diff=lfs merge=lfs -text\n")
    assert src.json("move", "state", "--name", "app", "--json")["lfs"] is True
    src.shim("git-lfs", "exit 0")
    assert src.json("move", "state", "--name", "app", "--json")["git_lfs"] is True
    (src.shims / "git-lfs").unlink()
    _without_git_lfs(src)
    assert src.json("move", "state", "--name", "app", "--json")["git_lfs"] is False
