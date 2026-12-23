"""The project-move engine end to end between two real "hosts" (spec 041).

Each host is a temp HOME with the rendered host scripts (tests/unit/
test_host_move_verbs.Host), reached through the same seam production uses — a
command prefix that runs the host-side words in a shell — so every step runs
real tar, git and sha256sum on both ends. Failures are injected at each stage
to prove the source is never retired without a verified copy, and that a
second run finishes the move or reports that it already happened.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import subprocess
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from remo_cli.core.errors import (
    MoveInterruptedError,
    MoveVerificationError,
    OperationFailedError,
    PreconditionError,
    UserAbortedError,
)
from remo_cli.core.tab_records import TabRecordError
from remo_cli.models.host import KnownHost
from remo_cli.providers import project_move
from remo_cli.providers.project_move import MoveOptions, move_project
from tests.unit.test_host_move_verbs import TAB_A, TAB_B, Host, _without_git_lfs, make_hostile

BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None or shutil.which("git") is None, reason="bash and git required")

OLD_TOOLS = """#!/bin/sh
case "$1" in
    capabilities) echo '{"protocol_version":1,"host_tools_version":"old","projects_root":"","operations":["capabilities","projects.list"]}' ;;
    *) echo "remo-host: unsupported subcommand: $1" >&2; exit 4 ;;
esac
"""


class World:
    """Named hosts, their KnownHost entries, and recorders for the seams."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, names: tuple[str, ...]) -> None:
        self.hosts = {n: Host(tmp_path / n) for n in names}
        self.known = {n: KnownHost(type="ssh", name=n, host="127.0.0.1", user="u") for n in names}
        self.prompts: list[str] = []
        self.answer = True
        self.repointed: list[tuple[str, str, str]] = []
        self.progress: list[str] = []
        self.broken: dict[str, list[str]] = {}
        monkeypatch.setattr(project_move, "resolve_host", self.resolve)

    def resolve(self, name: str) -> KnownHost:
        if name not in self.known:
            raise PreconditionError(f"No host named '{name}' is registered.")
        return self.known[name]

    def prefix(self, host: KnownHost) -> list[str]:
        if host.name in self.broken:
            return self.broken[host.name]
        env = self.hosts[host.name].env()
        assert BASH is not None
        return ["env", "-i", *(f"{k}={v}" for k, v in env.items()), BASH, "-c", 'eval "$*"', "remo-test"]

    def confirm(self, prompt: str) -> bool:
        self.prompts.append(prompt)
        return self.answer

    def repoint(self, old: str, project: str, new: str) -> int:
        self.repointed.append((old, project, new))
        return 1

    def move(self, name: str = "app", to: str = "box", **kw: Any) -> project_move.MoveResult:
        repoint = kw.pop("repoint", self.repoint)
        return move_project(
            MoveOptions(name=name, to=to, **kw),
            confirm=self.confirm,
            progress=self.progress.append,
            prefix_for=self.prefix,
            registered=lambda: list(self.known.values()),
            repoint=repoint,
        )

    def __getitem__(self, name: str) -> Host:
        return self.hosts[name]


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return World(tmp_path, monkeypatch, ("laptop", "box"))


def _assert_intact_on_source(world: World, src: str = "laptop", dst: str = "box") -> None:
    """The project is still whole on the source and nothing landed on the destination."""
    s, d = world[src], world[dst]
    repo = s.projects / "app"
    assert (repo / "README.md").read_text() == "one\nuncommitted\n"
    assert "keep" in s.git(repo, "stash", "list")
    assert [p["name"] for p in s.json("projects", "list", "--json")["projects"]] == ["app"]
    assert not list(s.projects.glob(".remo-backup.*"))
    assert d.json("projects", "list", "--json")["projects"] == []
    assert not list(d.projects.glob(".remo-move.*"))


def _assert_moved(world: World, src: str = "laptop", dst: str = "box") -> Path:
    s, d = world[src], world[dst]
    repo = d.projects / "app"
    assert (repo / "README.md").read_text() == "one\nuncommitted\n"
    assert (repo / "notes.txt").read_text() == "untracked\n"
    assert "keep" in d.git(repo, "stash", "list")
    assert "feature" in d.git(repo, "branch")
    assert os.access(repo / "run.sh", os.X_OK)
    assert [p["name"] for p in d.json("projects", "list", "--json")["projects"]] == ["app"]
    assert s.json("projects", "list", "--json")["projects"] == []
    return repo


