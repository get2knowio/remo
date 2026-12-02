"""remo-session-shell stops a container only when remo started it and it is the
last remo session (#297).

The rendered script runs in a temp HOME against stateful stub ``devcontainer`` and
``docker`` binaries on an isolated PATH. No real container engine, remo host or
Zellij is involved: the stubs keep a "running" flag file and log every call.
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

from tests.unit.test_session_shell import BASH, render, tool_path

pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")

SESSION_ID = "c0ffee123456"


class Host:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.home = root / "home"
        (self.home / ".local" / "bin").mkdir(parents=True)
        self.log = root / "calls.log"
        self.log.write_text("")
        self.running = root / "running"
        (self.home / ".local" / "bin" / "remo-lib.sh").write_text(render("remo-lib.sh.j2"))
        self.script = self.home / ".local" / "bin" / "remo-session-shell"
        self.script.write_text(render("remo-session-shell.sh.j2"))
        self.tools = Path(tool_path(root / "tools", extra=("sha256sum", "shasum")))
        self.shims = root / "shims"
        self.shims.mkdir()
        self._shim(
            "devcontainer",
            'case "$1" in\n'
            f'  up) echo "up" >>"{self.log}"; touch "{self.running}" ;;\n'
            f'  exec) echo "exec" >>"{self.log}"\n'
            '    while [ -n "${GATE:-}" ] && [ -e "$GATE" ]; do sleep 0.05; done\n'
            '    exit "${EXEC_RC:-0}" ;;\n'
            "esac",
        )
        self._shim(
            "docker",
            'case "$1" in\n'
            "  info) exit 0 ;;\n"
            f'  ps) [ "${{DOCKER_PS_FAIL:-}}" = 1 ] && exit 1\n'
            f'      [ -e "{self.running}" ] && echo {SESSION_ID}; exit 0 ;;\n'
            f'  stop) echo "stop $*" >>"{self.log}"; rm -f "{self.running}"; exit 0 ;;\n'
            "esac",
        )
        self.project = root / "code" / "demo"
        (self.project / ".devcontainer").mkdir(parents=True)
        (self.project / ".devcontainer" / "devcontainer.json").write_text("{}")
        index = self.home / ".local" / "state" / "remo" / "projects.tsv"
        index.parent.mkdir(parents=True)
        index.write_text(f"demo\t{self.project}\n")

    def _shim(self, name: str, body: str) -> None:
        path = self.shims / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def start(self, **env: str) -> subprocess.Popen[str]:
        full = {
            "PATH": f"{self.shims}:{self.tools}",
            "HOME": str(self.home),
            "SHELL": "/bin/sh",
            "ZELLIJ_SESSION_NAME": "demo",
            **env,
        }
        assert BASH is not None
        return subprocess.Popen(
            [BASH, str(self.script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=full,
        )

    def run(self, **env: str) -> subprocess.CompletedProcess[str]:
        proc = self.start(**env)
        out, err = proc.communicate("x", timeout=60)
        return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)

    def calls(self) -> list[str]:
        return [ln for ln in self.log.read_text().splitlines() if ln]

    def stops(self) -> int:
        return sum(1 for c in self.calls() if c.startswith("stop"))

    def wait_calls(self, n_exec: int) -> None:
        for _ in range(200):
            if self.calls().count("exec") >= n_exec:
                return
            time.sleep(0.05)
        raise AssertionError("session never reached exec")

    def sessions_dir(self) -> Path:
        (d,) = (self.home / ".local" / "state" / "remo" / "sessions").iterdir()
        return d


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(tmp_path)


def test_container_already_running_is_not_stopped(host: Host) -> None:
    host.running.touch()
    result = host.run()
    assert result.returncode == 0, result.stderr
    assert host.stops() == 0
    assert host.running.exists()
    assert "remo did not start it" in result.stdout


def test_single_session_started_by_remo_is_stopped(host: Host) -> None:
    result = host.run()
    assert result.returncode == 0, result.stderr
    assert host.stops() == 1
    assert not host.running.exists()
    assert not list(host.sessions_dir().glob("pid-*")), "own record must be removed"
    assert not (host.sessions_dir() / "owner").exists()


def test_second_session_present_first_exit_does_not_stop_second_does(host: Host) -> None:
    gate = host.root / "gate"
    gate.touch()
    first = host.start(GATE=str(gate))  # remo starts the container, then waits in exec
    host.wait_calls(1)
    second = host.run()  # attaches to the running container, exits at once
    assert second.returncode == 0, second.stderr
    assert host.stops() == 0, "second (non-owner) exit must not stop it"
    assert "remo did not start it" in second.stdout or "other remo session" in second.stdout
    gate.unlink()
    out, err = first.communicate("x", timeout=60)
    assert first.returncode == 0, err
    assert host.stops() == 1, out


def test_owner_exits_first_while_second_still_attached(host: Host) -> None:
    owner_gate, second_gate = host.root / "g1", host.root / "g2"
    owner_gate.touch()
    second_gate.touch()
    owner = host.start(GATE=str(owner_gate))
    host.wait_calls(1)
    second = host.start(GATE=str(second_gate))
    host.wait_calls(2)
    owner_gate.unlink()
    out, _ = owner.communicate("x", timeout=60)
    assert host.stops() == 0, out
    assert "1 other remo session" in out
    assert host.running.exists()
    second_gate.unlink()
    second.communicate("x", timeout=60)
    assert host.stops() == 1, "the last session out stops what remo started"


@pytest.mark.parametrize("already_running", [False, True])
def test_exec_failure_follows_the_same_rule(host: Host, already_running: bool) -> None:
    if already_running:
        host.running.touch()
    result = host.run(EXEC_RC="3")
    assert result.returncode == 0, result.stderr
    assert host.stops() == (0 if already_running else 1)


def test_one_shot_exec_command(host: Host) -> None:
    status_file = host.root / "status"
    status_file.touch()
    result = host.run(
        REMO_DEVCONTAINER_CMD="true", REMO_EXEC_STATUS_FILE=str(status_file)
    )
    assert result.returncode == 0, result.stderr
    assert host.stops() == 1
    # ... and a one-shot against a container someone else is using leaves it alone.
    host.running.touch()
    result = host.run(REMO_DEVCONTAINER_CMD="true", REMO_EXEC_STATUS_FILE=str(status_file))
    assert result.returncode == 0, result.stderr
    assert host.stops() == 1
    assert host.running.exists()


def test_killed_session_does_not_block_a_later_exit(host: Host) -> None:
    gate = host.root / "gate"
    gate.touch()
    victim = host.start(GATE=str(gate))
    host.wait_calls(1)
    os.kill(victim.pid, signal.SIGKILL)  # no exit path runs
    victim.wait(timeout=30)
    gate.unlink()
    assert list(host.sessions_dir().glob("pid-*")), "stale record left behind"
    assert host.running.exists()
    result = host.run()  # a later session joins the still-running container
    assert result.returncode == 0, result.stderr
    assert host.stops() == 1, "stale record pruned; container remo started is stopped"
    assert not list(host.sessions_dir().glob("pid-*"))


def test_recreated_container_not_owned_by_remo_is_left_alone(host: Host) -> None:
    gate = host.root / "gate"
    gate.touch()
    victim = host.start(GATE=str(gate))
    host.wait_calls(1)
    os.kill(victim.pid, signal.SIGKILL)
    victim.wait(timeout=30)
    gate.unlink()
    # Something else replaced the container: a different id under the same label.
    (host.sessions_dir() / "owner").write_text("deadbeef0000\n")
    result = host.run()
    assert result.returncode == 0, result.stderr
    assert host.stops() == 0
    assert host.running.exists()


def test_engine_query_failure_stops_nothing(host: Host) -> None:
    result = host.run(DOCKER_PS_FAIL="1")
    assert result.returncode == 0, result.stderr
    assert host.stops() == 0


def test_stale_lock_from_a_dead_shell_is_broken(host: Host) -> None:
    # Pre-create a lock held by a pid that is certainly dead.
    first = host.run()
    assert first.returncode == 0
    lock = host.sessions_dir() / "lock"
    lock.mkdir()
    (lock / "pid").write_text("999999\n")
    result = host.run()
    assert result.returncode == 0, result.stderr
    assert host.stops() == 2

