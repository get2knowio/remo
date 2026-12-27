"""remo-session-shell stops a container only when remo started it, it is the last
remo session, and nothing else is using it (#297).

The rendered script runs in a temp HOME against stateful stub ``devcontainer`` and
``docker`` binaries on an isolated PATH. No real container engine, remo host or
multiplexer is involved: the stubs keep flag files ("running", the start time, the
number of exec sessions, failure switches) and log every call.

Not expressible with the stubs: real engine semantics (that ``.ExecIDs`` drops
finished exec sessions, that ``docker stop`` kills them), a real Zellij HUP of a
whole process group, and the "could not take the lock at exit" path (it needs a
60 s wait).
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import time
from pathlib import Path

import pytest

from tests.unit.test_session_shell import BASH, RELEASE, approve_reference, render, tool_path

pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")

SESSION_ID = "c0ffee123456"


class Host:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.home = root / "home"
        (self.home / ".local" / "bin").mkdir(parents=True)
        self.log = root / "calls.log"
        self.log.write_text("")
        self.flags = root / "flags"
        self.flags.mkdir()
        self.running = self.flags / "running"
        (self.flags / "started").write_text("T1\n")
        (self.flags / "execcount").write_text("0\n")
        (self.home / ".local" / "bin" / "remo-lib.sh").write_text(render("remo-lib.sh.j2"))
        share = self.home / ".local" / "share" / "remo" / "container-tools"
        (share / RELEASE).mkdir(parents=True)
        (share / "CURRENT").write_text(RELEASE + "\n")
        # The tmux role renders remo-term there; remo_container_tools_present
        # fingerprints it (#416).
        (share / RELEASE / "remo-term").write_text("# remo-term\n")
        self.script = self.home / ".local" / "bin" / "remo-session-shell"
        self.script.write_text(render("remo-session-shell.sh.j2"))
        self.launcher = self.script.with_name("project-launch")
        self.launcher.write_text(render("project-launch.sh.j2"))
        self.tools = Path(tool_path(root / "tools", extra=("sha256sum", "shasum", "find", "cksum")))
        self.shims = root / "shims"
        self.shims.mkdir()
        f = self.flags
        # `exec` has four shapes (spec 033): the tools probe, the tar stream, the
        # fixed remo-term script (view / idle / count) and nothing else. Only the
        # viewer is logged as "exec", so the tests' counts keep their meaning.
        self._shim(
            "devcontainer",
            'case "$1" in\n'
            f'  up) echo "up" >>"{self.log}"\n'
            f'      [ -e "{f}/up_delay" ] && sleep 0.5\n'
            f'      touch "{self.running}" ;;\n'
            '  exec) shift\n'
            '    case " $* " in\n'
            '      *" bash -lc "*)\n'
            f'        echo detached >>"{self.log}";\n'
            '        while [ -f "$DETACHED_GATE" ]; do sleep 0.05; done; exit 0 ;;\n'
            '      *" remo-term "*)\n'
            '        for a in "$@"; do verb=$a; done\n'
            '        case "$verb" in\n'
            f'          view) echo "exec" >>"{self.log}"\n'
            '                while [ -n "${GATE:-}" ] && [ -e "$GATE" ]; do sleep 0.05; done\n'
            '                exit "${EXEC_RC:-0}" ;;\n'
            f'          idle) echo "idle" >>"{self.log}"; exit "$(cat "{f}/idle_rc" 2>/dev/null || echo 0)" ;;\n'
            f'          count) echo "count" >>"{self.log}"; cat "{f}/count" 2>/dev/null || echo 0; exit 0 ;;\n'
            '        esac; exit 0 ;;\n'
            f'      *"tar -xf"*) echo "stream" >>"{self.log}"; cat >/dev/null; exit "$(cat "{f}/stream_rc" 2>/dev/null || echo 0)" ;;\n'
            f'      *) echo "probe" >>"{self.log}"; [ -e "{f}/no_tools" ] && exit 1; exit 0 ;;\n'
            '    esac ;;\n'
            "esac",
        )
        self._shim(
            "docker",
            'case "$1" in\n'
            "  info) exit 0 ;;\n"
            f'  ps) [ -e "{f}/ps_fail" ] && exit 1\n'
            f'      case "$*" in *-aq*) [ -e "{f}/exists" ] && echo {SESSION_ID} ;; esac\n'
            f'      [ -e "{self.running}" ] && echo {SESSION_ID}; exit 0 ;;\n'
            f'  inspect) [ -e "{f}/inspect_fail" ] && exit 1\n'
            f'      case "$3" in *StartedAt*) cat "{f}/started" ;; *) cat "{f}/execcount" ;; esac\n'
            "      exit 0 ;;\n"
            f'  stop) echo "stop $*" >>"{self.log}"; rm -f "{self.running}"; exit 0 ;;\n'
            "esac",
        )
        self.project = root / "code" / "demo"
        (self.project / ".devcontainer").mkdir(parents=True)
        (self.project / ".devcontainer" / "devcontainer.json").write_text("{}")
        index = self.home / ".local" / "state" / "remo" / "projects.tsv"
        index.parent.mkdir(parents=True)
        index.write_text(f"demo\t{self.project}\n")
        approve_reference(self.home, self.project)
        self.state = self.home / ".local" / "state" / "remo"

    def _shim(self, name: str, body: str) -> None:
        path = self.shims / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def flag(self, name: str, content: str | None = "") -> None:
        path = self.flags / name
        if content is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(content)

    def start(self, *args: str, **env: str) -> subprocess.Popen[str]:
        full = {
            "PATH": f"{self.shims}:{self.tools}",
            "HOME": str(self.home),
            "SHELL": "/bin/sh",
            **env,
        }
        assert BASH is not None
        return subprocess.Popen(
            [BASH, str(self.script), "--project", "demo", *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=full,
        )

    def run(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        proc = self.start(*args, **env)
        out, err = proc.communicate("x", timeout=60)
        return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)

    def gated(self, name: str = "gate", **env: str) -> tuple[subprocess.Popen[str], Path]:
        """A session parked inside `exec` until its gate file is removed."""
        gate = self.root / name
        gate.touch()
        n = self.calls().count("exec")
        proc = self.start(GATE=str(gate), **env)
        self.wait_execs(n + 1)
        return proc, gate

    def calls(self) -> list[str]:
        return [ln for ln in self.log.read_text().splitlines() if ln]

    def stops(self) -> int:
        return sum(1 for c in self.calls() if c.startswith("stop"))

    def wait_execs(self, n_exec: int) -> None:
        for _ in range(200):
            if self.calls().count("exec") >= n_exec:
                return
            time.sleep(0.05)
        raise AssertionError("session never reached exec")

    def sessions_dir(self) -> Path:
        (d,) = (self.state / "sessions").iterdir()
        return d

    def pids(self) -> list[Path]:
        return list(self.sessions_dir().glob("pid-*"))


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(tmp_path)


def finish(proc: subprocess.Popen[str], gate: Path | None = None) -> str:
    if gate is not None:
        gate.unlink()
    out, _ = proc.communicate("x", timeout=60)
    assert proc.returncode == 0
    return out


# --- the basic rule ---------------------------------------------------------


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
    assert f"stop stop -t 10 {SESSION_ID}" in host.calls()
    assert not host.running.exists()
    assert not host.pids(), "own record must be removed"
    assert not (host.sessions_dir() / "owner").exists()


def test_session_dir_name_carries_the_host_name(host: Host) -> None:
    host.run()
    name = host.sessions_dir().name
    hostname = subprocess.run(["hostname"], capture_output=True, text=True).stdout.strip()
    assert name.startswith(re.sub(r"[^A-Za-z0-9.-]", "", hostname) + "-")


def test_second_session_present_first_exit_does_not_stop_second_does(host: Host) -> None:
    first, gate = host.gated()  # remo starts the container, then waits in exec
    second = host.run()  # attaches to the running container, exits at once
    assert second.returncode == 0, second.stderr
    assert host.stops() == 0, "second (non-owner) exit must not stop it"
    assert "another remo session" in second.stdout or "other remo session" in second.stdout
    finish(first, gate)
    assert host.stops() == 1


def test_owner_exits_first_while_second_still_attached(host: Host) -> None:
    owner, g1 = host.gated("g1")
    second, g2 = host.gated("g2")
    out = finish(owner, g1)
    assert host.stops() == 0, out
    assert "1 other remo session" in out
    assert host.running.exists()
    finish(second, g2)
    assert host.stops() == 1, "the last session out stops what remo started"


def test_two_sessions_starting_at_once(host: Host) -> None:
    host.flag("up_delay")
    gates = [host.root / "ga", host.root / "gb"]
    for g in gates:
        g.touch()
    a = host.start(GATE=str(gates[0]))
    b = host.start(GATE=str(gates[1]))
    host.wait_execs(2)
    finish(a, gates[0])
    assert host.stops() == 0
    assert host.running.exists()
    finish(b, gates[1])
    assert host.stops() == 1


@pytest.mark.parametrize("already_running", [False, True])
def test_exec_failure_follows_the_same_rule(host: Host, already_running: bool) -> None:
    if already_running:
        host.running.touch()
    result = host.run(EXEC_RC="3")
    assert result.returncode == 0, result.stderr
    assert host.stops() == (0 if already_running else 1)


def test_one_shot_exec_command(host: Host) -> None:
    result = host.run("--exec", "true")
    assert result.returncode == 0, result.stderr
    assert host.stops() == 1
    host.running.touch()  # now a container someone else is using
    result = host.run("--exec", "true")
    assert result.returncode == 0, result.stderr
    assert host.stops() == 1
    assert host.running.exists()


# --- ownership survives only for the container remo started -----------------


def _kill_hard(host: Host) -> None:
    victim, gate = host.gated()
    os.kill(victim.pid, signal.SIGKILL)  # no exit path runs
    victim.wait(timeout=30)
    gate.unlink()
    assert host.pids(), "stale record left behind"
    assert host.running.exists()


def test_killed_session_does_not_block_a_later_exit(host: Host) -> None:
    _kill_hard(host)
    result = host.run()  # a later session joins the container remo started
    assert result.returncode == 0, result.stderr
    assert host.stops() == 1, "stale pid pruned; the container remo started is stopped"
    assert not host.pids()


def test_container_restarted_by_someone_else_is_not_stopped(host: Host) -> None:
    """S1 starts X, its pane dies (owner stays); an editor starts X again (same id,
    new start time); S2 exits as the last session. X is the editor's now."""
    _kill_hard(host)
    host.flag("started", "T2\n")
    result = host.run()
    assert result.returncode == 0, result.stderr
    assert host.stops() == 0
    assert host.running.exists()
    assert not (host.sessions_dir() / "owner").exists()