def _break_call(monkeypatch: pytest.MonkeyPatch, verb: tuple[str, str], *, times: int = 1,
                before: Callable[[], None] | None = None) -> list[int]:
    """Make the next *times* calls of host verb *verb* fail (or run *before* first)."""
    real = project_move._Host.call
    seen = [0]

    def call(self: Any, words: list[str], *, timeout: float | None) -> dict[str, Any]:
        if tuple(words[:2]) == verb and seen[0] < times:
            seen[0] += 1
            if before is not None:
                before()
            else:
                raise OperationFailedError(f"{self.name}: injected failure in {' '.join(verb)}")
        return real(self, words, timeout=timeout)

    monkeypatch.setattr(project_move._Host, "call", call)
    return seen


# ---------------------------------------------------------------------------
# US1: a move keeps every change
# ---------------------------------------------------------------------------


def test_move_keeps_every_change_and_a_backup(world: World) -> None:
    world["laptop"].make_repo()
    tabs = world["laptop"].state_dir / "tabs"
    tabs.mkdir(parents=True)
    (tabs / TAB_A).write_text("app\t1\n")
    (tabs / TAB_B).write_text("other\t1\n")
    result = world.move()
    assert result.outcome == "moved" and result.source == "laptop" and result.target == "box"
    repo = _assert_moved(world)
    assert not (repo / "build").exists()  # ignored output stays behind
    assert result.path == str(repo)
    backup = world["laptop"].projects / f".remo-backup.app.{result.move_id}"
    assert result.backup == str(backup) and (backup / "build" / "out.bin").exists()
    assert world.repointed == [("laptop", "app", "box")]
    assert result.tab_records_repointed == 1
    assert not (tabs / TAB_A).exists() and (tabs / TAB_B).exists()
    assert result.verified is not None and result.verified.files > 5
    assert world.prompts == []  # an idle project needs no confirmation
    backups = project_move.list_backups(world.known["laptop"], prefix_for=world.prefix)
    assert [(b.id, b.project, b.moved_to) for b in backups] == [(result.move_id, "app", "box")]
    doc = result.to_dict()
    assert doc["outcome"] == "moved" and doc["backup"] == {"host": "laptop", "path": str(backup)}
    assert doc["next"] == "remo shell box -p app"
    text = project_move.render_move_result(result)
    assert "Moved app from laptop to box" in text and str(backup) in text
    assert "remo shell box -p app" in text


def test_include_ignored_copies_build_outputs(world: World) -> None:
    world["laptop"].make_repo()
    world.move(include_ignored=True)
    assert (world["box"].projects / "app" / "build" / "out.bin").exists()


def test_a_folder_that_is_not_a_checkout_moves_whole(world: World) -> None:
    folder = world["laptop"].projects / "app"
    (folder / "data").mkdir(parents=True)
    (folder / "data" / "x.csv").write_text("1,2\n")
    result = world.move()
    assert (world["box"].projects / "app" / "data" / "x.csv").read_text() == "1,2\n"
    assert result.verified is not None and result.verified.git is None


def test_move_to_a_given_path(world: World) -> None:
    world["laptop"].make_repo()
    result = world.move(path="~/code/app")
    assert result.path == f"{world['box'].home}/code/app"
    assert (Path(result.path) / "notes.txt").exists()


def test_a_repository_whose_configuration_runs_commands_moves_without_running_them(
    world: World, tmp_path: Path
) -> None:
    """#368: the copy is verified on the destination before anyone approved it
    there; an fsmonitor hook, filters, a textconv, an external diff, a pager,
    an ssh command or a hook in its .git must not run on either host."""
    repo = world["laptop"].make_repo()
    markers = tmp_path / "markers"
    make_hostile(world["laptop"], repo, markers)
    result = world.move()
    _assert_moved(world)
    assert result.verified is not None and result.verified.git is not None
    assert sorted(p.name for p in markers.iterdir()) == []


def test_git_lfs_without_git_lfs_on_the_destination_is_warned_about(world: World) -> None:
    """#368: the move does not need git-lfs (verification runs no filter), so it
    goes ahead, and says what the user will see on the destination."""
    repo = world["laptop"].make_repo()
    (repo / ".gitattributes").write_text("*.psd filter=lfs diff=lfs merge=lfs -text\n")
    _without_git_lfs(world["box"])
    world.move()
    _assert_moved(world)
    warnings = [p for p in world.progress if "Git LFS" in p]
    assert warnings == [
        "Warning: app uses Git LFS, and git-lfs is not installed on box. The files are copied and verified "
        "as they are, but Git on box will show the LFS files as modified until git-lfs is installed there "
        "(then run: git lfs install)."
    ]


