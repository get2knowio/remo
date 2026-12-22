"""The stale-scripts warning: a host's remo scripts older than this CLI.

Upgrading the CLI does not refresh the scripts ``remo local setup`` (or a
provider upgrade) put on a host, so a fix that lives in them never arrives;
remo now says so, once, on stderr, and carries on.
"""

from __future__ import annotations

import json
import subprocess

import pytest
from click.testing import CliRunner

from remo_cli.core import stale_scripts
from remo_cli.core.host_access import get_host_access
from remo_cli.models.capability import RemoteCapability
from remo_cli.models.host import KnownHost
from tests.conftest import seed_registry

BASH = "/opt/homebrew/bin/bash"
LOCAL = KnownHost("local", "local", "localhost", "paul", access_mode="direct")
ADDED = KnownHost("ssh", "box", "box.example", "dev")
CLI = "5.0.0rc9"


@pytest.fixture
def cli_version(mocker):
    return mocker.patch("remo_cli.core.version.get_current_version", return_value=CLI)


@pytest.fixture
def home(tmp_path, monkeypatch, tmp_config_dir):
    monkeypatch.setenv("HOME", str(tmp_path))
    state = tmp_path / ".local" / "state" / "remo"
    state.mkdir(parents=True)
    (state / "local.env").write_text(f"REMO_BASH={BASH}\n")
    (tmp_path / ".local" / "bin").mkdir(parents=True)
    (tmp_path / ".local" / "bin" / "project-menu").write_text("#!/bin/bash\n")
    seed_registry(tmp_config_dir, [LOCAL])
    return tmp_path


def _scripts(home, version: str | None) -> None:
    marker = home / ".remo-version"
    if version is None:
        marker.unlink(missing_ok=True)
    else:
        marker.write_text(version + "\n")


def _caps(version: str, *, host_kind: str | None = "remote", **extra) -> RemoteCapability:
    return RemoteCapability(
        protocol_version=1,
        host_tools_version=version,
        projects_root="/home/dev/projects",
        operations=["capabilities", "ide.open"],
        tmux=True,
        ide=True,
        host_kind=host_kind,
        **extra,
    )


class TestMessage:
    def test_older_local_scripts_name_both_versions_and_remo_local_setup(self):
        message = stale_scripts.stale_scripts_message(LOCAL, "5.0.0rc7", CLI)
        assert message is not None
        assert "'local'" in message
        assert "v5.0.0rc7" in message and "v5.0.0rc9" in message
        assert message.endswith("run: remo local setup")

    def test_an_added_host_names_remo_configure(self):
        message = stale_scripts.stale_scripts_message(ADDED, "4.4.0", CLI)
        assert message is not None
        assert message.endswith("run: remo configure box")

    @pytest.mark.parametrize(
        ("scripts", "cli"),
        [
            ("5.0.0rc7", "5.0.0rc9"),
            ("5.0.0rc9", "5.0.0"),
            ("5.0.0b2", "5.0.0rc1"),
            ("5.0.0a3", "5.0.0b1"),
            ("4.9.9", "5.0.0rc1"),
            ("v5.0.0rc7", "5.0.0rc8"),
            ("5.0.0-rc.7", "5.0.0rc10"),
        ],
    )
    def test_pre_releases_sort_below_their_release(self, scripts, cli):
        assert stale_scripts.stale_scripts_message(LOCAL, scripts, cli) is not None

    @pytest.mark.parametrize(
        ("scripts", "cli"),
        [
            ("5.0.0rc9", "5.0.0rc9"),  # equal
            ("5.0.0", "5.0.0rc9"),  # newer scripts
            ("5.0.0rc10", "5.0.0rc9"),  # newer pre-release (numeric, not lexical)
            (None, CLI),  # no marker
            ("", CLI),
            ("garbage", CLI),  # unparsable
            ("5.0.0rc7", "unknown"),  # CLI version unknown
            ("5.0.0rc7", "5.0.1.dev3+g3f9a27"),  # development CLI
            ("5.0.0.dev2", CLI),  # development scripts
            ("5.0.0rc7\nextra", CLI),  # not one version
        ],
    )
    def test_no_warning(self, scripts, cli):
        assert stale_scripts.stale_scripts_message(LOCAL, scripts, cli) is None


class TestLocalSeam:
    """Every host-side command on this machine goes through LocalAccess."""

    def test_command_prefix_warns_once_on_stderr(self, home, cli_version, capsys):
        _scripts(home, "5.0.0rc7")
        access = get_host_access(LOCAL)
        access.command_prefix(LOCAL, batch=True)
        access.command_prefix(LOCAL, batch=True)
        access.interactive_argv(LOCAL, None, tty=False)
        out, err = capsys.readouterr()
        assert out == ""
        assert err.count("remo scripts on 'local'") == 1
        assert "v5.0.0rc7" in err and "v5.0.0rc9" in err and "remo local setup" in err

    def test_interactive_argv_warns_too(self, home, cli_version, capsys):
        _scripts(home, "5.0.0rc7")
        get_host_access(LOCAL).interactive_argv(LOCAL, "true", tty=False)
        assert "remo local setup" in capsys.readouterr().err

    @pytest.mark.parametrize("version", ["5.0.0rc9", "5.0.0", None, "not-a-version"])
    def test_current_newer_or_unknown_scripts_say_nothing(self, home, cli_version, capsys, version):
        _scripts(home, version)
        get_host_access(LOCAL).command_prefix(LOCAL, batch=True)
        assert capsys.readouterr() == ("", "")

    def test_an_unreadable_marker_says_nothing(self, home, cli_version, capsys):
        (home / ".remo-version").mkdir()
        get_host_access(LOCAL).command_prefix(LOCAL, batch=True)
        assert capsys.readouterr() == ("", "")

    def test_suppressed_invocation_says_nothing(self, home, cli_version, capsys):
        _scripts(home, "5.0.0rc7")
        stale_scripts.suppress()
        get_host_access(LOCAL).command_prefix(LOCAL, batch=True)
        assert capsys.readouterr() == ("", "")


