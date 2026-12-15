"""`remo shell -L` / `remo resume -L` forwarding rules (spec 037 US1).

Parsing and the local-port pre-check are typed refusals raised before any
output or connection (FR-004..FR-006); a session that forwards ports owns
its own, non-multiplexed connection, fails on a forward that cannot bind and
binds the local end to loopback explicitly (FR-001..FR-003).
"""

from __future__ import annotations

import errno
import socket
import termios
from unittest.mock import MagicMock

import pytest

from remo_cli.core.errors import PreconditionError
from remo_cli.core.ssh import TunnelSpec, check_local_port, parse_tunnels
from remo_cli.models.host import KnownHost

MUX_OPTIONS = ("ControlMaster=auto", "ControlPersist=60s")


# ---------------------------------------------------------------------------
# parse_tunnels
# ---------------------------------------------------------------------------


class TestParseTunnels:
    def test_single_port_forwards_the_same_port(self):
        assert parse_tunnels(["8080"]) == [TunnelSpec(8080, 8080)]

    def test_local_and_remote(self):
        assert parse_tunnels(["8080:3000"]) == [TunnelSpec(8080, 3000)]

    def test_several_in_order(self):
        assert parse_tunnels(["8080:80", "3000"]) == [TunnelSpec(8080, 80), TunnelSpec(3000, 3000)]

    def test_empty_is_empty(self):
        assert parse_tunnels([]) == []

    @pytest.mark.parametrize("spec", ["abc", "1:2:3", "", "8080:", ":80", "-1", "80 ", "8o80", "\uff18\uff10"])
    def test_malformed_spec_is_refused(self, spec):
        with pytest.raises(PreconditionError) as exc:
            parse_tunnels([spec])
        message = str(exc.value)
        assert "Invalid tunnel specification" in message
        assert "PORT or LOCAL:REMOTE" in message

    @pytest.mark.parametrize("spec", ["0", "70000", "8080:0", "65536:80"])
    def test_out_of_range_port_is_refused(self, spec):
        with pytest.raises(PreconditionError, match="outside 1-65535"):
            parse_tunnels([spec])

    def test_repeated_local_port_is_refused(self):
        with pytest.raises(PreconditionError) as exc:
            parse_tunnels(["8080", "8080:9090"])
        assert "Local port 8080 is named more than once" in str(exc.value)

    def test_same_remote_port_twice_is_allowed(self):
        assert parse_tunnels(["8080:80", "8081:80"]) == [TunnelSpec(8080, 80), TunnelSpec(8081, 80)]

    def test_is_not_a_system_exit(self):
        """FR-006: never SystemExit out of core."""
        with pytest.raises(PreconditionError):
            parse_tunnels(["nope"])
        assert issubclass(PreconditionError, Exception)
        assert not issubclass(PreconditionError, SystemExit)

    def test_ssh_args_bind_loopback_explicitly(self):
        assert TunnelSpec(8080, 3000).ssh_args() == ["-L", "127.0.0.1:8080:localhost:3000"]


# ---------------------------------------------------------------------------
# check_local_port
# ---------------------------------------------------------------------------


