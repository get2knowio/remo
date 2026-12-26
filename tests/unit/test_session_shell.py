"""remo-session-shell: the devcontainer start-up and the terminal viewer (specs 029, 033).

The rendered script is run in a temp HOME against shims for devcontainer, docker
and the user's login shell, so what is asserted is what actually executes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from jinja2 import Environment

RELEASE = "3.8-r1"

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = REPO_ROOT / "ansible" / "roles" / "user_setup" / "templates"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")

# Everything the script and remo-lib.sh call, linked into an isolated PATH so a
# tool can be left OUT (macOS has no sha256sum/timeout/setsid).
TOOLS = (
    "bash sh sed grep awk cat cut date dirname basename mktemp mv rm mkdir find sort tr tail "
    "head sleep id hostname env nohup printf chmod stat kill wc cp touch ln uname ls ps cksum"
).split()


def tool_path(directory: Path, *, extra: tuple[str, ...] = ()) -> str:
    directory.mkdir(parents=True, exist_ok=True)
    for name in (*TOOLS, *extra):
        real = shutil.which(name)
        if real and not (directory / name).exists():
            (directory / name).symlink_to(real)
    return str(directory)


def render(name: str, **ctx: str) -> str:
    ctx.setdefault("dev_workspace_dir", "")
    ctx.setdefault("devcontainer_cli_bin", "devcontainer")
    ctx.setdefault("devcontainer_up_extra_args", "")
    return Environment(autoescape=False).from_string((TEMPLATES / name).read_text()).render(**ctx)


def approve_reference(home: Path, path: Path) -> None:
    trust_file = home / ".local" / "state" / "remo" / "reference-trusted-workspaces"
    trust_file.parent.mkdir(parents=True, exist_ok=True)
    with trust_file.open("a") as stream:
        stream.write(f"{path.resolve()}\n")


class Session:
    def __init__(self, root: Path, *, engine_up: bool = True, sha: str = "sha256sum") -> None:
        self.root = root
        self.home = root / "home"
        (self.home / ".local" / "bin").mkdir(parents=True)
        self.log = root / "calls.log"
        self.log.write_text("")
        (self.home / ".local" / "bin" / "remo-lib.sh").write_text(render("remo-lib.sh.j2"))
        self.script = self.home / ".local" / "bin" / "remo-session-shell"
        self.script.write_text(render("remo-session-shell.sh.j2", devcontainer_up_extra_args="--x"))
        self.script.chmod(0o755)
        self.tools = Path(tool_path(root / "tools", extra=(sha,)))
        # remo's tmux tools on the host (the tmux role puts them there) and the
        # tmux the host-side path of a plain project uses.
        share = self.home / ".local" / "share" / "remo"
        (share / "container-tools" / RELEASE).mkdir(parents=True)
        (share / "container-tools" / "CURRENT").write_text(RELEASE + "\n")
        (share / "container-tools" / RELEASE / "VERSION").write_text(RELEASE + "\n")
        (share / "container-tools" / RELEASE / "remo-term").write_text(
            f'echo "remo-term $*" >>"{self.log}"\nexit "${{TERM_RC:-0}}"\n'
        )
        (share / "tmux" / RELEASE / "bin").mkdir(parents=True)
        host_tmux = share / "tmux" / RELEASE / "bin" / "tmux"
        host_tmux.write_text("#!/bin/sh\nexit 0\n")
        host_tmux.chmod(0o755)
        self.host_tmux = host_tmux
        shims = root / "shims"
        shims.mkdir()
        self.shims = shims
        self._shim(
            "devcontainer",
            f'echo "devcontainer $* [REMO_SESSION_SHELL=${{REMO_SESSION_SHELL:-}}]" >>"{self.log}"',
        )
        self._shim(
            "docker",
            f'echo "docker $*" >>"{self.log}"\n'
            + ('[ "$1" = info ] && exit 1\n' if not engine_up else "")
            + "exit 0",
        )
        self._shim("login-shell", f'echo "login-shell $* [REMO_SESSION_SHELL=${{REMO_SESSION_SHELL:-}}]" >>"{self.log}"')
        if sha == "shasum":
            # BSD tool: `shasum -a 256` only.
            self._shim(
                "shasum",
                '[ "$1" = "-a" ] && [ "$2" = "256" ] || exit 2\n'
                'printf "%s  -\\n" "$(cat | wc -c | tr -d " ")"',
            )

    def _shim(self, name: str, body: str) -> None:
        path = self.shims / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def project(self, path: Path, *, devcontainer: bool, approve: bool = True) -> None:
        path.mkdir(parents=True, exist_ok=True)
        if devcontainer:
            (path / ".devcontainer").mkdir(exist_ok=True)
            (path / ".devcontainer" / "devcontainer.json").write_text("{}")
            if approve:
                approve_reference(self.home, path)
        index = self.home / ".local" / "state" / "remo" / "projects.tsv"
        index.parent.mkdir(parents=True, exist_ok=True)
        with index.open("a") as fh:
            fh.write(f"{path.name}\t{path}\n")

    def run(
        self,
        project: str | None,
        *,
        extra_args: tuple[str, ...] = (),
        extra_env: dict[str, str] | None = None,
        stdin: str = "x",
        cwd: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": f"{self.shims}:{self.tools}",
            "HOME": str(self.home),
            "SHELL": str(self.shims / "login-shell"),
        }
        env.update(extra_env or {})
        assert BASH is not None
        args = ["--project", project] if project is not None else []
        return subprocess.run(
            [BASH, str(self.script), *args, *extra_args],
            capture_output=True,
            text=True,
            env=env,
            input=stdin,
            timeout=60,
            cwd=cwd,
        )

    def calls(self) -> list[str]:
        return [ln for ln in self.log.read_text().splitlines() if ln]


def _up(session: Session) -> str:
    return next(c for c in session.calls() if c.startswith("devcontainer up"))


@pytest.fixture
def session(tmp_path: Path) -> Session:
    return Session(tmp_path)


def test_devcontainer_project_outside_projects_dir_up_then_the_viewer_in_the_container(
    session: Session, tmp_path: Path
) -> None:
    proj = tmp_path / "code" / "demo"
    session.project(proj, devcontainer=True)
    result = session.run("demo")
    assert result.returncode == 0, result.stderr
    calls = session.calls()
    assert calls[0] == "docker info"  # the engine is checked before anything starts
    # whether the container already runs is recorded before `up` (#297), and
    # whether one exists at all decides if `up` carries the tools mount
    assert calls[1].startswith("docker ps -q --filter label=devcontainer.local_folder=")
    assert calls[2].startswith("docker ps -aq --filter label=devcontainer.local_folder=")
    assert calls[3] == f"devcontainer up --workspace-folder {proj} --x [REMO_SESSION_SHELL=1]"
    view = next(c for c in calls if c.startswith("devcontainer exec") and "remo-term" in c and c.endswith(" remo-term view [REMO_SESSION_SHELL=1]"))
    assert f"--workspace-folder {proj}" in view
    assert "REMO_PROJECT=demo" in view
    assert f"{RELEASE}" in view and "/opt/remo/$r" in view  # the fixed script finds the tools itself
    assert not any(c.startswith("login-shell") for c in calls)


def test_reference_cli_refuses_unapproved_project_noninteractively(
    session: Session, tmp_path: Path
) -> None:
    session.project(tmp_path / "approved", devcontainer=True)
    session.project(tmp_path / "unapproved", devcontainer=True, approve=False)
    result = session.run("unapproved", stdin="")
    assert result.returncode == 1
    assert "workspace is untrusted" in result.stderr
    assert not any(call.startswith("devcontainer ") for call in session.calls())


def test_deacon_uses_separate_trust_store_without_granting_approval(
    session: Session, tmp_path: Path
) -> None:
    project = tmp_path / "demo"
    session.project(project, devcontainer=True, approve=False)
    session.script.write_text(render("remo-session-shell.sh.j2", devcontainer_cli_bin="deacon"))
    session._shim("deacon", f'echo "deacon $*" >>"{session.log}"')
    legacy_store = session.home / ".deacon" / "trusted_workspaces.json"
    legacy_store.parent.mkdir()
    legacy_content = '{"workspaces": []}\n'
    legacy_store.write_text(legacy_content)

    result = session.run("demo", stdin="")
    assert result.returncode == 0, result.stderr
    runtime_dir = session.home / ".local" / "state" / "remo" / "deacon"
    prefix = f"deacon --user-data-folder {runtime_dir}"
    up = next(call for call in session.calls() if call.startswith(f"{prefix} up --workspace-folder {project} "))
    mount = f"--mount type=bind,source={session.home}/.local/share/remo/container-tools,target=/opt/remo,readonly"
    assert up.endswith(mount)
    assert any(call.startswith(f"{prefix} exec --workspace-folder {project}") for call in session.calls())
    assert not any("--trust-workspace" in call for call in session.calls())
    assert legacy_store.read_text() == legacy_content


def test_exec_command_runs_in_a_new_terminal_and_its_status_is_the_exit_status(session: Session, tmp_path: Path) -> None:
    session.project(tmp_path / "demo", devcontainer=True)
    session._shim(
        "devcontainer",
        f'echo "devcontainer $*" >>"{session.log}"\ncase "$*" in *" view --exec "*) exit 9 ;; esac\nexit 0',
    )
    result = session.run("demo", extra_args=("--exec", "make test && echo done"))
    assert result.returncode == 9, result.stderr
    view = next(c for c in session.calls() if "remo-term view --exec make test && echo done" in c)
    assert "remo-term" in view
    assert "[Press any key" not in result.stdout  # a command's status never waits for a key


def test_plain_project_runs_remo_term_on_the_host_with_remos_own_tmux(session: Session, tmp_path: Path) -> None:
    proj = tmp_path / "plain"
    session.project(proj, devcontainer=False)
    result = session.run("plain")
    assert result.returncode == 0, result.stderr
    (call,) = session.calls()
    sockdir = f"{session.home}/.local/state/remo/tmux"
    assert call == f"remo-term --project plain --dir {proj} --tmux {session.host_tmux} --socket-dir {sockdir} view"
    assert (session.home / ".local" / "state" / "remo" / "tmux").stat().st_mode & 0o777 == 0o700
    assert not any(c.startswith(("devcontainer", "docker")) for c in session.calls())


def test_plain_project_exec_and_mouse_marker(session: Session, tmp_path: Path) -> None:
    session.project(tmp_path / "plain", devcontainer=False)
    marker = session.home / ".config" / "remo" / "tmux-mouse-off"
    marker.parent.mkdir(parents=True)
    marker.write_text("")
    result = session.run("plain", extra_args=("--exec", "make"), extra_env={"TERM_RC": "4"})
    assert result.returncode == 4
    (call,) = session.calls()
    assert call.endswith("--socket-dir " + f"{session.home}/.local/state/remo/tmux --mouse off view --exec make")


def test_status_marker_passes_status_on_and_its_absence_passes_nothing(session: Session, tmp_path: Path) -> None:
    # Issue #312: the project status in the status row is off by default.
    session.project(tmp_path / "plain", devcontainer=False)
    assert session.run("plain").returncode == 0
    (call,) = session.calls()
    assert "--status" not in call
    marker = session.home / ".config" / "remo" / "tmux-status-on"
    marker.parent.mkdir(parents=True)
    marker.write_text("")
    session.log.write_text("")
    assert session.run("plain").returncode == 0
    (call,) = session.calls()
    assert call.endswith("--socket-dir " + f"{session.home}/.local/state/remo/tmux --status on view")


def test_missing_terminal_in_a_plain_project_does_not_create_state(session: Session, tmp_path: Path) -> None:
    session.project(tmp_path / "plain", devcontainer=False)
    result = session.run("plain", extra_args=("--terminal", "old name"), extra_env={"TERM_RC": "4"})
    assert result.returncode == 4, result.stderr
    assert session.calls()[0].endswith("view --terminal old name")
    assert not (session.home / ".local/state/remo/tmux").exists()


@pytest.mark.parametrize("running", [True, False])
def test_missing_terminal_never_starts_or_rebuilds_a_container(session: Session, tmp_path: Path, running: bool) -> None:
    path = tmp_path / "demo"
    session.project(path, devcontainer=True)
    pending = path / ".devcontainer-rebuild"
    pending.touch()
    state = session.home / ".local/state/remo"
    (state / "reference-trusted-workspaces").write_text(f"{path.resolve()}\n")
    if running:
        session._shim("docker", '[ "$1" = ps ] && echo existing')
        session._shim(
            "devcontainer",
            f'printf "%s\\n" "$@" >"{session.log}"\n'
            'printf "%s\\n" "no terminal missing; existing terminals:" "1 main" >&2\nexit 4',
        )
    result = session.run("demo", extra_args=("--terminal", "missing"), stdin="")
    assert result.returncode == 4, result.stderr
    assert "no terminal missing" in result.stderr
    assert pending.exists()
    assert not (session.home / ".cache/devcontainer-hashes").exists()
    if running:
        assert "1 main" in result.stderr
        calls = session.calls()
        assert calls[0] == "exec"
        assert calls[-3:] == ["view", "--terminal", "missing"]
    else:
        assert session.calls() == [f"docker ps -q --filter label=devcontainer.local_folder={path}"]


def test_portable_timeout_bounds_the_command_and_its_children(session: Session) -> None:
    lib = session.script.with_name("remo-lib.sh")
    result = subprocess.run(
        [BASH, "-c", '. "$1"; remo_timeout 0.2 sh -c "sleep 5; echo late"', "check-timeout", str(lib)],
        env={"PATH": str(session.tools), "HOME": str(session.home)},
        capture_output=True, text=True, timeout=2,
    )
    assert result.returncode != 0
    assert result.stdout == ""


def test_plain_project_without_remo_tools_says_how_to_install_them(session: Session, tmp_path: Path) -> None:
    session.project(tmp_path / "plain", devcontainer=False)
    (session.home / ".local" / "share" / "remo" / "container-tools" / "CURRENT").unlink()
    result = session.run("plain")
    assert result.returncode == 3
    assert "tools are not installed" in result.stderr


def test_unknown_project_falls_back_to_login_shell(session: Session) -> None:
    session.run("unknown-project")
    assert session.calls() == ["login-shell -l [REMO_SESSION_SHELL=1]"]


def test_project_is_required_and_validated(session: Session) -> None:
    assert session.run(None).returncode == 2
    assert session.run("../x").returncode == 2
    assert session.run("demo", extra_args=("--bogus",)).returncode == 2
    assert session.calls() == []


def test_inside_a_devcontainer_it_does_nothing_but_the_shell(session: Session, tmp_path: Path) -> None:
    session.project(tmp_path / "demo", devcontainer=True)
    session.run("demo", extra_env={"REMOTE_CONTAINERS": "true"})
    assert session.calls() == ["login-shell -l [REMO_SESSION_SHELL=1]"]


def test_engine_unreachable_prints_the_hint_and_never_runs_up(tmp_path: Path) -> None:
    down = Session(tmp_path, engine_up=False)
    proj = tmp_path / "demo"
    down.project(proj, devcontainer=True)
    result = down.run("demo")
    assert result.returncode == 0
    calls = down.calls()
    assert not any(c.startswith("devcontainer") for c in calls)
    assert calls[-1] == "login-shell -l [REMO_SESSION_SHELL=1]"
    for hint in ("Docker Desktop", "OrbStack", "colima start", "systemctl start docker"):
        assert hint in result.stdout
    assert "container engine is not running" in result.stdout


def test_up_failure_ends_the_session_with_status_1(session: Session, tmp_path: Path) -> None:
    session.project(tmp_path / "demo", devcontainer=True)
    session._shim("devcontainer", f'echo "devcontainer $*" >>"{session.log}"\nexit 7')
    result = session.run("demo")
    assert result.returncode == 1
    assert "devcontainer up failed" in result.stdout
    assert not any("remo-term" in c for c in session.calls())


def test_rebuild_when_the_config_hash_changes(session: Session, tmp_path: Path) -> None:
    proj = tmp_path / "demo"
    session.project(proj, devcontainer=True)
    session.run("demo")
    assert "--remove-existing-container" not in _up(session)
    session.log.write_text("")
    session.run("demo")  # unchanged config: no rebuild
    assert "--remove-existing-container" not in _up(session)
    (proj / ".devcontainer" / "devcontainer.json").write_text('{"name": "changed"}')
    session.log.write_text("")
    result = session.run("demo")
    assert "Devcontainer config changed, rebuilding..." in result.stdout
    assert "--remove-existing-container" in _up(session)
    assert "--mount" not in _up(session)  # reference CLI cannot express the read-only mount


def test_manual_rebuild_flag_file_is_consumed(session: Session, tmp_path: Path) -> None:
    proj = tmp_path / "demo"
    session.project(proj, devcontainer=True)
    (proj / ".devcontainer-rebuild").write_text("")
    session.run("demo")
    assert "--remove-existing-container" in _up(session)
    assert not (proj / ".devcontainer-rebuild").exists()


def test_rebuild_request_survives_a_trust_refusal(session: Session, tmp_path: Path) -> None:
    proj = tmp_path / "demo"
    session.project(proj, devcontainer=True, approve=False)
    marker = proj / ".devcontainer-rebuild"
    marker.touch()

    refused = session.run("demo")
    assert refused.returncode == 1
    assert marker.exists()
    assert not any(call.startswith("devcontainer up") for call in session.calls())

    approve_reference(session.home, proj)
    accepted = session.run("demo")
    assert accepted.returncode == 0, accepted.stderr
    assert "--remove-existing-container" in _up(session)
    assert not marker.exists()


def test_hash_uses_shasum_when_sha256sum_is_absent(tmp_path: Path) -> None:
    mac = Session(tmp_path, sha="shasum")
    # sha256sum must really be unavailable on this PATH
    assert not (mac.tools / "sha256sum").exists()
    proj = tmp_path / "demo"
    mac.project(proj, devcontainer=True)
    result = mac.run("demo")
    assert result.returncode == 0, result.stderr
    stored = (mac.home / ".cache" / "devcontainer-hashes" / "demo").read_text().strip()
    assert stored.isdigit()  # the shim's "hash" is the byte count of the piped config


def test_stdlib_tools_only_means_no_timeout_still_works(tmp_path: Path) -> None:
    """No timeout/gtimeout on PATH (macOS): the engine check uses the watchdog."""
    s = Session(tmp_path)
    assert not (s.tools / "timeout").exists()
    s.project(tmp_path / "demo", devcontainer=True)
    assert s.run("demo").returncode == 0
    assert os.path.exists(s.log)
