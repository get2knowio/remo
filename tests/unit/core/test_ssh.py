"""Unit tests for remo.core.ssh module."""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock

import pytest

from remo_cli.models.host import KnownHost

#: The SSM-routed sample provider these tests use (tests/ssm_provider.py; AWS is a
#: plugin since #258).
pytestmark = pytest.mark.usefixtures("ssm_provider")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def hetzner_host():
    """A basic Hetzner host (no SSM, no instance_id)."""
    return KnownHost(
        type="hetzner",
        name="webserver",
        host="5.6.7.8",
        user="remo",
    )


@pytest.fixture
def ssm_host():
    """An AWS host using SSM access mode."""
    return KnownHost(
        type="cloudvm",
        name="devbox",
        host="3.14.15.92",
        user="remo",
        instance_id="i-0abc123def",
        access_mode="ssm",
        region="us-west-2",
    )


@pytest.fixture
def _suppress_tz(monkeypatch):
    """Remove TZ env var and mock detect_timezone to return '' so
    build_ssh_opts does not append SendEnv=TZ to every call."""
    monkeypatch.delenv("TZ", raising=False)
    monkeypatch.setattr("remo_cli.core.ssh.detect_timezone", lambda: "")


# ---------------------------------------------------------------------------
# build_ssh_opts
# ---------------------------------------------------------------------------


class TestBuildSshOpts:
    """Tests for build_ssh_opts()."""

    @pytest.mark.usefixtures("_suppress_tz")
    def test_hetzner_basic(self, hetzner_host, mocker):
        """A plain Hetzner host returns user@host with no ProxyCommand."""
        from remo_cli.core.ssh import build_ssh_opts

        opts, target = build_ssh_opts(hetzner_host)

        assert target == "remo@5.6.7.8"
        # No ProxyCommand option should be present
        combined = " ".join(opts)
        assert "ProxyCommand" not in combined

    @pytest.mark.usefixtures("_suppress_tz")
    def test_ssm_host_has_proxy_command(self, ssm_host, mocker):
        """An SSM host returns user@instance_id and contains aws ssm ProxyCommand."""
        from remo_cli.core.ssh import build_ssh_opts

        opts, target = build_ssh_opts(ssm_host)

        assert target == "remo@i-0abc123def"
        combined = " ".join(opts)
        assert "ProxyCommand=" in combined
        assert "aws ssm start-session" in combined
        assert "--region us-west-2" in combined
        assert "StrictHostKeyChecking=no" in combined
        assert "UserKnownHostsFile=/dev/null" in combined

    @pytest.mark.usefixtures("_suppress_tz")
    def test_multiplex_adds_control_opts(self, hetzner_host, mocker):
        """When multiplex=True, ControlMaster/ControlPath/ControlPersist are included."""
        from remo_cli.core.ssh import build_ssh_opts

        opts, _target = build_ssh_opts(hetzner_host, multiplex=True)

        combined = " ".join(opts)
        assert "ControlMaster=auto" in combined
        assert "ControlPath=~/.ssh/remo-%r@%h-%p" in combined
        assert "ControlPersist=60s" in combined

    @pytest.mark.usefixtures("_suppress_tz")
    def test_multiplex_false_no_control_opts(self, hetzner_host, mocker):
        """Without multiplex, no ControlMaster options appear."""
        from remo_cli.core.ssh import build_ssh_opts

        opts, _target = build_ssh_opts(hetzner_host, multiplex=False)

        combined = " ".join(opts)
        assert "ControlMaster" not in combined

    # AWS_PROFILE wrapping is the ec2 plugin's proxy hook's behavior, not
    # core's: plugins/ec2/tests/unit/test_core_ssh.py (#258).

    def test_timezone_forwarded_when_detected(self, hetzner_host, monkeypatch, mocker):
        """When detect_timezone returns a value, SendEnv=TZ is added."""
        monkeypatch.delenv("TZ", raising=False)
        mocker.patch("remo_cli.core.ssh.detect_timezone", return_value="America/New_York")
        from remo_cli.core.ssh import build_ssh_opts

        opts, _target = build_ssh_opts(hetzner_host)

        combined = " ".join(opts)
        assert "SendEnv=TZ" in combined


