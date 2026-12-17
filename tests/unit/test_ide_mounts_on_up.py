# ruff: noqa: F811  (pytest fixtures are imported by name, then taken as arguments)
"""FR-031 (spec 032): a marked project's container is created with the editor's
mounts WHOEVER creates it — a session shell's first `up`, its manual rebuild,
`projects rebuild`, a detached launch, `devshell`, `remo ide` — and an existing
container is never given mounts it cannot gain.

Behavioural tests run the real rendered scripts; the static test pins that every
`up` any script issues is wired through `remo_up_mounts`.
"""

from __future__ import annotations

import platform
import re
from pathlib import Path

import pytest

from tests.unit.test_ansible_templates import (  # noqa: F401  (fixtures)
    BASH,
    SETSID,
    _jobs_env,
    _run_remo_host,
    _wait_for_job,
    _write_shim,
    rendered_script,
)
from tests.unit.test_session_shell import render
from tests.unit.test_session_shell_container_ownership import Host
from tests.unit.test_session_shell_container_ownership import host as host  # noqa: F401  (fixture)
from tests.unit.test_session_shell_terminals import _devcontainer_up_args, argv_host  # noqa: F401  (fixture)

ARCH = "aarch64" if platform.machine().lower() in {"aarch64", "arm64"} else "x86_64"
TARGETS = ["/opt/remo", "/opt/remo-ide/code-server", "/opt/remo-ide/run", "/opt/remo-ide/data"]


def install_editor(home: Path) -> None:
    # The role leaves remo's state folder private (0700); the editor refuses a loose one.
    state = home / ".local" / "state" / "remo"
    state.mkdir(parents=True, exist_ok=True)
    state.chmod(0o700)
    ide = home / ".local" / "share" / "remo" / "ide"
    cs = ide / "code-server" / f"4.150.0-{ARCH}"
    (cs / "bin").mkdir(parents=True)
    (cs / "bin" / "code-server").write_text("#!/bin/sh\n")
    (cs / "bin" / "code-server").chmod(0o755)
    (cs / "VERSION").write_text("4.150.0\n")
    (ide / "CURRENT").write_text("4.150.0 2.11.9\n")


def mark(project: Path) -> None:
    (project / ".remo-ide").write_text("")


def targets(argv: str) -> list[str]:
    return [
        m.split("target=")[1].split(",")[0].split()[0] for m in re.findall(r"--mount (\S+)", argv)
    ]


def test_a_marked_projects_first_up_carries_the_editors_mounts(argv_host: Host) -> None:
    host = argv_host
    install_editor(host.home)
    mark(host.project)
    result = host.run()
    assert result.returncode == 0, result.stderr
    argv = _devcontainer_up_args(host)
    assert targets(argv) == TARGETS
    mounts = re.findall(r"--mount (\S+)", argv)
    assert mounts[0].endswith(",readonly") and mounts[1].endswith(",readonly")
    assert not mounts[2].endswith(",readonly") and not mounts[3].endswith(",readonly")


def test_a_manual_rebuild_carries_the_mounts_too(argv_host: Host) -> None:
    host = argv_host
    install_editor(host.home)
    mark(host.project)
    host.flag("exists")
    host.run()
    assert targets(_devcontainer_up_args(host)) == []  # an existing container cannot gain mounts
    host.running.touch()
    host.flag("idle_rc", "0\n")  # no terminals: the rebuild may run
    (host.project / ".devcontainer-rebuild").write_text("")
    (host.root / "up_args.log").write_text("")
    host.run()
    argv = _devcontainer_up_args(host)
    assert "--remove-existing-container" in argv
    assert targets(argv) == TARGETS


def test_an_unmarked_project_gets_only_the_tools_mount(argv_host: Host) -> None:
    host = argv_host
    install_editor(host.home)
    host.run()
    assert targets(_devcontainer_up_args(host)) == ["/opt/remo"]


def test_a_marked_project_without_the_installed_editor_gets_only_the_tools_mount(
    argv_host: Host,
) -> None:
    host = argv_host
    mark(host.project)
    host.run()
    assert targets(_devcontainer_up_args(host)) == ["/opt/remo"]


def test_a_marker_that_is_a_link_earns_no_editor_mounts(argv_host: Host, tmp_path: Path) -> None:
    host = argv_host
    install_editor(host.home)
    (tmp_path / "x").write_text("")
    (host.project / ".remo-ide").symlink_to(tmp_path / "x")
    host.run()
    assert targets(_devcontainer_up_args(host)) == ["/opt/remo"]


@pytest.mark.skipif(
    BASH is None or SETSID is None, reason="bash/setsid not available in this sandbox"
)
def test_projects_rebuild_carries_the_mounts(rendered_script: Path, tmp_path: Path) -> None:
    from tests.unit.test_ansible_templates import _render_remo_host
    from tests.unit.test_session_shell import approve_reference  # noqa: F401

    home = tmp_path / "home"
    install_editor(home)
    project_dir = tmp_path / "projects" / "beta"
    mark(project_dir)
    rendered_script.write_text(
        _render_remo_host(str(tmp_path / "projects"), devcontainer_cli_bin="deacon")
    )
    log = tmp_path / "up.log"
    shims = tmp_path / "shims"
    _write_shim(
        shims,
        "deacon",
        f'[ "$1" = --user-data-folder ] && shift 2\nprintf \'%s\\n\' "$*" >> "{log}"',
    )
    result = _run_remo_host(
        rendered_script,
        tmp_path,
        "projects",
        "rebuild",
        "--project",
        "beta",
        "--json",
        env=_jobs_env(tmp_path),
        path_prepend=shims,
    )
    assert result.returncode == 0, result.stderr
    import json

    _wait_for_job(tmp_path, json.loads(result.stdout)["job_id"])
    argv = log.read_text().strip()
    assert "--remove-existing-container" in argv
    assert (
        targets(argv) == TARGETS[1:]
    )  # no tools release installed in this fixture: the editor's three


# ------------------------------------------------------------------ every `up` is wired


UP = re.compile(r"\bup --workspace-folder\b")
SCRIPTS = [
    "remo-session-shell.sh.j2",
    "project-launch.sh.j2",
    "devshell.sh.j2",
    "remo-host.sh.j2",
    "remo-ide.sh.j2",
    "project-menu.sh.j2",
]


@pytest.mark.parametrize("name", SCRIPTS)
def test_every_up_a_script_issues_is_given_the_computed_mounts(name: str) -> None:
    code = "\n".join(
        ln for ln in render(name, remo_version="1").splitlines() if not ln.lstrip().startswith("#")
    )
    ups = [ln for ln in code.splitlines() if UP.search(ln)]
    if name == "project-menu.sh.j2":
        assert ups == [], "the menu must not start containers itself"
    for line in ups:
        assert "REMO_UP_MOUNTS" in line or "_up_mount" in line or "up_args" in line, (name, line)


def test_a_script_that_builds_up_args_adds_the_mounts_to_them() -> None:
    code = render("remo-host.sh.j2", remo_version="1")
    assert 'up_args+=("${REMO_UP_MOUNTS[@]}")' in code
    assert 'remo_up_mounts "$DEVCONTAINER_BIN" "$name" "$dir" yes' in code
