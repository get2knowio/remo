"""project-launch / project-menu record the tab's project (spec 028 FR-007/FR-009).

project-launch is executed against a fake remo-session-shell and a fake ``remo-host`` in a
tmp HOME so the ordering (record BEFORE attach) and the guards (no key, detach,
failing recorder) are proven by running it, not by reading it.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from jinja2 import Environment

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = REPO_ROOT / "ansible" / "roles" / "user_setup" / "templates"
BASH = shutil.which("bash")
KEY = "0123456789abcdef0123456789abcdef"


def _render(name: str, projects: Path) -> str:
    return Environment(autoescape=False).from_string(
        (TEMPLATES / name).read_text()
    ).render(
        dev_workspace_dir=str(projects),
        devcontainer_cli_bin="devcontainer",
        devcontainer_up_extra_args="",
    )


@pytest.fixture
def env(tmp_path: Path):
    projects = tmp_path / "projects"
    (projects / "alpha").mkdir(parents=True)
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    shims = tmp_path / "shims"
    shims.mkdir()
    log = tmp_path / "calls.log"

    shell = home / ".local" / "bin" / "remo-session-shell"
    shell.write_text(
        f'#!/bin/bash\necho "remo-session-shell $*" >>"{log}"\n'
        'if [[ "${3:-}" == --terminal && "${4:-}" == missing ]]; then exit 4; fi\nexit 0\n'
    )
    shell.chmod(0o755)

    script = tmp_path / "project-launch"
    script.write_text(_render("project-launch.sh.j2", projects))
    script.chmod(0o755)
    # The scripts source remo-lib.sh from beside themselves.
    (tmp_path / "remo-lib.sh").write_text(_render("remo-lib.sh.j2", projects))

    def set_remo_host(exit_code: int = 0) -> None:
        rh = home / ".local" / "bin" / "remo-host"
        rh.write_text(f'#!/bin/bash\necho "remo-host $*" >>"{log}"\nexit {exit_code}\n')
        rh.chmod(0o755)

    def run(*args: str, tab_key: str | None = None):
        e = {"PATH": f"{shims}:/usr/bin:/bin", "HOME": str(home)}
        if tab_key is not None:
            e["REMO_TAB_KEY"] = tab_key
        return subprocess.run(
            [BASH, str(script), *args], capture_output=True, text=True, env=e
        )

    def calls() -> list[str]:
        return log.read_text().splitlines() if log.exists() else []

    return run, calls, set_remo_host


pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")


def _is_attach(call: str) -> bool:
    """The attach is remo-session-shell, started for the project (spec 033)."""
    return call == "remo-session-shell --project alpha"


def test_records_before_attach(env) -> None:
    run, calls, set_remo_host = env
    set_remo_host()
    result = run("--project", "alpha", tab_key=KEY)
    assert result.returncode == 0, result.stderr
    seen = calls()
    assert len(seen) == 2
    assert seen[0] == f"remo-host sessions record --key {KEY} --project alpha"
    assert _is_attach(seen[1])


def test_no_key_never_calls_remo_host(env) -> None:
    run, calls, set_remo_host = env
    set_remo_host()
    result = run("--project", "alpha")
    assert result.returncode == 0, result.stderr
    assert not any(c.startswith("remo-host") for c in calls())
    assert any(_is_attach(c) for c in calls())


def test_empty_key_never_calls_remo_host(env) -> None:
    run, calls, set_remo_host = env
    set_remo_host()
    run("--project", "alpha", tab_key="")
    assert not any(c.startswith("remo-host") for c in calls())


def test_detach_never_records(env) -> None:
    run, calls, set_remo_host = env
    set_remo_host()
    result = run("--project", "alpha", "--detach", "--exec", "true", tab_key=KEY)
    assert result.returncode == 0, result.stderr
    assert not any(c.startswith("remo-host") for c in calls())


def test_failing_recorder_does_not_block_attach(env) -> None:
    run, calls, set_remo_host = env
    set_remo_host(exit_code=1)
    result = run("--project", "alpha", tab_key=KEY)
    assert result.returncode == 0, result.stderr
    assert any(_is_attach(c) for c in calls())


def test_explicit_terminal_selection_records_only_on_success(env) -> None:
    run, calls, set_remo_host = env
    set_remo_host()
    result = run("--project", "alpha", "--terminal", "missing", tab_key=KEY)
    assert result.returncode == 4, result.stderr
    assert calls() == ["remo-session-shell --project alpha --terminal missing"]
    result = run("--project", "alpha", "--new", tab_key=KEY)
    assert result.returncode == 0, result.stderr
    assert calls()[1:] == [
        f"remo-host sessions record --key {KEY} --project alpha",
        "remo-session-shell --project alpha --new",
    ]


def test_missing_recorder_does_not_block_attach(env) -> None:
    """A host whose remo-host predates `sessions record` / is absent."""
    run, calls, _ = env
    result = run("--project", "alpha", tab_key=KEY)
    assert result.returncode == 0, result.stderr
    assert any(_is_attach(c) for c in calls())


def test_project_menu_records_before_attach_guarded() -> None:
    text = (TEMPLATES / "project-menu.sh.j2").read_text()
    body = text[text.index("launch_session() {") :]
    body = body[: body.index("\n}\n")]
    record = re.search(
        r'if \[ -n "\$\{REMO_TAB_KEY:-\}" \]; then\n\s+"\$HOME/\.local/bin/remo-host" '
        r'sessions record --key "\$REMO_TAB_KEY" --project "\$project_name" '
        r">/dev/null 2>&1 \|\| true\n\s+fi",
        body,
    )
    assert record, "project-menu launch_session lacks the guarded sessions record call"
    attach = body.index('"$HOME/.local/bin/remo-session-shell" --project "$project_name"')
    assert record.start() < attach
    assert body.index('cd "$project_dir"') < record.start()


def test_without_a_projects_dir_an_unknown_name_is_not_resolved_against_root(tmp_path: Path) -> None:
    """A local host registered with no projects folder renders PROJECTS_DIR="":
    `-p tmp` must be "not found", never a session in /tmp (spec 029)."""
    assert Path("/tmp").is_dir()
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    shims = tmp_path / "shims"
    shims.mkdir()
    log = tmp_path / "calls.log"
    shell = home / ".local" / "bin" / "remo-session-shell"
    shell.write_text(f'#!/bin/bash\necho "remo-session-shell $*" >>"{log}"\nexit 0\n')
    shell.chmod(0o755)
    def render_without_projects_dir(name: str) -> str:
        return Environment(autoescape=False).from_string((TEMPLATES / name).read_text()).render(
            dev_workspace_dir="", devcontainer_cli_bin="devcontainer", devcontainer_up_extra_args=""
        )

    script = tmp_path / "project-launch"
    script.write_text(render_without_projects_dir("project-launch.sh.j2"))
    (tmp_path / "remo-lib.sh").write_text(render_without_projects_dir("remo-lib.sh.j2"))
    result = subprocess.run(
        [BASH, str(script), "--project", "tmp"],
        capture_output=True, text=True,
        env={"PATH": f"{shims}:/usr/bin:/bin", "HOME": str(home)},
    )
    assert result.returncode == 1
    assert "project not found" in result.stderr
    assert not log.exists() or "attach" not in log.read_text()