# ---------------------------------------------------------------------------
# detect_timezone
# ---------------------------------------------------------------------------


class TestDetectTimezone:
    """Tests for detect_timezone()."""

    def test_tz_env_valid_iana(self, monkeypatch, mocker):
        """TZ env var with a slash is accepted."""
        monkeypatch.setenv("TZ", "America/Chicago")
        # Avoid side effects from subprocess calls
        mocker.patch("subprocess.run", side_effect=FileNotFoundError)

        from remo_cli.core.ssh import detect_timezone

        assert detect_timezone() == "America/Chicago"

    def test_tz_env_utc_is_rejected(self, monkeypatch, mocker):
        """TZ=UTC is skipped because it doesn't contain a slash."""
        monkeypatch.setenv("TZ", "UTC")
        # timedatectl not found, /etc/timezone does not exist, etc.
        mocker.patch("subprocess.run", side_effect=FileNotFoundError)
        mocker.patch("remo_cli.core.ssh.Path")
        mock_path_cls = mocker.patch("remo_cli.core.ssh.Path")
        mock_etc_tz = MagicMock()
        mock_etc_tz.is_file.return_value = False
        mock_etc_lt = MagicMock()
        mock_etc_lt.is_symlink.return_value = False

        def path_side_effect(arg):
            if arg == "/etc/timezone":
                return mock_etc_tz
            if arg == "/etc/localtime":
                return mock_etc_lt
            return MagicMock()

        mock_path_cls.side_effect = path_side_effect

        from remo_cli.core.ssh import detect_timezone

        result = detect_timezone()
        # Should not return "UTC", should be empty string
        assert result != "UTC"

    def test_falls_back_to_timedatectl(self, monkeypatch, mocker):
        """When TZ is not set, timedatectl is tried."""
        monkeypatch.delenv("TZ", raising=False)

        mock_run = mocker.patch("subprocess.run")
        timedatectl_result = MagicMock()
        timedatectl_result.stdout = "Europe/Berlin\n"
        mock_run.return_value = timedatectl_result

        from remo_cli.core.ssh import detect_timezone

        assert detect_timezone() == "Europe/Berlin"

    def test_falls_back_to_etc_timezone(self, monkeypatch, mocker):
        """When timedatectl fails, /etc/timezone is read."""
        monkeypatch.delenv("TZ", raising=False)

        # timedatectl not found
        mocker.patch("subprocess.run", side_effect=FileNotFoundError)

        mock_path_cls = mocker.patch("remo_cli.core.ssh.Path")
        mock_etc_tz = MagicMock()
        mock_etc_tz.is_file.return_value = True
        mock_etc_tz.read_text.return_value = "Asia/Tokyo\n"

        mock_etc_lt = MagicMock()
        mock_etc_lt.is_symlink.return_value = False

        def path_side_effect(arg):
            if arg == "/etc/timezone":
                return mock_etc_tz
            if arg == "/etc/localtime":
                return mock_etc_lt
            return MagicMock()

        mock_path_cls.side_effect = path_side_effect

        from remo_cli.core.ssh import detect_timezone

        assert detect_timezone() == "Asia/Tokyo"

    def test_falls_back_to_etc_localtime_symlink(self, monkeypatch, mocker):
        """When /etc/timezone is absent, /etc/localtime symlink is checked."""
        monkeypatch.delenv("TZ", raising=False)

        # timedatectl not found
        mocker.patch("subprocess.run", side_effect=FileNotFoundError)

        mock_path_cls = mocker.patch("remo_cli.core.ssh.Path")

        mock_etc_tz = MagicMock()
        mock_etc_tz.is_file.return_value = False

        mock_etc_lt = MagicMock()
        mock_etc_lt.is_symlink.return_value = True
        resolved_path = MagicMock()
        resolved_path.parts = ("/", "usr", "share", "zoneinfo", "US", "Eastern")
        mock_etc_lt.resolve.return_value = resolved_path

        def path_side_effect(arg):
            if arg == "/etc/timezone":
                return mock_etc_tz
            if arg == "/etc/localtime":
                return mock_etc_lt
            return MagicMock()

        mock_path_cls.side_effect = path_side_effect

        from remo_cli.core.ssh import detect_timezone

        assert detect_timezone() == "US/Eastern"

    def test_returns_empty_when_nothing_works(self, monkeypatch, mocker):
        """When all detection methods fail, returns empty string."""
        monkeypatch.delenv("TZ", raising=False)

        # All subprocess calls fail
        mocker.patch("subprocess.run", side_effect=FileNotFoundError)

        mock_path_cls = mocker.patch("remo_cli.core.ssh.Path")
        mock_etc_tz = MagicMock()
        mock_etc_tz.is_file.return_value = False
        mock_etc_lt = MagicMock()
        mock_etc_lt.is_symlink.return_value = False

        def path_side_effect(arg):
            if arg == "/etc/timezone":
                return mock_etc_tz
            if arg == "/etc/localtime":
                return mock_etc_lt
            return MagicMock()

        mock_path_cls.side_effect = path_side_effect

        from remo_cli.core.ssh import detect_timezone

        assert detect_timezone() == ""


