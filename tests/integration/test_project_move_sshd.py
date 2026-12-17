"""`remo projects move` between this machine and a real SSH server (spec 041 US3).

The "local" host is a temp HOME reached through the real ``LocalAccess``; the
"remote" host is the throwaway OpenSSH server of ``sshd_fixture``, whose
sessions get a temp HOME of their own, reached through the real ``SshAccess``
(BatchMode, ControlMaster). Both sides run the rendered host scripts. A
project with an uncommitted change, an untracked file and a stash goes
local → remote and back, and each change survives both trips.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from jinja2 import Environment

from remo_cli.core.config import LOCAL_HOST_TYPE
from remo_cli.core.errors import PreconditionError
from remo_cli.models.host import KnownHost
from remo_cli.providers import project_move
from tests.integration.sshd_fixture import (
    SshdServer,
    close_masters,
    missing_tools,
    require_or_skip,
    start_sshd,
    stop_sshd,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = REPO_ROOT / "ansible" / "roles" / "user_setup" / "templates"


def _render(name: str, projects: Path) -> str:
    ctx = {"dev_workspace_dir": str(projects), "devcontainer_cli_bin": "devcontainer", "devcontainer_up_extra_args": ""}
    return Environment(autoescape=False).from_string((TEMPLATES / name).read_text()).render(**ctx)


def _install_scripts(home: Path, projects: Path) -> None:
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    projects.mkdir(parents=True)
    (bin_dir / "remo-lib.sh").write_text(_render("remo-lib.sh.j2", projects))
    script = bin_dir / "remo-host"
    script.write_text(_render("remo-host.sh.j2", projects))
    script.chmod(0o755)


@pytest.fixture(scope="module")
def remote(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[SshdServer, Path]]:
    require_or_skip(missing_tools())
    base = tmp_path_factory.mktemp("move-sshd")
    remote_home = base / "remote-home"
    _install_scripts(remote_home, remote_home / "projects")
    server = start_sshd(base / "sshd", session_env={"HOME": str(remote_home)})
    try:
        yield server, remote_home
    finally:
        stop_sshd(server)


@pytest.fixture
def hosts(remote, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, KnownHost]]:
    server, _ = remote
    control_dir = Path(tempfile.mkdtemp(prefix="ctl-", dir=server.root))
    for key, value in server.env().items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("REMO_SSH_CONTROL_DIR", str(control_dir))
    monkeypatch.setenv("REMO_HOME", str(tmp_path / "remo-home"))
    monkeypatch.delenv("REMO_SSH_IDENTITY_FILE", raising=False)
    # This machine as the `local` host: a temp HOME set up as `remo local setup` would.
    local_home = tmp_path / "local-home"
    _install_scripts(local_home, local_home / "projects")
    (local_home / ".local" / "bin" / "project-menu").write_text("#!/bin/sh\n")
    state = local_home / ".local" / "state" / "remo"
    state.mkdir(parents=True)
    (state / "local.env").write_text(f"REMO_BASH={shutil.which('bash')}\n")
    monkeypatch.setenv("HOME", str(local_home))
    for key in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(key, "t")
    for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, "t@t")
    known = {
        "local": KnownHost(type=LOCAL_HOST_TYPE, name="local", host="localhost", user="me"),
        "fixture": server.host_entry("fixture"),
    }

    def resolve(name: str) -> KnownHost:
        if name not in known:
            raise PreconditionError(f"No host named '{name}' is registered.")
        return known[name]

    monkeypatch.setattr(project_move, "resolve_host", resolve)
    try:
        yield known
    finally:
        close_masters(control_dir)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def _move(known: dict[str, KnownHost], to: str) -> project_move.MoveResult:
    return project_move.move_project(
        project_move.MoveOptions(name="app", to=to),
        confirm=lambda _prompt: False,
        progress=lambda _msg: None,
        registered=lambda: list(known.values()),
        repoint=lambda *_: 0,
    )


def test_round_trip_keeps_uncommitted_work_and_the_stash(hosts, remote, tmp_path: Path) -> None:
    _, remote_home = remote
    local_projects = tmp_path / "local-home" / "projects"
    repo = local_projects / "app"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("one\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    (repo / "README.md").write_text("one\nstashed\n")
    _git(repo, "stash", "push", "-q", "-m", "keep")
    (repo / "README.md").write_text("one\nuncommitted\n")
    (repo / "notes.txt").write_text("untracked\n")

    there = _move(hosts, "fixture")
    assert there.source == "local" and there.outcome == "moved"
    moved = remote_home / "projects" / "app"
    assert (moved / "README.md").read_text() == "one\nuncommitted\n"
    assert (moved / "notes.txt").read_text() == "untracked\n"
    assert "keep" in _git(moved, "stash", "list")
    assert not repo.exists() and there.backup and Path(there.backup).is_dir()

    back = _move(hosts, "local")
    assert back.source == "fixture"
    assert (repo / "README.md").read_text() == "one\nuncommitted\n"
    assert "keep" in _git(repo, "stash", "list")
    assert not moved.exists()
    assert [b.project for b in project_move.list_backups(hosts["fixture"])] == ["app"]
    # Moving it again from where it no longer is: already moved.
    again = _move(hosts, "local")
    assert again.outcome == "already-moved"