def test_git_lfs_on_the_destination_or_no_lfs_is_not_warned_about(world: World) -> None:
    repo = world["laptop"].make_repo()
    world["box"].shim("git-lfs", "exit 0")
    (repo / ".gitattributes").write_text("*.psd filter=lfs -text\n")
    world.move()
    assert not [p for p in world.progress if "Git LFS" in p]
    assert project_move.lfs_warning("app", _state_with(lfs=None), _state_with(git_lfs=False), "box") is None
    assert project_move.lfs_warning("app", _state_with(lfs=False), _state_with(git_lfs=False), "box") is None


def _state_with(**kw: Any) -> project_move.HostMoveState:
    from tests.unit.core.test_project_move import _state

    return _state(**kw)


def test_a_path_under_this_machines_home_is_warned_about(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """#369: `--path ~/x` unquoted reaches remo as this machine's home folder.
    It may be meant, so the move goes ahead, with a warning naming the quote."""
    local_home = tmp_path / "local-home"
    monkeypatch.setenv("HOME", str(local_home))
    world["laptop"].make_repo()
    result = world.move(path=f"{local_home}/code/app")
    assert result.path == f"{local_home}/code/app"
    warnings = [p for p in world.progress if p.startswith("Warning: --path")]
    assert warnings == [
        f"Warning: --path {local_home}/code/app is under this machine's home folder ({local_home}). "
        "If you meant the home folder on box, your shell expanded ~ before remo saw it: quote it, "
        "as in --path '~/code/app'."
    ]


def test_a_quoted_or_unrelated_path_is_not_warned_about(world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "local-home"))
    world["laptop"].make_repo()
    world.move(path="~/code/app")
    assert not [p for p in world.progress if p.startswith("Warning: --path")]
    assert project_move.local_home_path_warning(str(tmp_path / "local-homework" / "x"), "box") is None
    assert project_move.local_home_path_warning("/srv/app", "box") is None


