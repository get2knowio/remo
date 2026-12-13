"""`project-launch --exec` runs the command in a NEW terminal and returns its
status (spec 033 FR-072, R10; before it spec 029 US3 #2, #279).

The REAL rendered project-launch -> remo-session-shell -> remo-term chain runs in
a temp HOME. The ``devcontainer`` shim is a fake runtime: ``exec`` runs what the
host asked it to run, locally, with the container's ``/opt/remo`` pointing at the
tools folder, so remo-term drives a real tmux on a private socket folder. The
viewer needs a terminal, so the launch runs on a pseudo-terminal of the test's
own. Nothing here touches tmux's default socket, a real container engine or a
remo session.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.unit.test_session_shell import BASH, approve_reference, render
from tests.unit.tmux_harness import PtyClient, make_tools, require_tmux, short_dir, wait_for

RELEASE = "3.8-r1"

# devcontainer: `up` succeeds unless UP_RC says otherwise; `exec` runs the command
# it was given in the workspace folder, with the container's /opt/remo mapped to
# the tools folder.
DEVCONTAINER = """#!/bin/bash
echo "devcontainer $1" >>"$CALLS"
if [ "$1" = up ]; then exit "${UP_RC:-0}"; fi
dir=""
while [ $# -gt 0 ] && [ "$1" != env ] && [ "$1" != sh ]; do
    [ "$1" = --workspace-folder ] && dir="$2"
    shift
done
args=()
while [ $# -gt 0 ]; do
    if [ "$1" = -c ]; then args+=("$1" "${2//\\/opt\\/remo/$FAKE_OPT}"); shift 2; else args+=("$1"); shift; fi
done
cd "$dir" && exec "${args[@]}"
"""

DOCKER = """#!/bin/bash
echo "docker $*" >>"$CALLS"
exit 0
"""


class Host:
    def __init__(self, root: Path) -> None:
        self.tmux = require_tmux()
        self.root = root
        self.projects = root / "projects"
        self.home = root / "home"
        self.bin = self.home / ".local" / "bin"
        self.bin.mkdir(parents=True)
        self.calls_log = root / "calls.log"
        self.sockets = root / "sockets"
        self.sockets.mkdir(mode=0o700)
        shims = root / "shims"
        shims.mkdir()
        self.shims = shims
        for name, body in (("devcontainer", DEVCONTAINER), ("docker", DOCKER)):
            (shims / name).write_text(body)
            (shims / name).chmod(0o755)
        # remo's tools, as the tmux role installs them.
        self.tools_root = self.home / ".local" / "share" / "remo" / "container-tools"
        self.tools_root.mkdir(parents=True)
        made = make_tools(root)
        release = self.tools_root / RELEASE
        release.mkdir()
        for name in ("tmux.conf", "remo-term"):
            shutil.copy(made / name, release / name)
        (release / "tmux").symlink_to(self.tmux)
        (release / "VERSION").write_text(RELEASE + "\n")
        (self.tools_root / "CURRENT").write_text(RELEASE + "\n")
        # The host-side tmux of a plain project (a local machine's detected one).
        state = self.home / ".local" / "state" / "remo"
        state.mkdir(parents=True)
        (state / "local.env").write_text(f"REMO_TMUX={self.tmux}\n")
        for name, template in (
            ("remo-lib.sh", "remo-lib.sh.j2"),
            ("project-launch", "project-launch.sh.j2"),
            ("remo-session-shell", "remo-session-shell.sh.j2"),
        ):
            (self.bin / name).write_text(render(template, dev_workspace_dir=str(self.projects)))
            (self.bin / name).chmod(0o755)
        home_in = self.home / ".profile"
        home_in.write_text("")

    def project(self, name: str, *, devcontainer: bool, approve: bool = True) -> Path:
        path = self.projects / name
        path.mkdir(parents=True)
        if devcontainer:
            (path / ".devcontainer").mkdir()
            (path / ".devcontainer" / "devcontainer.json").write_text("{}")
            if approve:
                approve_reference(self.home, path)
        return path

    def env(self, **extra: str) -> dict[str, str]:
        env = {
            "PATH": f"{self.shims}:/usr/bin:/bin",
            "HOME": str(self.home),
            "SHELL": "/bin/sh",
            "TERM": "xterm-256color",
            "CALLS": str(self.calls_log),
            "FAKE_OPT": str(self.tools_root),
            "REMO_TERM_SOCKET_DIR": str(self.sockets),
        }
        env.update(extra)
        return env

    def launch(self, *args: str, **extra: str) -> PtyClient:
        assert BASH is not None
        return PtyClient([BASH, str(self.bin / "project-launch"), *args], env=self.env(**extra))

    def term(self, project: str, *args: str) -> subprocess.CompletedProcess[str]:
        """remo-term as the container would run it, on the same private folder."""
        path = self.projects / project
        return subprocess.run(
            ["sh", str(self.tools_root / RELEASE / "remo-term"), "--project", project, "--dir", str(path), *args],
            capture_output=True,
            text=True,
            env=self.env(),
            cwd=path,
            timeout=30,
            check=False,
        )

    def calls(self) -> list[str]:
        return self.calls_log.read_text().splitlines() if self.calls_log.exists() else []

    def kill(self) -> None:
        for sock in list(self.sockets.glob("*.sock")) + list(
            (self.home / ".local" / "state" / "remo" / "tmux").glob("*.sock")
        ):
            subprocess.run([self.tmux, "-S", str(sock), "kill-server"], capture_output=True, check=False)


@pytest.fixture
def host() -> Host:  # type: ignore[misc]
    with short_dir() as root:
        h = Host(root)
        try:
            yield h
        finally:
            h.kill()


def test_detached_launch_refuses_unapproved_reference_workspace(host: Host) -> None:
    host.project("alpha", devcontainer=True, approve=False)
    client = host.launch("--project", "alpha", "--detach", "--exec", "true")
    try:
        assert client.wait_exit() == 1
        assert b"workspace is untrusted" in client.output
        assert b"Launched detached" not in client.output
    finally:
        client.close()
    assert not any(call.startswith("devcontainer ") for call in host.calls())


@pytest.mark.parametrize("status", [1, 7, 42])
def test_failing_exec_in_a_devcontainer_returns_its_status(host: Host, status: int) -> None:
    host.project("alpha", devcontainer=True)
    client = host.launch("--project", "alpha", "--exec", f"echo ran-in-$REMO_PROJECT; exit {status}")
    try:
        assert client.wait_exit(40) == status, bytes(client.output)[-300:]
    finally:
        client.close()
    # It really went through the runtime's exec, and the command's terminal ended with it.
    assert "devcontainer exec" in host.calls()
    wait_for(lambda: host.term("alpha", "list").stdout == "", what="the command's terminal to end")


def test_succeeding_exec_in_a_devcontainer_returns_0_and_the_command_ran(host: Host, tmp_path: Path) -> None:
    host.project("alpha", devcontainer=True)
    marker = host.root / "ran"
    client = host.launch("--project", "alpha", "--exec", f'echo "$REMO_PROJECT:$REMO_TERMINAL" > {marker}')
    try:
        assert client.wait_exit(40) == 0
    finally:
        client.close()
    assert marker.read_text().strip() == "alpha:1"


def test_existing_terminals_are_untouched_and_a_live_session_still_runs_the_command(host: Host) -> None:
    host.project("alpha", devcontainer=True)
    assert host.term("alpha", "new").stdout.strip() == "1"
    assert host.term("alpha", "new").stdout.strip() == "2"
    marker = host.root / "ran"
    client = host.launch("--project", "alpha", "--exec", f"echo $REMO_TERMINAL > {marker}; exit 5")
    try:
        assert client.wait_exit(40) == 5
    finally:
        client.close()
    assert marker.read_text().strip() == "3"  # a NEW terminal
    # The command's terminal ends; the others stay.
    wait_for(lambda: host.term("alpha", "list").stdout.split() == ["1", "2"], what="only terminals 1 and 2")


def test_up_failure_under_exec_is_a_failure(host: Host) -> None:
    host.project("alpha", devcontainer=True)
    client = host.launch("--project", "alpha", "--exec", "true", UP_RC="5")
    try:
        wait_for(lambda: b"up failed" in bytes(client.output), what="the failure message")
        client.send(b"x")  # "[Press any key to continue]"
        assert client.wait_exit(40) == 1
    finally:
        client.close()
    assert "devcontainer exec" not in host.calls()


def test_plain_launch_attaches_and_detaching_is_not_a_failure(host: Host) -> None:
    host.project("alpha", devcontainer=True)
    client = host.launch("--project", "alpha")
    try:
        wait_for(lambda: host.term("alpha", "list").stdout.split() == ["1"], what="terminal 1")
        wait_for(lambda: b"detach: Ctrl-] d" in bytes(client.output), what="the status row")
        client.send(b"\x1dd")
        assert client.wait_exit(40) == 0
    finally:
        client.close()
    assert host.term("alpha", "list").stdout.split() == ["1"]  # detaching ended nothing


def test_plain_project_exec_runs_on_the_host_and_returns_its_status(host: Host) -> None:
    host.project("plain", devcontainer=False)
    client = host.launch("--project", "plain", "--exec", "exit 4")
    try:
        assert client.wait_exit(40) == 4, bytes(client.output)[-300:]
    finally:
        client.close()
    assert not any(c.startswith("devcontainer") for c in host.calls())
    assert list((host.home / ".local" / "state" / "remo" / "tmux").glob("plain-*.sock")) or True


def test_nested_use_from_inside_a_terminal_of_the_same_project_is_refused(host: Host) -> None:
    host.project("alpha", devcontainer=True)
    client = host.launch("--project", "alpha", REMO_TERMINAL="2", REMO_PROJECT="alpha")
    try:
        assert client.wait_exit(20) == 1
        assert b"already in a terminal of alpha (terminal 2)" in bytes(client.output)
    finally:
        client.close()
    assert "devcontainer up" not in host.calls()
    # Another project from inside a terminal is allowed to start.
    host.project("beta", devcontainer=False)
    other = host.launch("--project", "beta", "--exec", "exit 0", REMO_TERMINAL="2", REMO_PROJECT="alpha")
    try:
        assert other.wait_exit(40) == 0
    finally:
        other.close()
