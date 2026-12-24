"""`remo shell -L` against a real sshd (spec 037 US1, FR-001..FR-005).

``shell_connect`` builds the argv exactly as it does for a user; the test
swaps only the remote command (``project-launch`` is not installed on the
fixture) for a short ``sleep`` and runs the real ``ssh``. The service at the
far end of each forward is a local HTTP server, because the fixture's
"remote" host is this machine.

Regressions: (b) the GatewayPorts listener, (c)/(d) a forward outliving the
session, and (f) a session that ran without its forward all reproduced
against the pre-037 argv (research R1-R3).
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import tempfile
import termios
import threading
import time
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from remo_cli.core.errors import PreconditionError
from remo_cli.core.host_access import get_host_access
from tests.integration.sshd_fixture import (
    SshdServer,
    free_port,
    port_is_listening,
    start_http_server,
)

REAL_RUN = subprocess.run


@pytest.fixture
def http_service(tmp_path):
    (tmp_path / "index.html").write_text("remo-forward-ok\n")
    process, port = start_http_server(tmp_path)
    try:
        yield port
    finally:
        process.terminate()
        process.wait(timeout=5)


@pytest.fixture
def quiet_terminal(mocker):
    """shell_connect saves/restores the user's tty; pytest has none. The
    timezone probe shells out too, and only the ssh call is under test."""
    mocker.patch("remo_cli.core.ssh.detect_timezone", return_value="")
    mocker.patch("remo_cli.core.ssh.termios.tcgetattr", side_effect=termios.error)
    mocker.patch("remo_cli.core.ssh.sys.stdin", MagicMock(fileno=lambda: 0))
    mocker.patch("remo_cli.core.ssh.reset_terminal")


class _Session:
    """Runs shell_connect with the remote command replaced, recording argv/rc."""

    def __init__(self, mocker, remote_command: str, *, extra_ssh_opts: tuple[str, ...] = ()):
        self.argv: list[str] | None = None
        self.returncode: int | None = None
        self.remote_command = remote_command
        self.extra_ssh_opts = extra_ssh_opts
        mocker.patch("remo_cli.core.ssh.subprocess.run", side_effect=self._run)

    def _run(self, argv, env=None, **_kwargs):
        self.argv = list(argv)
        real = [argv[0], *self.extra_ssh_opts, *argv[1:-1], self.remote_command]
        completed = REAL_RUN(
            real,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=60,
            check=False,
        )
        self.returncode = completed.returncode
        self.stderr = completed.stderr.decode(errors="replace")
        return completed


def _fetch_through(port: int, results: dict, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if port_is_listening(port):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
                    results["body"] = r.read().decode()
                    return
            except OSError as exc:
                results["error"] = str(exc)
        time.sleep(0.05)


def _connect_with_forward(server: SshdServer, local: int, remote: int) -> None:
    from remo_cli.core.ssh import shell_connect

    shell_connect(server.host_entry(), [f"{local}:{remote}"], True, project="A")


def _wait_closed(port: int, within: float = 2.0) -> bool:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if not port_is_listening(port):
            return True
        time.sleep(0.05)
    return not port_is_listening(port)


PROC_NET_TCP = Path("/proc/net/tcp")


def _proc_listen_addresses(port: int) -> set[str]:
    """IPv4 listen addresses for *port* from /proc/net/tcp (LISTEN = 0A)."""
    found: set[str] = set()
    for line in PROC_NET_TCP.read_text().splitlines()[1:]:
        fields = line.split()
        address, hex_port = fields[1].split(":")
        if int(hex_port, 16) == port and fields[3] == "0A":
            octets = [str(int(address[i : i + 2], 16)) for i in range(0, 8, 2)]
            found.add(".".join(reversed(octets)))
    return found


def _lsof_listen_addresses(port: int) -> set[str]:
    """IPv4 listen addresses for *port* from ``lsof`` — macOS has no
    /proc/net/tcp (#406). A wildcard listener (``*:PORT``) is reported as
    ``0.0.0.0``, the same answer /proc gives, so it fails the loopback check.
    REAL_RUN: the tests patch ``subprocess.run`` to intercept remo's ssh call."""
    result = REAL_RUN(
        ["lsof", "-nP", f"-i4TCP:{port}", "-sTCP:LISTEN", "-Fn"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    found: set[str] = set()
    for line in result.stdout.splitlines():
        if not line.startswith("n"):
            continue
        address, _, listened = line[1:].rpartition(":")
        if listened == str(port):
            found.add("0.0.0.0" if address == "*" else address)
    return found


def _listen_addresses(port: int) -> set[str]:
    if PROC_NET_TCP.exists():
        return _proc_listen_addresses(port)
    return _lsof_listen_addresses(port)


def test_lsof_reader_agrees_with_the_kernel_table():
    """The macOS reader, checked where both readers exist: a loopback and a
    wildcard listener read the same through lsof as through /proc."""
    if not PROC_NET_TCP.exists() or shutil.which("lsof") is None:
        pytest.skip("needs both /proc/net/tcp and lsof to compare them")
    with socket.socket() as loopback, socket.socket() as wildcard:
        loopback.bind(("127.0.0.1", 0))
        loopback.listen()
        wildcard.bind(("0.0.0.0", 0))
        wildcard.listen()
        for sock, expected in ((loopback, {"127.0.0.1"}), (wildcard, {"0.0.0.0"})):
            port = sock.getsockname()[1]
            assert _proc_listen_addresses(port) == expected
            assert _lsof_listen_addresses(port) == expected


@pytest.mark.usefixtures("quiet_terminal")
class TestForwarding:
    def test_forward_reaches_the_service(self, sshd_env, http_service, mocker):
        local = free_port()
        session = _Session(mocker, "sleep 3")
        results: dict = {}
        probe = threading.Thread(target=_fetch_through, args=(local, results))
        probe.start()
        _connect_with_forward(sshd_env, local, http_service)
        probe.join()
        assert session.returncode == 0, session.stderr
        assert results.get("body") == "remo-forward-ok\n"

    @pytest.mark.skipif(
        not PROC_NET_TCP.exists() and shutil.which("lsof") is None,
        reason="reads listeners from /proc/net/tcp (Linux) or lsof (macOS); neither is here",
    )
    def test_listener_is_loopback_even_with_gateway_ports(self, sshd_env, http_service, mocker):
        """FR-001: a user `GatewayPorts yes` must not expose the forward.
        A command-line `-o` stands in for the user's ssh_config entry
        (remo sets no GatewayPorts of its own, so ssh would read the config's)."""
        local = free_port()
        session = _Session(mocker, "sleep 3", extra_ssh_opts=("-o", "GatewayPorts=yes"))
        seen: dict = {}

        def _look():
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and not seen.get("addresses"):
                seen["addresses"] = _listen_addresses(local)
                time.sleep(0.05)

        probe = threading.Thread(target=_look)
        probe.start()
        _connect_with_forward(sshd_env, local, http_service)
        probe.join()
        assert session.returncode == 0, session.stderr
        assert seen["addresses"] == {"127.0.0.1"}

    def test_forward_ends_with_the_session(self, sshd_env, http_service, mocker):
        """FR-002 with no ControlMaster yet: the session must not become a
        persisting master that keeps serving the forward."""
        local = free_port()
        _Session(mocker, "sleep 2")
        results: dict = {}
        probe = threading.Thread(target=_fetch_through, args=(local, results))
        probe.start()
        _connect_with_forward(sshd_env, local, http_service)
        probe.join()
        assert results.get("body") == "remo-forward-ok\n"
        assert _wait_closed(local), f"127.0.0.1:{local} still served after the session ended"

    def test_same_port_is_free_again_right_after_the_session(
        self, sshd_env, http_service, mocker
    ):
        """Story 1: a second `-L PORT` a moment later succeeds, even though
        the connection the forward served lingers in TIME_WAIT on PORT.
        Regression: the pre-check refused it as "already in use"."""
        local = free_port()
        for _ in range(2):
            session = _Session(mocker, "sleep 2")
            results: dict = {}
            probe = threading.Thread(target=_fetch_through, args=(local, results))
            probe.start()
            _connect_with_forward(sshd_env, local, http_service)
            probe.join()
            assert session.returncode == 0, session.stderr
            assert results.get("body") == "remo-forward-ok\n"
            assert _wait_closed(local)

    def test_forward_ends_even_with_a_warm_master(self, sshd_env, http_service, mocker):
        """FR-002 with the master the pre-connect probe leaves behind."""
        host = sshd_env.host_entry()
        prefix = get_host_access(host).command_prefix(host, batch=True)
        warm = REAL_RUN([*prefix, "true"], capture_output=True, timeout=30, check=False)
        assert warm.returncode == 0, warm.stderr
        local = free_port()
        _Session(mocker, "sleep 2")
        results: dict = {}
        probe = threading.Thread(target=_fetch_through, args=(local, results))
        probe.start()
        _connect_with_forward(sshd_env, local, http_service)
        probe.join()
        assert results.get("body") == "remo-forward-ok\n"
        assert _wait_closed(local), f"127.0.0.1:{local} still served after the session ended"
        check = REAL_RUN(
            [*prefix[:-1], "-O", "check", prefix[-1]], capture_output=True, timeout=10, check=False
        )
        assert check.returncode == 0, "the shared master should be untouched"

    def test_forward_ends_even_when_ssh_config_shares_connections(
        self, sshd_env, http_service, mocker, tmp_path
    ):
        """FR-002 when the user's own ssh_config turns on connection sharing:
        the session must still own its forwards. `-F` stands in for the
        user's ~/.ssh/config (a config file ranks below command-line options)."""
        # A short directory: a unix socket path must fit in ~100 bytes.
        control_dir = Path(tempfile.mkdtemp(prefix="ucm-"))
        config = tmp_path / "user_ssh_config"
        config.write_text(
            "Host *\n"
            "    ControlMaster auto\n"
            f"    ControlPath {control_dir}/%C\n"
            "    ControlPersist 60\n"
        )
        local = free_port()
        _Session(mocker, "sleep 2", extra_ssh_opts=("-F", str(config)))
        results: dict = {}
        probe = threading.Thread(target=_fetch_through, args=(local, results))
        probe.start()
        _connect_with_forward(sshd_env, local, http_service)
        probe.join()
        try:
            assert results.get("body") == "remo-forward-ok\n"
            assert _wait_closed(local), f"127.0.0.1:{local} still served after the session ended"
            assert list(control_dir.iterdir()) == [], "the session became a shared master"
        finally:
            for socket_path in control_dir.iterdir():
                REAL_RUN(
                    ["ssh", "-F", str(config), "-o", f"ControlPath={socket_path}", "-O", "exit", "x"],
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
            shutil.rmtree(control_dir, ignore_errors=True)

    def test_forward_survives_clear_all_forwardings_in_ssh_config(
        self, sshd_env, http_service, mocker, tmp_path
    ):
        """FR-003: a user ssh_config `ClearAllForwardings yes` must not drop
        the requested forward. Regression: ssh discarded every -L and ran the
        session, rc 0, with no tunnel."""
        config = tmp_path / "user_ssh_config"
        config.write_text("Host *\n    ClearAllForwardings yes\n")
        local = free_port()
        session = _Session(mocker, "sleep 2", extra_ssh_opts=("-F", str(config)))
        results: dict = {}
        probe = threading.Thread(target=_fetch_through, args=(local, results))
        probe.start()
        _connect_with_forward(sshd_env, local, http_service)
        probe.join()
        assert session.returncode == 0, session.stderr
        assert results.get("body") == "remo-forward-ok\n"

    def test_occupied_port_is_refused_before_connecting(self, sshd_env, mocker):
        import socket

        session = _Session(mocker, "true")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen(1)
            local = busy.getsockname()[1]
            with pytest.raises(PreconditionError, match="already in use"):
                _connect_with_forward(sshd_env, local, 80)
        assert session.argv is None

    def test_forward_that_cannot_bind_fails_the_connection(
        self, sshd_env, http_service, mocker, tmp_path
    ):
        """FR-003: the port is taken after the pre-check (a race) — ssh must
        exit 255 before the remote command, not run a session with no tunnel."""
        import socket

        mocker.patch("remo_cli.core.ssh.check_local_port")
        marker = tmp_path / "ran"
        session = _Session(mocker, f"touch {marker}")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen(1)
            local = busy.getsockname()[1]
            _connect_with_forward(sshd_env, local, http_service)
        assert session.returncode == 255
        assert not marker.exists(), "the remote command ran without its forward"