def test_recreated_container_with_another_id_is_left_alone(host: Host) -> None:
    _kill_hard(host)
    (host.sessions_dir() / "owner").write_text("deadbeef0000 T1\n")
    result = host.run()
    assert result.returncode == 0, result.stderr
    assert host.stops() == 0
    assert host.running.exists()


def test_engine_query_failure_at_start_stops_nothing(host: Host) -> None:
    host.flag("ps_fail")
    result = host.run()
    assert result.returncode == 0, result.stderr
    assert host.stops() == 0


def test_engine_query_failure_at_exit_keeps_the_owner_record(host: Host) -> None:
    proc, gate = host.gated()
    host.flag("ps_fail")
    out = finish(proc, gate)
    assert host.stops() == 0
    assert "could not be queried" in out
    assert (host.sessions_dir() / "owner").read_text().strip() == f"{SESSION_ID} T1"
    host.flag("ps_fail", None)
    host.run()  # the engine is back: a later last session can still stop it
    assert host.stops() == 1


# --- other users of the container -------------------------------------------


def test_open_exec_session_keeps_the_container_running(host: Host) -> None:
    proc, gate = host.gated()
    host.flag("execcount", "2\n")
    out = finish(proc, gate)
    assert host.stops() == 0
    assert "another client has a session in it" in out
    assert host.running.exists()