class TestCheckLocalPort:
    def test_free_port_passes(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        check_local_port(port)

    def test_port_in_use_is_refused(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen(1)
            port = busy.getsockname()[1]
            with pytest.raises(PreconditionError) as exc:
                check_local_port(port)
        assert f"Local port {port} is already in use" in str(exc.value)
        assert "-L LOCAL:REMOTE" in str(exc.value)

    def test_port_held_only_by_time_wait_passes(self):
        """A forward that served a connection leaves it in TIME_WAIT on the
        forward's port when ssh closes first; the port is still free for the
        next `-L PORT` (ssh binds with SO_REUSEADDR). Regression: the strict
        bind alone refused it as "already in use" right after a session."""
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        client = socket.create_connection(("127.0.0.1", port))
        served, _ = listener.accept()
        listener.close()
        served.close()  # the forward's side closes first -> TIME_WAIT on `port`
        client.recv(1)
        client.close()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as strict:
            with pytest.raises(OSError) as held:
                strict.bind(("127.0.0.1", port))
        assert held.value.errno == errno.EADDRINUSE, "precondition: TIME_WAIT holds the port"
        check_local_port(port)

    def test_wildcard_listener_is_refused(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
            busy.bind(("0.0.0.0", 0))
            busy.listen(1)
            port = busy.getsockname()[1]
            with pytest.raises(PreconditionError, match="already in use"):
                check_local_port(port)

    def test_privileged_port_names_administrator_rights(self, monkeypatch):
        def _deny(self, address):
            raise PermissionError(errno.EACCES, "Permission denied")

        monkeypatch.setattr(socket.socket, "bind", _deny)
        with pytest.raises(PreconditionError) as exc:
            check_local_port(80)
        assert "needs administrator rights" in str(exc.value)
        assert "-L 8080:80" in str(exc.value)

    def test_permission_denied_on_high_port(self, monkeypatch):
        def _deny(self, address):
            raise PermissionError(errno.EPERM, "Operation not permitted")

        monkeypatch.setattr(socket.socket, "bind", _deny)
        with pytest.raises(PreconditionError, match="permission denied"):
            check_local_port(8080)

    def test_other_bind_error_is_named(self, monkeypatch):
        def _fail(self, address):
            raise OSError(errno.EADDRNOTAVAIL, "Cannot assign requested address")

        monkeypatch.setattr(socket.socket, "bind", _fail)
        with pytest.raises(PreconditionError) as exc:
            check_local_port(8080)
        assert "cannot be bound" in str(exc.value)
        assert "Cannot assign requested address" in str(exc.value)

    def test_never_spawns_a_process(self, mocker):
        """The old check shelled out to `ss`, absent on macOS / minimal Linux."""
        run = mocker.patch("remo_cli.core.ssh.subprocess.run")
        popen = mocker.patch("remo_cli.core.ssh.subprocess.Popen")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        check_local_port(port)
        run.assert_not_called()
        popen.assert_not_called()

    def test_probe_socket_is_closed(self):
        """Checking a port must not keep it: a second check passes."""
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        check_local_port(port)
        check_local_port(port)


# ---------------------------------------------------------------------------
# shell_connect argv with tunnels
# ---------------------------------------------------------------------------


@pytest.fixture
def run(mocker, monkeypatch):
    monkeypatch.delenv("TZ", raising=False)
    mocker.patch("remo_cli.core.ssh.detect_timezone", return_value="")
    mocker.patch("remo_cli.core.ssh.termios.tcgetattr", side_effect=termios.error)
    mocker.patch("remo_cli.core.ssh.sys.stdin", MagicMock(fileno=lambda: 0))
    mocker.patch("remo_cli.core.ssh.reset_terminal")
    mocker.patch("remo_cli.core.ssh.check_local_port")
    return mocker.patch("remo_cli.core.ssh.subprocess.run")


@pytest.fixture
def direct_host():
    return KnownHost("incus", "box/dc", "10.0.0.5", "remo")


def _connect(host, tunnels, **kw):
    from remo_cli.core.ssh import shell_connect

    return shell_connect(host, tunnels, True, **kw)


class TestTunnelArgv:
    def test_tunnel_session_is_not_multiplexed(self, run, direct_host):
        _connect(direct_host, ["8080:80"])
        argv = run.call_args.args[0]
        assert not any(o in argv for o in MUX_OPTIONS)
        # The only ControlPath is "none": sharing that the user's own
        # ssh_config enables is turned off too (a command-line value wins).
        assert [a for a in argv if a.startswith("ControlPath=")] == ["ControlPath=none"]
        assert argv[argv.index("ControlPath=none") - 1] == "-o"

    def test_exit_on_forward_failure_and_loopback_bind(self, run, direct_host):
        _connect(direct_host, ["8080:80", "3000"])
        argv = run.call_args.args[0]
        i = argv.index("ExitOnForwardFailure=yes")
        assert argv[i - 1] == "-o"
        # A user `ClearAllForwardings yes` must not drop the forwards.
        assert argv[argv.index("ClearAllForwardings=no") - 1] == "-o"
        assert argv[argv.index("127.0.0.1:8080:localhost:80") - 1] == "-L"
        assert argv[argv.index("127.0.0.1:3000:localhost:3000") - 1] == "-L"
        # Forwards precede the target.
        assert argv.index("127.0.0.1:3000:localhost:3000") < argv.index("remo@10.0.0.5")

    def test_without_tunnels_the_session_stays_multiplexed(self, run, direct_host):
        _connect(direct_host, [])
        argv = run.call_args.args[0]
        assert "ControlMaster=auto" in argv
        assert "ExitOnForwardFailure=yes" not in argv
        assert "ClearAllForwardings=no" not in argv
        assert "ControlPath=none" not in argv
        assert "-L" not in argv

    def test_proxied_host_gets_the_same_forward_options(self, run, ssm_provider):
        host = KnownHost(
            "cloudvm", "devbox", "3.14.15.92", "remo",
            instance_id="i-0abc", access_mode="ssm", region="us-west-2",
        )
        _connect(host, ["8080:80"])
        argv = run.call_args.args[0]
        assert any(a.startswith("ProxyCommand=") for a in argv)
        assert "ExitOnForwardFailure=yes" in argv
        assert "ControlPath=none" in argv
        assert "127.0.0.1:8080:localhost:80" in argv
        assert "ControlMaster=auto" not in argv

    def test_browser_opens_the_address_the_forward_binds(self, run, direct_host, mocker):
        """The forward listens on 127.0.0.1 only; "localhost" can resolve to
        ::1 first, where a different local program may be listening."""
        from remo_cli.core.ssh import shell_connect

        mocker.patch("remo_cli.core.ssh.shutil.which", return_value="/usr/bin/xdg-open")
        popen = mocker.patch("remo_cli.core.ssh.subprocess.Popen")
        shell_connect(direct_host, ["8080:80", "3000"], False)
        assert popen.call_args.args[0] == ["/usr/bin/xdg-open", "http://127.0.0.1:8080"]

    @pytest.mark.parametrize("tunnels", [["nope"], ["8080", "8080"], ["0"]])
    def test_bad_spec_refused_before_any_output_or_ssh(self, run, direct_host, mocker, tunnels):
        info = mocker.patch("remo_cli.core.ssh.print_info")
        with pytest.raises(PreconditionError):
            _connect(direct_host, tunnels)
        info.assert_not_called()
        run.assert_not_called()

    def test_busy_port_refused_before_any_output_or_ssh(self, run, direct_host, mocker):
        mocker.patch(
            "remo_cli.core.ssh.check_local_port",
            side_effect=PreconditionError("Local port 8080 is already in use"),
        )
        info = mocker.patch("remo_cli.core.ssh.print_info")
        with pytest.raises(PreconditionError, match="already in use"):
            _connect(direct_host, ["8080"])
        info.assert_not_called()
        run.assert_not_called()

    def test_every_local_port_is_checked(self, run, direct_host, mocker):
        check = mocker.patch("remo_cli.core.ssh.check_local_port")
        _connect(direct_host, ["8080:80", "3000"])
        assert [c.args[0] for c in check.call_args_list] == [8080, 3000]

    def test_local_host_still_refuses_tunnels(self, run, mocker):
        from remo_cli.core.config import LOCAL_HOST_TYPE
        from remo_cli.core.host_access import TUNNEL_REFUSAL

        local = KnownHost(LOCAL_HOST_TYPE, "local", "localhost", "me")
        with pytest.raises(PreconditionError) as exc:
            _connect(local, ["8080"])
        assert str(exc.value) == TUNNEL_REFUSAL
        run.assert_not_called()