class TestRemoteHosts:
    """Remote hosts report their version in the capabilities answer the
    command already asks for: no extra round trip."""

    def test_ide_warns_from_capabilities(self, mocker, cli_version, capsys):
        from remo_cli.providers import ide

        mocker.patch.object(ide, "_prefix", return_value=["ssh", "box"])
        caps = mocker.patch.object(ide, "get_capabilities", return_value=_caps("5.0.0rc7"))
        assert ide.ide_unavailable_reason(ADDED) is None
        assert ide.ide_unavailable_reason(ADDED) is None
        assert caps.call_count == 2  # nothing extra per call
        err = capsys.readouterr().err
        assert err.count("remo scripts on 'box'") == 1
        assert "v5.0.0rc7" in err and "v5.0.0rc9" in err
        assert "run: remo configure box" in err

    def test_a_locally_managed_remote_host_names_local_setup_there(
        self, mocker, cli_version, capsys
    ):
        from remo_cli.providers import ide

        mocker.patch.object(ide, "_prefix", return_value=["ssh", "box"])
        mocker.patch.object(
            ide, "get_capabilities", return_value=_caps("5.0.0rc7", host_kind="local")
        )
        ide.ide_unavailable_reason(ADDED)
        assert "remo local setup (run it on that machine)" in capsys.readouterr().err

    def test_current_remote_scripts_say_nothing(self, mocker, cli_version, capsys):
        from remo_cli.providers import ide

        mocker.patch.object(ide, "_prefix", return_value=["ssh", "box"])
        mocker.patch.object(ide, "get_capabilities", return_value=_caps(CLI))
        ide.ide_unavailable_reason(ADDED)
        assert capsys.readouterr().err == ""

    def test_move_warns_from_capabilities(self, mocker, cli_version, capsys):
        from remo_cli.providers import project_move

        mocker.patch.object(
            project_move,
            "get_capabilities",
            return_value=_caps("5.0.0rc7"),
        )
        host = project_move._Host(ADDED, lambda h: ["ssh", h.name])
        host.require(("ide.open",), "move projects")
        err = capsys.readouterr().err
        assert "remo scripts on 'box'" in err and "remo configure box" in err


class TestCommands:
    def _fake_run(self, backups_payload):
        def run(argv, **kwargs):
            words = " ".join(argv)
            if "capabilities" in words:
                body = {
                    "protocol_version": 1,
                    "host_tools_version": "5.0.0rc7",
                    "projects_root": "/p",
                    "operations": ["capabilities", "backups.list", "backups.delete"],
                    "tmux": True,
                }
            else:
                body = backups_payload
            return subprocess.CompletedProcess(argv, 0, json.dumps(body).encode(), b"")

        return run

    def test_json_command_keeps_stdout_and_warns_once(self, home, cli_version, mocker):
        from remo_cli.cli.main import cli

        _scripts(home, "5.0.0rc7")
        mocker.patch(
            "remo_cli.core.remo_host_client.subprocess.run",
            side_effect=self._fake_run({"protocol_version": 1, "backups": []}),
        )
        result = CliRunner().invoke(cli, ["projects", "backups", "list", "local", "--json"])
        assert result.exit_code == 0, result.output
        document = json.loads(result.stdout)
        assert document["backups"] == []
        assert "remo scripts" not in result.stdout
        assert result.stderr.count("remo scripts on 'local'") == 1
        assert "remo local setup" in result.stderr

    def test_shell_compares_versions_itself(self, home, cli_version, mocker):
        """`remo shell` already offers the upgrade (or was told not to check):
        the shared warning does not repeat it."""
        import termios

        from remo_cli.cli.shell import shell

        _scripts(home, "5.0.0rc7")
        mocker.patch("remo_cli.core.ssh.termios.tcgetattr", side_effect=termios.error)
        mocker.patch("remo_cli.core.ssh.reset_terminal")
        mocker.patch("remo_cli.core.ssh.sys")
        mocker.patch("remo_cli.core.ssh.shutil.which", return_value=None)
        mocker.patch(
            "remo_cli.core.ssh.subprocess.run", return_value=mocker.MagicMock(returncode=0)
        )
        result = CliRunner().invoke(shell, ["local", "--no-update-check"])
        assert result.exit_code == 0, result.output
        assert "remo scripts" not in result.stderr

    def test_doctor_reports_it_as_a_check_instead(self, mocker):
        from remo_cli.cli import doctor

        seen = []
        mocker.patch.object(
            stale_scripts, "suppress", side_effect=lambda: seen.append("suppressed")
        )
        mocker.patch(
            "remo_cli.core.diagnostics.run_workstation_checks",
            side_effect=RuntimeError("stop"),
        )
        CliRunner().invoke(doctor.doctor, [])
        assert seen == ["suppressed"]