def test_detached_worker_is_protected_before_the_engine_sees_its_exec(host: Host) -> None:
    viewer, viewer_gate = host.gated()
    job_gate = host.root / "detached-gate"
    job_gate.touch()
    assert BASH is not None
    try:
        launched = subprocess.run(
            [BASH, str(host.launcher), "--project", "demo", "--detach", "--exec", "true"],
            env={
                "PATH": f"{host.shims}:{host.tools}",
                "HOME": str(host.home),
                "DETACHED_GATE": str(job_gate),
            },
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert launched.returncode == 0, launched.stderr
        assert "Launched detached" in launched.stdout
        (host.project / ".devcontainer-rebuild").touch()
        concurrent = host.run()
        assert "A rebuild is pending" in concurrent.stdout
        assert (host.project / ".devcontainer-rebuild").exists()
        finish(viewer, viewer_gate)
        assert host.stops() == 0
        assert host.running.exists()
    finally:
        job_gate.unlink()
        if viewer.poll() is None:
            finish(viewer, viewer_gate)


def test_active_external_exec_keeps_an_automatic_rebuild_pending(host: Host) -> None:
    host.running.touch()
    host.flag("execcount", "1\n")
    marker = host.project / ".devcontainer-rebuild"
    marker.touch()
    result = host.run()
    assert result.returncode == 0, result.stderr
    assert "A rebuild is pending; an exec session is active" in result.stdout
    assert marker.exists()


def test_no_exec_sessions_means_stopped(host: Host) -> None:
    proc, gate = host.gated()
    host.flag("execcount", "0\n")
    finish(proc, gate)
    assert host.stops() == 1


@pytest.mark.parametrize("flag", ["inspect_fail"])
def test_inspect_failure_is_treated_as_in_use(host: Host, flag: str) -> None:
    proc, gate = host.gated()
    host.flag(flag)
    out = finish(proc, gate)
    assert host.stops() == 0
    assert "could not be queried" in out


def test_unreadable_exec_count_is_treated_as_in_use(host: Host) -> None:
    proc, gate = host.gated()
    host.flag("execcount", "<no value>\n")
    out = finish(proc, gate)
    assert host.stops() == 0
    assert "another client has a session in it" in out


def test_project_marker_keeps_the_container_running(host: Host) -> None:
    proc, gate = host.gated()
    (host.project / ".devcontainer-keep-running").touch()  # created mid-session
    out = finish(proc, gate)
    assert host.stops() == 0
    assert ".devcontainer-keep-running exists" in out
    assert host.running.exists()


def test_host_marker_keeps_the_container_running(host: Host) -> None:
    proc, gate = host.gated()
    (host.state / "keep-running").touch()
    out = finish(proc, gate)
    assert host.stops() == 0
    assert "keep-running exists" in out
    assert host.running.exists()


def test_removing_the_markers_restores_the_default(host: Host) -> None:
    marker = host.project / ".devcontainer-keep-running"
    marker.touch()
    host.run()
    assert host.stops() == 0
    marker.unlink()
    host.run()  # owner record was kept by the first run
    assert host.stops() == 1


# --- signals ----------------------------------------------------------------


@pytest.mark.parametrize("sig", [signal.SIGHUP, signal.SIGTERM])
def test_hangup_and_term_clean_up_the_record_and_do_not_stop(host: Host, sig: int) -> None:
    proc, gate = host.gated()
    assert host.pids()
    os.kill(proc.pid, sig)
    gate.unlink()
    proc.communicate("x", timeout=60)
    assert proc.returncode != 0, "terminated by the signal, not a normal exit"
    assert not host.pids(), "the EXIT trap removes this shell's record"
    assert not (host.sessions_dir() / "lock").exists()
    assert host.stops() == 0
    assert host.running.exists()
    # the container remo started still stops at the next last exit
    host.run()
    assert host.stops() == 1


# --- the lock ---------------------------------------------------------------


def _lock(host: Host, holder_pid: int) -> Path:
    lock = host.sessions_dir() / "lock"
    lock.mkdir()
    (lock / "pid").write_text(f"{holder_pid}\n")
    return lock


def test_dead_holder_lock_is_broken(host: Host) -> None:
    host.run()
    _lock(host, 999999)
    result = host.run()
    assert result.returncode == 0, result.stderr
    assert host.stops() == 2


def test_live_slow_holder_is_waited_for(host: Host) -> None:
    host.run()
    lock = host.sessions_dir() / "lock"
    holder = subprocess.Popen(["sh", "-c", f"sleep 1; rm -rf '{lock}'"])
    _lock(host, holder.pid)
    began = time.monotonic()
    result = host.run()
    waited = time.monotonic() - began
    holder.wait(timeout=10)
    assert result.returncode == 0, result.stderr
    assert waited >= 0.8, "the session must wait for a live lock holder"
    assert host.stops() == 2


def test_lock_over_two_minutes_old_is_broken_even_with_a_live_pid(host: Host) -> None:
    host.run()
    holder = subprocess.Popen(["sleep", "60"])  # a reused pid, say
    try:
        lock = _lock(host, holder.pid)
        old = time.time() - 300
        os.utime(lock, (old, old))
        result = host.run()
    finally:
        holder.kill()
        holder.wait()
    assert result.returncode == 0, result.stderr
    assert host.stops() == 2


def _darwin_host(host: Host, scutil: str | None) -> Path:
    """Make the script believe it is on macOS: a `uname` shim, optional `scutil`."""
    host._shim("uname", "echo Darwin")
    (host.tools / "uname").unlink(missing_ok=True)
    if scutil is not None:
        host._shim("scutil", scutil)
    host.run()
    return host.sessions_dir()


def test_macos_uses_the_stable_local_host_name(host: Host) -> None:
    d = _darwin_host(host, 'echo "my-mac"')
    assert d.name.startswith("my-mac-")


def test_macos_falls_back_to_hostname_when_scutil_fails_or_is_absent(host: Host) -> None:
    hostname = subprocess.run(["hostname"], capture_output=True, text=True).stdout.strip()
    expected = re.sub(r"[^A-Za-z0-9.-]", "", hostname) + "-"
    d = _darwin_host(host, "exit 1")
    assert d.name.startswith(expected)


def test_macos_without_scutil_falls_back_to_hostname(tmp_path: Path) -> None:
    host = Host(tmp_path)
    hostname = subprocess.run(["hostname"], capture_output=True, text=True).stdout.strip()
    d = _darwin_host(host, None)
    assert d.name.startswith(re.sub(r"[^A-Za-z0-9.-]", "", hostname) + "-")


def test_other_platforms_ignore_scutil(host: Host) -> None:
    # Pin `uname` so the test means the same thing on a macOS runner, where the
    # real `uname` says Darwin and `scutil` would rightly be used.
    host._shim("uname", "echo Linux")
    host._shim("scutil", 'echo "my-mac"')  # present, but uname is not Darwin
    host.run()
    assert not host.sessions_dir().name.startswith("my-mac-")