# ---------------------------------------------------------------------------
# resolve_remo_host
# ---------------------------------------------------------------------------


class TestResolveRemoHost:
    """Tests for resolve_remo_host()."""

    def test_with_name_delegates_to_resolve_by_name(self, mocker):
        """When name is provided, resolve_remo_host_by_name is called."""
        host = KnownHost(type="hetzner", name="myhost", host="1.2.3.4", user="remo")
        mock_resolve = mocker.patch(
            "remo_cli.core.ssh.resolve_remo_host_by_name", return_value=host
        )

        from remo_cli.core.ssh import resolve_remo_host

        result = resolve_remo_host(name="myhost")

        mock_resolve.assert_called_once_with("myhost")
        assert result is host

    def test_without_name_single_host_returns_it(self, mocker):
        """With no name and exactly one registered host, returns that host."""
        host = KnownHost(type="cloudvm", name="devbox", host="3.3.3.3", user="remo")
        mocker.patch("remo_cli.core.ssh.get_known_hosts", return_value=[host])

        from remo_cli.core.ssh import resolve_remo_host

        result = resolve_remo_host()

        assert result is host

    def test_without_name_no_hosts_raises_a_typed_error(self, mocker):
        """With no name and no registered hosts: UnknownHostError, not SystemExit,
        so a --json command keeps its error document."""
        mocker.patch("remo_cli.core.ssh.get_known_hosts", return_value=[])

        from remo_cli.core.errors import UnknownHostError
        from remo_cli.core.ssh import resolve_remo_host

        with pytest.raises(UnknownHostError, match="No remo environments registered"):
            resolve_remo_host()

    def test_without_name_multiple_hosts_invokes_picker(self, mocker):
        """With no name and multiple hosts, calls pick_environment."""
        host_a = KnownHost(type="hetzner", name="a", host="1.1.1.1", user="remo")
        host_b = KnownHost(type="cloudvm", name="b", host="2.2.2.2", user="remo")
        hosts = [host_a, host_b]
        mocker.patch("remo_cli.core.ssh.get_known_hosts", return_value=hosts)
        mock_pick = mocker.patch("remo_cli.core.ssh.pick_environment", return_value=host_b)

        from remo_cli.core.ssh import resolve_remo_host

        result = resolve_remo_host()

        mock_pick.assert_called_once_with(hosts)
        assert result is host_b


# ---------------------------------------------------------------------------
# run_pre_connect_hook (ConnectionSpec.pre_connect_hook, #258)
# ---------------------------------------------------------------------------


def _hook_descriptor(type_name: str, hook: str | None):
    from remo_cli.core.provider_registry import ConnectionSpec, NameFormat, ProviderDescriptor

    return ProviderDescriptor(
        type_name=type_name,
        display_name=type_name,
        default_instance_name="",
        name_format=NameFormat.FLAT,
        registry_fields=(),
        connection=ConnectionSpec(pre_connect_hook=hook),
        implementation="remo_cli.providers._nonexistent_hook_module",
    )