def test_a_path_on_the_local_host_is_not_warned_about(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Moving to this machine, the shell's ~ is the right one."""
    monkeypatch.setenv("HOME", str(tmp_path))
    seen: list[str] = []
    local = KnownHost(type="local", name="local", host="localhost", user="u")
    monkeypatch.setattr(project_move, "resolve_host", lambda name: local)

    class Stop(Exception):
        pass

    def stop(*_a: Any, **_k: Any) -> None:
        raise Stop

    monkeypatch.setattr(project_move._Host, "require", stop)
    with pytest.raises(Stop):
        move_project(
            MoveOptions(name="app", to="local", path=f"{tmp_path}/x"),
            confirm=lambda _p: True,
            progress=seen.append,
            prefix_for=lambda _h: [],
            registered=lambda: [],
            repoint=lambda *_a: 0,
        )
    assert not [p for p in seen if p.startswith("Warning: --path")]


def test_delete_source_asks_and_keeps_no_backup(world: World) -> None:
    world["laptop"].make_repo()
    result = world.move(delete_source=True)
    assert any("Delete app's checkout" in p for p in world.prompts)
    assert result.backup is None and result.source_deleted
    assert not (world["laptop"].projects / "app").exists()
    assert not list(world["laptop"].projects.glob(".remo-backup.*"))
    assert "no backup was kept" in project_move.render_move_result(result)


def test_declining_delete_source_changes_nothing(world: World) -> None:
    world["laptop"].make_repo()
    world.answer = False
    with pytest.raises(UserAbortedError, match="--yes"):
        world.move(delete_source=True)
    _assert_intact_on_source(world)


def test_a_live_project_is_stopped_only_after_confirmation(world: World) -> None:
    repo = world["laptop"].make_repo()
    (repo / ".devcontainer").mkdir()
    world["box"].shim("devcontainer", "exit 0")
    (world["laptop"].docker_state / "running").write_text("")
    world.answer = False
    with pytest.raises(UserAbortedError, match="--yes"):
        world.move()
    assert "is open on laptop" in world.prompts[0] and "dev container is running" in world.prompts[0]
    assert (world["laptop"].docker_state / "running").exists()  # never stopped silently
    _assert_intact_on_source(world)
    world.answer = True
    result = world.move()
    assert not (world["laptop"].docker_state / "running").exists()
    _assert_moved(world)
    assert "builds its dev container" in project_move.render_move_result(result)


# ---------------------------------------------------------------------------
# US2: preflight refusals change nothing
# ---------------------------------------------------------------------------


def test_refuses_a_name_no_host_has(world: World) -> None:
    with pytest.raises(PreconditionError, match="No registered host has a project named app"):
        world.move()
    with pytest.raises(PreconditionError, match="laptop has no project named app"):
        world.move(from_="laptop")


def test_refuses_an_invalid_name(world: World) -> None:
    with pytest.raises(PreconditionError, match="Invalid project name"):
        world.move(name="../x")


def test_refuses_moving_to_the_same_host(world: World) -> None:
    world["laptop"].make_repo()
    with pytest.raises(PreconditionError, match="to itself"):
        world.move(to="laptop", from_="laptop")


def test_refuses_an_unknown_destination(world: World) -> None:
    with pytest.raises(PreconditionError, match="No host named"):
        world.move(to="nope")


def test_refuses_a_name_taken_on_the_destination(world: World) -> None:
    world["laptop"].make_repo()
    (world["box"].projects / "app").mkdir()
    with pytest.raises(PreconditionError, match="already has a project named app"):
        world.move(from_="laptop")
    assert (world["laptop"].projects / "app").exists()


def test_refuses_an_occupied_destination_folder(world: World) -> None:
    world["laptop"].make_repo()
    occupied = world["box"].home / "code" / "app"
    occupied.mkdir(parents=True)
    with pytest.raises(PreconditionError, match="already exists on box"):
        world.move(path="~/code/app")
    _assert_intact_on_source(world)


def test_refuses_too_little_space_and_shows_the_numbers(world: World) -> None:
    world["laptop"].make_repo()
    world["box"].shim("df", 'echo "Filesystem 1024-blocks Used Available Capacity Mounted"; echo "x 10 9 1 90% /"')
    with pytest.raises(PreconditionError, match=r"Not enough space on box: .* is free") as e:
        world.move()
    assert "1.0 KB is free" in str(e.value)
    _assert_intact_on_source(world)


def test_refuses_when_the_destination_engine_is_down(world: World) -> None:
    repo = world["laptop"].make_repo()
    (repo / ".devcontainer").mkdir()
    world["box"].shim("devcontainer", "exit 0")
    (world["box"].docker_state / "engine-down").write_text("")
    with pytest.raises(PreconditionError, match="container engine is not answering"):
        world.move()
    _assert_intact_on_source(world)


def test_refuses_when_the_destination_has_no_runtime(world: World) -> None:
    repo = world["laptop"].make_repo()
    (repo / ".devcontainer").mkdir()
    with pytest.raises(PreconditionError, match="no dev container runtime"):
        world.move()
    _assert_intact_on_source(world)


def test_a_plain_project_does_not_need_an_engine(world: World) -> None:
    world["laptop"].make_repo()
    (world["box"].docker_state / "engine-down").write_text("")
    world.move()
    _assert_moved(world)


@pytest.mark.parametrize("old", ["laptop", "box"])
def test_refuses_hosts_whose_tools_are_too_old(world: World, old: str) -> None:
    world["laptop"].make_repo()
    fake = world[old].bin / "remo-host"
    fake.write_text(OLD_TOOLS)
    with pytest.raises(PreconditionError, match=f"{old}'s host tools are too old.*remo configure {old}"):
        world.move(from_="laptop")


def test_refuses_an_unreachable_host(world: World) -> None:
    world["laptop"].make_repo()
    world.broken["box"] = ["sh", "-c", "echo 'ssh: connect to host box: Connection refused' >&2; exit 255", "x"]
    with pytest.raises(PreconditionError, match="Cannot reach box.*remo doctor box"):
        world.move(from_="laptop")


def test_refuses_while_a_job_runs(world: World) -> None:
    world["laptop"].make_repo()
    jobs = world["laptop"].state_dir / "jobs"
    jobs.mkdir(parents=True)
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        (jobs / "exec-1.json").write_text(f'{{"job_id":"exec-1","project":"app","pid":{sleeper.pid}}}')
        with pytest.raises(PreconditionError, match="remo jobs cancel laptop exec-1"):
            world.move()
    finally:
        sleeper.kill()
        sleeper.wait()
    _assert_intact_on_source(world)


def test_refuses_a_linked_worktree(world: World) -> None:
    folder = world["laptop"].projects / "app"
    folder.mkdir()
    (folder / ".git").write_text("gitdir: /elsewhere\n")
    with pytest.raises(PreconditionError, match="linked Git worktree"):
        world.move(from_="laptop")


def test_refuses_a_missing_folder(world: World, tmp_path: Path) -> None:
    state = world["laptop"].state_dir
    state.mkdir(parents=True)
    (state / "projects.tsv").write_text(f"app\t{tmp_path}/gone\n")
    with pytest.raises(PreconditionError, match="folder is missing on laptop"):
        world.move(from_="laptop")


# ---------------------------------------------------------------------------
# Finding the source
# ---------------------------------------------------------------------------


def test_source_is_found_when_one_host_has_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(tmp_path, monkeypatch, ("laptop", "box", "spare"))
    world["spare"].make_repo()
    result = world.move()
    assert result.source == "spare"


def test_an_unanswering_host_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(tmp_path, monkeypatch, ("laptop", "box", "spare"))
    world["laptop"].make_repo()
    world.broken["spare"] = ["sh", "-c", "exit 255", "x"]
    assert world.move().source == "laptop"
    assert any("spare did not answer" in p for p in world.progress)


def test_two_holders_need_from(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(tmp_path, monkeypatch, ("laptop", "box", "spare"))
    world["laptop"].make_repo()
    world["spare"].make_repo()
    with pytest.raises(PreconditionError, match=r"more than one host \(laptop, spare\).*--from"):
        world.move()


# ---------------------------------------------------------------------------
# US2: verification and interruptions
# ---------------------------------------------------------------------------


def test_a_copy_that_differs_is_discarded_and_nothing_retired(world: World) -> None:
    world["laptop"].make_repo()
    # The destination's tar "loses" a file while extracting.
    world["box"].shim(
        "tar",
        '/usr/bin/tar "$@"; rc=$?; [ "$1" = "-xf" ] && rm -f "$4/notes.txt"; exit $rc',
    )
    with pytest.raises(MoveVerificationError, match="does not match laptop") as e:
        world.move()
    assert e.value.stage == "copied"
    assert "partial copy on box was removed" in str(e.value)
    _assert_intact_on_source(world)


# A destination that extracts every name in NFD, as a Mac's tar does (#369).
NFD_TAR = """#!/bin/sh
/usr/bin/tar "$@"; rc=$?
if [ "$1" = "-xf" ] && [ "$rc" = 0 ]; then
    python3 -c '
import os, sys, unicodedata
for top, dirs, files in os.walk(sys.argv[1], topdown=False):
    for n in dirs + files:
        d = unicodedata.normalize("NFD", n)
        if d != n:
            os.rename(os.path.join(top, n), os.path.join(top, d))
' "$4" || exit 9
fi
exit $rc
"""

CAFE_NFC = unicodedata.normalize("NFC", "caf\u00e9")
CAFE_NFD = unicodedata.normalize("NFD", "caf\u00e9")


def test_a_destination_that_spells_names_in_nfd_receives_a_verified_copy(world: World) -> None:
    """Names are compared in one form (NFC), so a copy whose names a Mac's
    tar rewrote in NFD is the same copy, and the move completes."""
    folder = world["laptop"].projects / "app"
    (folder / CAFE_NFC).mkdir(parents=True)
    (folder / CAFE_NFC / "menu.txt").write_text("espresso\n")
    (folder / f"{CAFE_NFC}.txt").write_text("latte\n")
    (folder / "lien").symlink_to(f"{CAFE_NFC}.txt")
    world["box"].shim("tar", NFD_TAR)
    result = world.move()
    assert result.outcome == "moved"
    moved = world["box"].projects / "app"
    assert (moved / CAFE_NFD / "menu.txt").read_text() == "espresso\n"
    assert (moved / f"{CAFE_NFD}.txt").read_text() == "latte\n"
    assert not folder.exists()


def test_both_spellings_of_one_name_are_refused_before_anything_stops(world: World) -> None:
    folder = world["laptop"].projects / "app"
    folder.mkdir()
    (folder / f"{CAFE_NFC}.txt").write_text("one\n")
    (folder / f"{CAFE_NFD}.txt").write_text("two\n")
    with pytest.raises(PreconditionError, match="laptop: two names differ only in their Unicode form"):
        world.move()
    assert sorted(p.name for p in folder.iterdir()) == sorted([f"{CAFE_NFC}.txt", f"{CAFE_NFD}.txt"])
    assert not list(world["box"].projects.iterdir())
    assert not any(w.startswith("Stopping") for w in world.progress)


def test_a_host_whose_tools_compare_names_the_old_way_is_named(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Host tools from before #369 hash names byte for byte. When the digests
    then differ, the user is told which host to upgrade instead of being left
    with an unexplained mismatch."""
    world["laptop"].make_repo()
    real = project_move._Host.manifest

    def manifest(self: Any, words: list[str]) -> Any:
        got = real(self, words)
        if self.name == "box":
            return dataclasses.replace(got, names=None, digest="0" * 64)
        return got

    monkeypatch.setattr(project_move._Host, "manifest", manifest)
    with pytest.raises(MoveVerificationError) as e:
        world.move()
    text = str(e.value)
    assert "Unicode spelling of a file name" in text
    assert "box's host tools compare file names the old way, unlike laptop's" in text
    assert "remo configure box" in text
    _assert_intact_on_source(world)


def test_a_failed_copy_leaves_the_source_whole(world: World) -> None:
    world["laptop"].make_repo()
    world["laptop"].shim("tar", "echo 'tar: disk read error' >&2; exit 2")
    with pytest.raises(MoveInterruptedError, match="reading app on laptop failed") as e:
        world.move()
    assert e.value.stage == "stopped"
    assert "complete and unchanged on laptop" in str(e.value)
    _assert_intact_on_source(world)


def test_a_failed_stop_changes_nothing(world: World) -> None:
    repo = world["laptop"].make_repo()
    (repo / ".devcontainer").mkdir()
    world["box"].shim("devcontainer", "exit 0")
    (world["laptop"].docker_state / "running").write_text("")
    (world["laptop"].docker_state / "stop-fails").write_text("")
    with pytest.raises(MoveInterruptedError, match="could not stop container") as e:
        world.move()
    assert e.value.stage == "preflight"
    _assert_intact_on_source(world)


def test_a_failed_manifest_discards_the_copy(world: World) -> None:
    world["laptop"].make_repo()
    world["box"].shim("sha256sum", "exit 1")
    world["box"].shim("shasum", "exit 1")
    with pytest.raises(MoveInterruptedError) as e:
        world.move()
    assert e.value.stage == "copied"
    _assert_intact_on_source(world)


def test_an_interruption_during_the_copy(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world["laptop"].make_repo()
    real = project_move._stream

    def interrupted(*args: Any) -> None:
        real(*args)
        raise KeyboardInterrupt

    monkeypatch.setattr(project_move, "_stream", interrupted)
    with pytest.raises(MoveInterruptedError, match="interrupted") as e:
        world.move()
    assert e.value.stage == "stopped"
    _assert_intact_on_source(world)


def test_a_failed_install_then_a_rerun(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world["laptop"].make_repo()
    _break_call(monkeypatch, ("move", "install"))
    with pytest.raises(MoveInterruptedError) as e:
        world.move()
    assert e.value.stage == "verified"
    _assert_intact_on_source(world)
    world.move()
    _assert_moved(world)


def test_a_failed_retire_keeps_both_then_a_rerun_finishes(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world["laptop"].make_repo()
    _break_call(monkeypatch, ("move", "retire"))
    with pytest.raises(MoveInterruptedError, match="AND still on laptop") as e:
        world.move()
    assert e.value.stage == "installed"
    assert (world["laptop"].projects / "app").exists() and (world["box"].projects / "app").exists()
    assert world.repointed == []
    result = world.move()  # the same command again
    assert result.outcome == "moved"
    assert any("comparing them" in p for p in world.progress)
    _assert_moved(world)
    assert result.backup and Path(result.backup).is_dir()
    assert world.repointed == [("laptop", "app", "box")]


def test_a_retire_that_fails_after_the_rename_does_not_claim_both_hosts(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#369: when retire fails only because the moved-aside folder would not go
    (the checkout already left its path), the project is not "on both hosts";
    the message says it was retired, and a rerun finishes."""
    world["laptop"].make_repo()
    real = project_move._Host.call
    failed = [False]

    def call(self: Any, words: list[str], *, timeout: float | None) -> dict[str, Any]:
        answer = real(self, words, timeout=timeout)
        if tuple(words[:2]) == ("move", "retire") and not failed[0]:
            failed[0] = True
            raise OperationFailedError(f"{self.name}: .remo-delete.app could not be deleted completely")
        return answer

    monkeypatch.setattr(project_move._Host, "call", call)
    with pytest.raises(MoveInterruptedError, match="laptop's copy was retired") as e:
        world.move()
    assert "AND still on" not in str(e.value)
    assert e.value.stage == "retired"
    assert world.repointed == []
    result = world.move()  # the same command again
    assert result.outcome == "already-moved"
    _assert_moved(world)
    assert world.repointed == [("laptop", "app", "box")]


def test_a_rerun_with_diverged_copies_retires_nothing(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world["laptop"].make_repo()
    _break_call(monkeypatch, ("move", "retire"))
    with pytest.raises(MoveInterruptedError):
        world.move()
    (world["box"].projects / "app" / "notes.txt").write_text("edited on box\n")
    with pytest.raises(MoveVerificationError, match="they differ.*Nothing was retired"):
        world.move()
    assert (world["laptop"].projects / "app" / "notes.txt").read_text() == "untracked\n"
    assert not list(world["laptop"].projects.glob(".remo-backup.*"))


def test_a_source_changed_after_the_copy_is_not_retired(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = world["laptop"].make_repo()
    _break_call(monkeypatch, ("move", "retire"), before=lambda: (repo / "late.txt").write_text("late\n"))
    with pytest.raises(MoveInterruptedError, match="changed after it was copied") as e:
        world.move()
    assert e.value.stage == "installed"
    assert (repo / "late.txt").exists() and (repo / "README.md").exists()
    assert not list(world["laptop"].projects.glob(".remo-backup.*"))


def test_a_failed_tab_update_then_a_rerun(world: World) -> None:
    world["laptop"].make_repo()

    def broken(*_: str) -> int:
        raise TabRecordError("tab records are busy")

    with pytest.raises(MoveInterruptedError, match="tab records were not updated") as e:
        world.move(repoint=broken)
    assert e.value.stage == "retired"
    _assert_moved(world)
    result = world.move()
    assert result.outcome == "already-moved" and result.source == "laptop"
    assert world.repointed == [("laptop", "app", "box")]


def test_a_rerun_after_a_completed_move_reports_it(world: World) -> None:
    world["laptop"].make_repo()
    first = world.move()
    world.repointed.clear()
    again = world.move()
    assert again.outcome == "already-moved" and again.move_id == first.move_id
    assert again.source == "laptop" and again.backup == first.backup
    assert world.repointed == [("laptop", "app", "box")]
    assert "already moved to box from laptop" in project_move.render_move_result(again)
    with_from = world.move(from_="laptop")
    assert with_from.outcome == "already-moved"
    _assert_moved(world)


def test_a_rerun_finishes_an_interrupted_retirement(world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    folder = tmp_path / "code" / "app"
    folder.mkdir(parents=True)
    (folder / "a.txt").write_text("a\n")
    world["laptop"].json("projects", "add", "--path", str(folder), "--json")
    world.move()
    # Simulate a kill between the rename and the index update: put the record back.
    index = world["laptop"].state_dir / "projects.tsv"
    index.write_text(f"app\t{folder}\n")
    result = world.move()
    assert result.outcome == "already-moved"
    assert "app" not in world["laptop"].index_names()


def test_a_leftover_staging_copy_is_cleared_by_the_next_run(world: World) -> None:
    world["laptop"].make_repo()
    leftover = world["box"].projects / ".remo-move.app.20261201T000000Z-00000000"
    leftover.mkdir()
    world.move()
    assert not leftover.exists()
    _assert_moved(world)


# ---------------------------------------------------------------------------
# US3: every direction, round trip
# ---------------------------------------------------------------------------


def test_round_trip_and_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(tmp_path, monkeypatch, ("laptop", "box", "other"))
    world["laptop"].make_repo()
    world.move(to="box")
    world.move(to="other")  # remote → remote, found automatically
    back = world.move(to="laptop")
    repo = world["laptop"].projects / "app"
    assert (repo / "README.md").read_text() == "one\nuncommitted\n"
    assert "keep" in world["laptop"].git(repo, "stash", "list")
    assert back.source == "other"
    # Each source kept its own backup; the laptop's earlier backup is still there.
    assert len(project_move.list_backups(world.known["laptop"], prefix_for=world.prefix)) == 1
    assert len(project_move.list_backups(world.known["box"], prefix_for=world.prefix)) == 1
    # Moving into a host that once sent the project away works: its old
    # retirement record does not get in the way.
    assert [p["name"] for p in world["laptop"].json("projects", "list", "--json")["projects"]] == ["app"]


# ---------------------------------------------------------------------------
# US5: backups
# ---------------------------------------------------------------------------


def test_backups_find_and_remove(world: World) -> None:
    world["laptop"].make_repo()
    result = world.move()
    laptop = world.known["laptop"]
    assert result.move_id is not None
    backup = project_move.find_backup(laptop, result.move_id, prefix_for=world.prefix)
    project_move.remove_backup(laptop, backup.id, prefix_for=world.prefix)
    assert not Path(backup.path).exists()
    assert project_move.render_backups([], laptop) == "No backups on laptop."
    with pytest.raises(PreconditionError, match="has no backup"):
        project_move.find_backup(laptop, result.move_id, prefix_for=world.prefix)
    with pytest.raises(PreconditionError, match="not a backup id"):
        project_move.find_backup(laptop, "nope", prefix_for=world.prefix)


def test_backups_on_old_tools_name_the_upgrade(world: World) -> None:
    (world["box"].bin / "remo-host").write_text(OLD_TOOLS)
    with pytest.raises(PreconditionError, match="too old to list or remove move backups.*remo configure box"):
        project_move.list_backups(world.known["box"], prefix_for=world.prefix)


def test_render_backups_table(world: World) -> None:
    rows = [project_move.Backup("20261217T101500Z-1a2b3c4d", "app", "/p/.remo-backup.app.x", "box", "2026-12-17T10:15:00Z", "ok")]
    text = project_move.render_backups(rows, world.known["laptop"])
    assert text.splitlines()[0].split() == ["ID", "PROJECT", "MOVED", "TO", "CREATED", "STATUS", "PATH"]
    assert "20261217T101500Z-1a2b3c4d" in text


# ---------------------------------------------------------------------------
# Review hardening (spec 041)
# ---------------------------------------------------------------------------


def test_delete_source_warns_that_ignored_files_are_deleted_too(world: World) -> None:
    """--delete-source without --include-ignored deletes files Git ignores,
    which were never copied: the question has to say so."""
    world["laptop"].make_repo()
    world.answer = False
    with pytest.raises(UserAbortedError):
        world.move(delete_source=True)
    assert "Files Git ignores" in world.prompts[-1] and "--include-ignored" in world.prompts[-1]
    _assert_intact_on_source(world)
    world.prompts.clear()
    with pytest.raises(UserAbortedError):
        world.move(delete_source=True, include_ignored=True)
    assert "Files Git ignores" not in world.prompts[-1]


def test_delete_source_notes_ignored_files_even_with_yes(world: World) -> None:
    world["laptop"].make_repo()
    world.move(delete_source=True)
    assert any("not copied" in p and "deleted with the checkout" in p for p in world.progress)


def test_a_restored_backup_is_not_retired_as_a_half_finished_move(world: World) -> None:
    """After a completed move the user re-adds the source's backup under the same
    name. Both hosts list the project and the destination's incoming record names
    the move: that is not an interrupted move, and nothing may be retired."""
    world["laptop"].make_repo()
    first = world.move()
    assert first.backup is not None
    world["laptop"].json("projects", "add", "--path", first.backup, "--name", "app", "--json")
    with pytest.raises(PreconditionError, match="has a project named app again"):
        world.move()
    assert Path(first.backup, "notes.txt").exists()
    assert [p["name"] for p in world["laptop"].json("projects", "list", "--json")["projects"]] == ["app"]


def test_a_rerun_recovers_a_retirement_killed_before_its_record(world: World, tmp_path: Path) -> None:
    """The source checkout was renamed to its backup, then the run died before the
    marker: the source still lists the project, with its folder missing. The rerun
    reports the move, records the backup, and clears the dangling record."""
    folder = tmp_path / "code" / "app"
    folder.mkdir(parents=True)
    (folder / "a.txt").write_text("a\n")
    laptop = world["laptop"]
    laptop.json("projects", "add", "--path", str(folder), "--json")
    first = world.move()
    # Put the source back to the moment after the rename, before the marker.
    (laptop.state_dir / "moves" / "retired" / "app").unlink()
    (laptop.state_dir / "backups.tsv").unlink()
    (laptop.state_dir / "projects.tsv").write_text(f"app\t{folder}\n")
    result = world.move()
    assert result.outcome == "already-moved"
    assert result.backup == first.backup
    assert "app" not in laptop.index_names()
    assert [b.id for b in project_move.list_backups(world.known["laptop"], prefix_for=world.prefix)] == [first.move_id]


def test_a_missing_source_folder_that_is_no_backup_is_reported_not_hidden(world: World, tmp_path: Path) -> None:
    folder = tmp_path / "code" / "app"
    folder.mkdir(parents=True)
    laptop = world["laptop"]
    laptop.json("projects", "add", "--path", str(folder), "--json")
    world.move()
    (laptop.state_dir / "moves" / "retired" / "app").unlink()
    backup = folder.parent / next(p.name for p in folder.parent.iterdir() if p.name.startswith(".remo-backup."))
    shutil.rmtree(backup)
    (laptop.state_dir / "projects.tsv").write_text(f"app\t{folder}\n")
    result = world.move()
    assert result.outcome == "already-moved"
    assert any("folder is missing" in p for p in world.progress)
    assert "app" in laptop.index_names()  # not the move's to clean up


def test_a_receiver_that_stops_reading_is_named_as_the_cause(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """When the destination refuses mid-copy, the source dies of a broken pipe;
    the error must carry the destination's reason, not only "tar failed"."""
    repo = world["laptop"].make_repo()
    (repo / "big.bin").write_bytes(os.urandom(4 * 1024 * 1024))
    real = project_move._preflight

    def preflight_then_occupy(*args: Any) -> None:
        real(*args)
        (world["box"].projects / "app").mkdir()  # appears after the checks

    monkeypatch.setattr(project_move, "_preflight", preflight_then_occupy)
    with pytest.raises(MoveInterruptedError, match="already exists") as e:
        world.move()
    assert e.value.stage == "stopped"
    assert (repo / "big.bin").exists() and not list(world["laptop"].projects.glob(".remo-backup.*"))


def test_an_unknown_free_space_is_said_not_skipped_silently(world: World) -> None:
    world["laptop"].make_repo()
    world["box"].shim("df", "exit 1")
    world.move()
    assert any("space check was skipped" in p for p in world.progress)
    _assert_moved(world)
