"""The pre-connect steps `remo shell`, `remo resume` and `remo ide` share (#372)."""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from remo_cli.cli import preconnect
from remo_cli.core.errors import OperationFailedError, PreconditionError
from remo_cli.models.host import KnownHost

HOST = KnownHost("ssh", "box", "box.example", "dev", instance_id="1", access_mode="direct")
STARTED = KnownHost("ssh", "box", "203.0.113.9", "dev", instance_id="1", access_mode="direct")


# ---- pre_connect -------------------------------------------------------------


def test_a_refused_tunnel_ends_as_one_line_before_anything_starts(mocker) -> None:  # noqa: ANN001
    mocker.patch("remo_cli.core.ssh.preflight_tunnels", side_effect=PreconditionError("bad -L"))
    start = mocker.patch.object(preconnect, "auto_start_host")
    printed = mocker.patch("remo_cli.core.output.print_error")

    with pytest.raises(SystemExit) as raised:
        preconnect.pre_connect(HOST, tunnels=("nope",))

    assert raised.value.code == PreconditionError("x").exit_code
    printed.assert_called_once_with("bad -L")
    start.assert_not_called()


def test_tunnels_are_checked_then_the_instance_is_started(mocker) -> None:  # noqa: ANN001
    calls: list[str] = []
    mocker.patch(
        "remo_cli.core.ssh.preflight_tunnels",
        side_effect=lambda host, tunnels: calls.append(f"preflight {list(tunnels)}"),
    )
    mocker.patch.object(
        preconnect, "auto_start_host", side_effect=lambda host: calls.append("start") or STARTED
    )

    assert preconnect.pre_connect(HOST, tunnels=("8080",)) is STARTED
    assert calls == ["preflight ['8080']", "start"]


def test_no_tunnels_means_no_tunnel_check(mocker) -> None:  # noqa: ANN001
    preflight = mocker.patch("remo_cli.core.ssh.preflight_tunnels")
    mocker.patch.object(preconnect, "auto_start_host", return_value=STARTED)

    assert preconnect.pre_connect(HOST) is STARTED
    preflight.assert_not_called()


def test_an_instance_already_started_is_not_started_again(mocker) -> None:  # noqa: ANN001
    start = mocker.patch.object(preconnect, "auto_start_host")

    assert preconnect.pre_connect(HOST, auto_started=True) is HOST
    start.assert_not_called()


# ---- upgrade_tools_reporting -------------------------------------------------


def test_a_failed_upgrade_prints_the_shared_line_and_propagates(mocker) -> None:  # noqa: ANN001
    mocker.patch.object(preconnect, "run_tools_upgrade", side_effect=OperationFailedError("rc=2"))
    printed = mocker.patch("remo_cli.core.output.print_error")

    with pytest.raises(OperationFailedError):
        preconnect.upgrade_tools_reporting(HOST)

    printed.assert_called_once_with("Tools upgrade for 'box' failed: rc=2")


def test_a_successful_upgrade_prints_no_failure(mocker) -> None:  # noqa: ANN001
    upgrade = mocker.patch.object(preconnect, "run_tools_upgrade")
    printed = mocker.patch("remo_cli.core.output.print_error")

    preconnect.upgrade_tools_reporting(HOST)

    upgrade.assert_called_once_with(HOST)
    printed.assert_not_called()


# ---- every connecting command goes through pre_connect -----------------------


class _Stop(Exception):
    pass


@pytest.fixture
def shared(mocker):  # noqa: ANN001, ANN201
    """pre_connect replaced by a recorder that ends the command right there."""
    mocker.patch("remo_cli.core.ssh.resolve_remo_host", return_value=HOST)
    return mocker.patch.object(preconnect, "pre_connect", side_effect=_Stop)


def test_remo_shell_takes_the_shared_steps(shared) -> None:  # noqa: ANN001
    from remo_cli.cli.shell import shell

    result = CliRunner().invoke(shell, ["box", "-L", "8080"])

    assert isinstance(result.exception, _Stop)
    shared.assert_called_once_with(HOST, tunnels=("8080",), auto_started=False)


def test_remo_resume_falls_back_through_the_shared_steps(shared, mocker) -> None:  # noqa: ANN001
    from remo_cli.cli.resume import resume

    # No tab identity: resume prints its one line and falls back to `remo shell`.
    mocker.patch("remo_cli.core.tab_identity.detect_tab_identity", return_value=None)
    result = CliRunner().invoke(resume, ["box"])

    assert isinstance(result.exception, _Stop)
    shared.assert_called_once_with(HOST, tunnels=(), auto_started=False)


def test_remo_ide_takes_the_shared_steps(shared, mocker) -> None:  # noqa: ANN001
    from remo_cli.cli.ide import ide
    from remo_cli.core import ide as workstation

    mocker.patch.object(workstation, "choose_port", return_value=45678)
    result = CliRunner().invoke(ide, ["box", "-p", "app"])

    assert isinstance(result.exception, _Stop)
    shared.assert_called_once_with(HOST)


@pytest.mark.parametrize("flag", ["--stop", "--logout"])
def test_remo_ide_stop_and_logout_never_take_them(shared, mocker, flag: str) -> None:  # noqa: ANN001
    from remo_cli.cli.ide import ide
    from remo_cli.providers import ide as provider

    mocker.patch.object(provider, "stop", return_value=(0, False))
    mocker.patch.object(provider, "logout")
    result = CliRunner().invoke(ide, ["box", flag])

    assert result.exit_code == 0, result.output
    shared.assert_not_called()


# ---- run_tools_upgrade on the local host (spec 043) ----------------------------


def test_the_automatic_local_upgrade_grants_no_install_consent(mocker) -> None:  # noqa: ANN001
    """A yes to "upgrade the tools" is not a yes to installing packages: the
    upgrade runs `remo local setup`, which must still ask before installing."""
    from remo_cli.providers import local

    setup = mocker.patch.object(local, "setup")
    preconnect.run_tools_upgrade(KnownHost("local", "local", "localhost", "dev"))
    setup.assert_called_once()
    assert setup.call_args.kwargs.get("install_yes", False) is False