#: Started instance the test hook below hands back.
STARTED = KnownHost(type="hooked", name="box", host="9.9.9.9", user="remo")


def started_hook(host: KnownHost) -> KnownHost:
    return STARTED


class TestRunPreConnectHook:
    def test_declared_hook_runs_and_its_host_is_returned(self):
        from remo_cli.core.provider_registry import temporary_registration
        from remo_cli.core.ssh import run_pre_connect_hook

        hook = f"{__name__}.started_hook"
        with temporary_registration(_hook_descriptor("hooked", hook)):
            host = KnownHost(type="hooked", name="box", host="", user="remo")
            assert run_pre_connect_hook(host) is STARTED

    def test_provider_without_hook_returns_host_unchanged(self):
        from remo_cli.core.provider_registry import temporary_registration
        from remo_cli.core.ssh import run_pre_connect_hook

        with temporary_registration(_hook_descriptor("unhooked", None)):
            host = KnownHost(type="unhooked", name="box", host="1.1.1.1", user="remo")
            assert run_pre_connect_hook(host) is host

    @pytest.mark.parametrize("type_", ["ssh", "not-installed"])
    def test_added_and_unknown_types_never_resolve_a_hook(self, type_):
        from remo_cli.core.ssh import run_pre_connect_hook

        host = KnownHost(type=type_, name="box", host="1.1.1.1", user="remo")
        assert run_pre_connect_hook(host) is host

    def test_hook_errors_propagate(self, mocker):
        from remo_cli.core.errors import PreconditionError
        from remo_cli.core.provider_registry import temporary_registration
        from remo_cli.core.ssh import run_pre_connect_hook

        mocker.patch(f"{__name__}.started_hook", side_effect=PreconditionError("stopping"))
        with temporary_registration(_hook_descriptor("hooked", f"{__name__}.started_hook")):
            with pytest.raises(PreconditionError, match="stopping"):
                run_pre_connect_hook(KnownHost(type="hooked", name="b", host="", user="r"))


# ---------------------------------------------------------------------------
# run_state_hook (ConnectionSpec.state_hook, spec 042)
# ---------------------------------------------------------------------------


def _state_descriptor(type_name: str, hook: str | None):
    from remo_cli.core.provider_registry import ConnectionSpec, NameFormat, ProviderDescriptor

    return ProviderDescriptor(
        type_name=type_name,
        display_name=type_name,
        default_instance_name="",
        name_format=NameFormat.FLAT,
        registry_fields=(),
        connection=ConnectionSpec(state_hook=hook),
        implementation="remo_cli.providers._nonexistent_hook_module",
    )


_STATE_ANSWER: list[object] = ["stopped"]


def state_hook(host: KnownHost) -> object:
    answer = _STATE_ANSWER[0]
    if isinstance(answer, BaseException):
        raise answer
    return answer


class TestRunStateHook:
    @pytest.mark.parametrize("answer", ["running", "stopped", "unknown"])
    def test_declared_values_pass_through(self, answer):
        from remo_cli.core.provider_registry import temporary_registration
        from remo_cli.core.ssh import run_state_hook

        _STATE_ANSWER[0] = answer
        with temporary_registration(_state_descriptor("stated", f"{__name__}.state_hook")):
            assert run_state_hook(KnownHost(type="stated", name="b", host="", user="r")) == answer

    @pytest.mark.parametrize("answer", ["terminated", "", None, 3, ["stopped"]])
    def test_any_other_value_is_unknown(self, answer):
        from remo_cli.core.provider_registry import temporary_registration
        from remo_cli.core.ssh import run_state_hook

        _STATE_ANSWER[0] = answer
        with temporary_registration(_state_descriptor("stated", f"{__name__}.state_hook")):
            assert run_state_hook(KnownHost(type="stated", name="b", host="", user="r")) == "unknown"

    def test_a_raising_hook_is_unknown(self):
        from remo_cli.core.provider_registry import temporary_registration
        from remo_cli.core.ssh import run_state_hook

        _STATE_ANSWER[0] = RuntimeError("no credentials")
        with temporary_registration(_state_descriptor("stated", f"{__name__}.state_hook")):
            assert run_state_hook(KnownHost(type="stated", name="b", host="", user="r")) == "unknown"

    def test_a_missing_hook_is_unknown(self):
        from remo_cli.core.provider_registry import temporary_registration
        from remo_cli.core.ssh import run_state_hook

        with temporary_registration(_state_descriptor("nostate", None)):
            assert run_state_hook(KnownHost(type="nostate", name="b", host="", user="r")) == "unknown"

    def test_an_unimportable_hook_is_unknown(self):
        from remo_cli.core.provider_registry import temporary_registration
        from remo_cli.core.ssh import run_state_hook

        with temporary_registration(_state_descriptor("badstate", "no_such_module_042.hook")):
            assert run_state_hook(KnownHost(type="badstate", name="b", host="", user="r")) == "unknown"

    @pytest.mark.parametrize("type_", ["ssh", "not-installed"])
    def test_added_and_unknown_types_are_unknown(self, type_):
        from remo_cli.core.ssh import run_state_hook

        assert run_state_hook(KnownHost(type=type_, name="b", host="1.1.1.1", user="r")) == "unknown"


# ---------------------------------------------------------------------------
# require_session_manager_plugin
# ---------------------------------------------------------------------------


class TestRequireSessionManagerPlugin:
    """Tests for require_session_manager_plugin()."""

    def test_raises_when_plugin_not_found(self, mocker):
        """When session-manager-plugin is not on PATH, raises SystemExit."""
        mocker.patch("shutil.which", return_value=None)

        from remo_cli.core.ssh import require_session_manager_plugin

        with pytest.raises(SystemExit, match="session-manager-plugin is not installed"):
            require_session_manager_plugin()

    def test_passes_when_plugin_found(self, mocker):
        """When session-manager-plugin is found, no error is raised."""
        mocker.patch("shutil.which", return_value="/usr/local/bin/session-manager-plugin")

        from remo_cli.core.ssh import require_session_manager_plugin

        # Should not raise
        require_session_manager_plugin()


# ---------------------------------------------------------------------------
# check_remote_version
# ---------------------------------------------------------------------------


class TestCheckRemoteVersion:
    """Tests for check_remote_version()."""

    @pytest.mark.usefixtures("_suppress_tz")
    def test_returns_version_on_success(self, hetzner_host, mocker):
        """Returns (version, None) when SSH succeeds and marker is present."""
        mock_run = mocker.patch(
            "subprocess.run",
            return_value=MagicMock(returncode=0, stdout="0.8.0rc1\n", stderr=""),
        )

        from remo_cli.core.ssh import check_remote_version

        assert check_remote_version(hetzner_host) == ("0.8.0rc1", None)

        # Verify SSH command includes cat ~/.remo-version
        call_args = mock_run.call_args[0][0]
        from remo_cli.core.ssh import PROBE_COMMAND

        assert PROBE_COMMAND in call_args
        # And uses BatchMode so it can't hang on host-key/auth prompts
        assert "BatchMode=yes" in call_args

    @pytest.mark.usefixtures("_suppress_tz")
    def test_returns_no_marker_on_missing_file(self, hetzner_host, mocker):
        """Returns (None, None) when the remote command failed (cat → marker missing)."""
        mocker.patch(
            "subprocess.run",
            return_value=MagicMock(returncode=1, stdout="", stderr=""),
        )

        from remo_cli.core.ssh import check_remote_version

        assert check_remote_version(hetzner_host) == (None, None)

    @pytest.mark.usefixtures("_suppress_tz")
    def test_returns_no_marker_on_empty_output(self, hetzner_host, mocker):
        """Returns (None, None) when SSH succeeds but the marker is empty."""
        mocker.patch(
            "subprocess.run",
            return_value=MagicMock(returncode=0, stdout="", stderr=""),
        )

        from remo_cli.core.ssh import check_remote_version

        assert check_remote_version(hetzner_host) == (None, None)

    @pytest.mark.usefixtures("_suppress_tz")
    def test_returns_error_on_ssh_failure(self, hetzner_host, mocker):
        """Returns (None, stderr) when SSH itself fails (rc 255)."""
        mocker.patch(
            "subprocess.run",
            return_value=MagicMock(
                returncode=255,
                stdout="",
                stderr="Host key verification failed.\n",
            ),
        )

        from remo_cli.core.ssh import check_remote_version

        version, err = check_remote_version(hetzner_host)
        assert version is None
        assert err == "Host key verification failed."

    @pytest.mark.usefixtures("_suppress_tz")
    def test_returns_error_on_timeout(self, hetzner_host, mocker):
        """Returns (None, error) when SSH times out."""
        mocker.patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="ssh", timeout=15),
        )

        from remo_cli.core.ssh import check_remote_version

        version, err = check_remote_version(hetzner_host)
        assert version is None
        assert err is not None
        assert "timed out" in err.lower()

    @pytest.mark.usefixtures("_suppress_tz")
    def test_returns_error_on_os_error(self, hetzner_host, mocker):
        """Returns (None, error) when the ssh binary can't be invoked."""
        mocker.patch("subprocess.run", side_effect=OSError("No ssh"))

        from remo_cli.core.ssh import check_remote_version

        version, err = check_remote_version(hetzner_host)
        assert version is None
        assert err is not None
        assert "No ssh" in err


# ---------------------------------------------------------------------------
# shell_connect tab-key forwarding (spec 028, contracts/ssh-env-forwarding.md)
# ---------------------------------------------------------------------------


class TestShellConnectTabKey:
    @pytest.fixture
    def run(self, mocker, _suppress_tz):
        import termios

        mocker.patch("remo_cli.core.ssh.termios.tcgetattr", side_effect=termios.error)
        mocker.patch("remo_cli.core.ssh.sys.stdin", MagicMock(fileno=lambda: 0))
        mocker.patch("remo_cli.core.ssh.reset_terminal")
        mocker.patch("remo_cli.core.ssh.shutil.which", return_value=None)
        return mocker.patch("remo_cli.core.ssh.subprocess.run")

    def test_tab_key_adds_sendenv_and_env(self, run, hetzner_host, monkeypatch):
        from remo_cli.core.ssh import shell_connect

        monkeypatch.delenv("REMO_TAB_KEY", raising=False)
        shell_connect(hetzner_host, [], True, tab_key="0" * 32)

        argv = run.call_args.args[0]
        assert "SendEnv=REMO_TAB_KEY" in argv
        assert argv[argv.index("SendEnv=REMO_TAB_KEY") - 1] == "-o"
        assert run.call_args.kwargs["env"]["REMO_TAB_KEY"] == "0" * 32
        import os

        assert "REMO_TAB_KEY" not in os.environ

    def test_remote_exit_status_is_returned(self, run, hetzner_host):
        """#279: shell_connect reports ssh's exit status for remote hosts too
        (the remote command's status, or 255 for ssh itself); cli/shell.py
        turns it into the exit code only for --exec."""
        from remo_cli.core.ssh import shell_connect

        run.return_value = MagicMock(returncode=3)
        assert shell_connect(hetzner_host, [], True, project="A", exec_cmd="exit 3") == 3

    def test_no_tab_key_is_identical_to_today(self, run, hetzner_host, monkeypatch):
        from remo_cli.core.ssh import shell_connect

        monkeypatch.delenv("REMO_TAB_KEY", raising=False)
        shell_connect(hetzner_host, [], True)

        argv = run.call_args.args[0]
        assert not any("REMO_TAB_KEY" in a for a in argv)
        assert "env" not in run.call_args.kwargs

    def test_works_with_project_and_tunnel(self, run, hetzner_host, mocker):
        from remo_cli.core.ssh import shell_connect

        mocker.patch("remo_cli.core.ssh.check_local_port")
        shell_connect(hetzner_host, ["8080:80"], True, project="A", tab_key="f" * 32)

        argv = run.call_args.args[0]
        assert "SendEnv=REMO_TAB_KEY" in argv
        assert "-L" in argv and "127.0.0.1:8080:localhost:80" in argv
        assert "-tt" in argv
        assert any("project-launch" in a and "A" in a for a in argv)
        assert run.call_args.kwargs["env"]["REMO_TAB_KEY"] == "f" * 32

    @pytest.mark.parametrize(
        ("status", "receipt_status", "recorded"), [(255, 0, True), (255, 1, False), (4, 0, False)]
    )
    def test_terminal_selection_records_only_confirmed_receipt(
        self, run, hetzner_host, status, receipt_status, recorded, monkeypatch, tmp_path
    ):
        from remo_cli.core.ssh import shell_connect

        monkeypatch.setenv("REMO_HOME", str(tmp_path))
        callback = MagicMock()
        run.side_effect = [MagicMock(returncode=status), MagicMock(returncode=receipt_status)]
        assert shell_connect(
            hetzner_host, [], True, project="A", terminal="main",
            tab_key="f" * 32, on_connect=callback,
        ) == status
        assert callback.called is recorded
        interactive = run.call_args_list[0].args[0][-1]
        token = interactive.rsplit("--receipt ", 1)[1]
        if status == 4:
            assert run.call_count == 1
        else:
            control = run.call_args_list[1]
            assert "--check-receipt " + token in control.args[0][-1]
            assert "-tt" not in control.args[0]
            assert control.kwargs["timeout"] == 5

    def test_tab_attachment_lock_remains_held_during_receipt(
        self, run, hetzner_host, monkeypatch, tmp_path
    ):
        from remo_cli.core.ssh import shell_connect
        from remo_cli.core.tab_records import TabRecordError, attachment_lock

        monkeypatch.setenv("REMO_HOME", str(tmp_path))
        key = "a" * 32

        def probe(*args, **kwargs):
            # A separate file descriptor in the same process, just as an
            # overlapping CLI process, cannot acquire this tab during proof.
            with pytest.raises(TabRecordError, match="already has"):
                with attachment_lock(key):
                    pytest.fail("overlapping attach acquired the same tab")
            with attachment_lock("b" * 32):
                pass  # A distinct tab is independent.
            return MagicMock(returncode=0 if kwargs.get("timeout") else 255)

        run.side_effect = probe
        callback = MagicMock()
        assert shell_connect(
            hetzner_host, [], True, project="A", terminal="main",
            tab_key=key, on_connect=callback,
        ) == 255
        callback.assert_called_once()
        with attachment_lock(key):
            pass

    @pytest.mark.parametrize("terminal", [None, "main"])
    def test_attachment_lock_io_failure_connects_without_resume(
        self, run, hetzner_host, mocker, monkeypatch, tmp_path, terminal
    ):
        from remo_cli.core.ssh import shell_connect

        monkeypatch.setenv("REMO_HOME", str(tmp_path))
        monkeypatch.setenv("REMO_TAB_KEY", "b" * 32)
        (tmp_path / "tab-attachments").write_text("not a directory")
        warning = mocker.patch("remo_cli.core.ssh.print_warning")
        callback = MagicMock()
        run.return_value = MagicMock(returncode=0)
        assert shell_connect(
            hetzner_host, [], True, project="A", terminal=terminal,
            tab_key="a" * 32, on_connect=callback,
        ) == 0
        callback.assert_not_called()
        warning.assert_called_once()
        run.assert_called_once()
        argv = run.call_args.args[0]
        assert "SendEnv=REMO_TAB_KEY" not in argv
        assert "REMO_TAB_KEY" not in run.call_args.kwargs["env"]
        assert "--receipt" not in argv[-1]

    def test_busy_tab_does_not_launch_second_connection(
        self, run, hetzner_host, monkeypatch, tmp_path
    ):
        from remo_cli.core.errors import PreconditionError
        from remo_cli.core.ssh import shell_connect
        from remo_cli.core.tab_records import attachment_lock

        monkeypatch.setenv("REMO_HOME", str(tmp_path))
        callback = MagicMock()
        key = "a" * 32
        with attachment_lock(key), pytest.raises(PreconditionError, match="already has"):
            shell_connect(
                hetzner_host, [], True, project="A", terminal="main", tab_key=key, on_connect=callback
            )
        run.assert_not_called()
        callback.assert_not_called()
