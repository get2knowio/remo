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


# ---- the cost notice before a start (owner decision 2026-12-21) ----------------

NOTICE = "Running instances bill per hour; stop them when idle."


def _fixture_provider(name: str, *, cost_notice: str | None, startable: bool = True):  # noqa: ANN202
    from remo_cli.core.provider_registry import (
        ConnectionSpec,
        NameFormat,
        ProviderDescriptor,
        temporary_registration,
    )

    return temporary_registration(
        ProviderDescriptor(
            type_name=name,
            display_name=name,
            default_instance_name="",
            name_format=NameFormat.FLAT,
            registry_fields=(),
            connection=ConnectionSpec(
                state_hook="x.state",
                pre_connect_hook="x.start" if startable else None,
            ),
            implementation="remo_cli.providers._nonexistent",
            cost_notice=cost_notice,
        )
    )


def _billable_host(type_: str = "billcli") -> KnownHost:
    return KnownHost(type_, "vm1", "192.0.2.50", "remo")


@pytest.fixture
def start_seams(mocker):  # noqa: ANN001, ANN201
    """The state query and the provider's start step, recording their order
    with every warning printed."""
    calls: list[str] = []
    seams = type("Seams", (), {})()
    seams.calls = calls
    seams.state = mocker.patch(
        "remo_cli.core.ssh.run_state_hook",
        side_effect=lambda host: calls.append("state") or seams.state_value,
    )
    seams.state_value = "stopped"
    seams.start = mocker.patch(
        "remo_cli.core.ssh.run_pre_connect_hook",
        side_effect=lambda host: calls.append("start") or host,
    )
    from remo_cli.core import output

    real_warning = output.print_warning
    seams.warning = mocker.patch(
        "remo_cli.core.output.print_warning",
        side_effect=lambda msg: calls.append(f"warn:{msg}") or real_warning(msg),
    )
    seams.confirm = mocker.patch("remo_cli.core.output.confirm")
    return seams


def test_a_stopped_billable_host_prints_the_notice_once_on_stderr_before_the_start(
    start_seams,  # noqa: ANN001
    capsys,  # noqa: ANN001
) -> None:
    with _fixture_provider("billcli", cost_notice=NOTICE):
        host = _billable_host()
        assert preconnect.auto_start_host(host) is host

    assert start_seams.calls == ["state", f"warn:{NOTICE}", "start"]
    out, err = capsys.readouterr()
    assert err.count(NOTICE) == 1
    assert out == ""
    start_seams.confirm.assert_not_called()


@pytest.mark.parametrize("state", ["running", "unknown"])
def test_no_notice_unless_the_host_reports_stopped(start_seams, capsys, state: str) -> None:  # noqa: ANN001
    """Running: nothing starts. Unknown: the provider's own start step still
    decides, as before, so no notice claims a start that may not happen."""
    start_seams.state_value = state
    with _fixture_provider("billcli", cost_notice=NOTICE):
        preconnect.auto_start_host(_billable_host())

    assert start_seams.calls == ["state", "start"]
    out, err = capsys.readouterr()
    assert NOTICE not in out + err


def test_a_free_provider_prints_no_notice_and_is_not_queried(start_seams, capsys) -> None:  # noqa: ANN001
    with _fixture_provider("freecli", cost_notice=None):
        preconnect.auto_start_host(_billable_host("freecli"))

    assert start_seams.calls == ["start"]
    start_seams.state.assert_not_called()
    assert capsys.readouterr() == ("", "")


def test_an_unstartable_billable_host_is_not_queried(start_seams, capsys) -> None:  # noqa: ANN001
    with _fixture_provider("halfcli", cost_notice=NOTICE, startable=False):
        preconnect.auto_start_host(_billable_host("halfcli"))

    start_seams.state.assert_not_called()
    start_seams.warning.assert_not_called()
    assert NOTICE not in "".join(capsys.readouterr())


def _stop_at_start(start_seams) -> None:  # noqa: ANN001
    """End the command at the provider's start step, once recorded."""
    calls = start_seams.calls

    def start(host):  # noqa: ANN001, ANN202
        calls.append("start")
        raise _Stop

    start_seams.start.side_effect = start


def _assert_notice_then_start(result, start_seams) -> None:  # noqa: ANN001
    assert isinstance(result.exception, _Stop), result.output
    assert start_seams.calls == ["state", f"warn:{NOTICE}", "start"]
    assert result.stderr.count(NOTICE) == 1
    assert NOTICE not in result.stdout


def test_remo_shell_prints_the_notice_before_starting(start_seams, mocker) -> None:  # noqa: ANN001
    from remo_cli.cli.shell import shell

    _stop_at_start(start_seams)
    with _fixture_provider("billcli", cost_notice=NOTICE):
        mocker.patch("remo_cli.core.ssh.resolve_remo_host", return_value=_billable_host())
        result = CliRunner().invoke(shell, ["vm1"])

    _assert_notice_then_start(result, start_seams)


def test_remo_resume_falling_back_to_shell_prints_the_notice(start_seams, mocker) -> None:  # noqa: ANN001
    from remo_cli.cli.resume import resume

    _stop_at_start(start_seams)
    mocker.patch("remo_cli.core.tab_identity.detect_tab_identity", return_value=None)
    with _fixture_provider("billcli", cost_notice=NOTICE):
        mocker.patch("remo_cli.core.ssh.resolve_remo_host", return_value=_billable_host())
        result = CliRunner().invoke(resume, ["vm1"])

    _assert_notice_then_start(result, start_seams)


def test_remo_ide_prints_the_notice_before_starting(start_seams, mocker) -> None:  # noqa: ANN001
    from remo_cli.cli.ide import ide
    from remo_cli.core import ide as workstation

    _stop_at_start(start_seams)
    mocker.patch.object(workstation, "choose_port", return_value=45678)
    with _fixture_provider("billcli", cost_notice=NOTICE):
        mocker.patch("remo_cli.core.ssh.resolve_remo_host", return_value=_billable_host())
        result = CliRunner().invoke(ide, ["vm1", "-p", "app"])

    _assert_notice_then_start(result, start_seams)


@pytest.mark.parametrize("flag", ["--stop", "--logout"])
def test_remo_ide_stop_and_logout_never_query_start_or_print_the_notice(
    start_seams,  # noqa: ANN001
    mocker,  # noqa: ANN001
    flag: str,
) -> None:
    from remo_cli.cli.ide import ide
    from remo_cli.providers import ide as provider

    mocker.patch.object(provider, "stop", return_value=(0, False))
    mocker.patch.object(provider, "logout")
    with _fixture_provider("billcli", cost_notice=NOTICE):
        mocker.patch("remo_cli.core.ssh.resolve_remo_host", return_value=_billable_host())
        result = CliRunner().invoke(ide, ["vm1", flag])

    assert result.exit_code == 0, result.output
    assert start_seams.calls == []
    assert NOTICE not in result.output + result.stderr


# ---- run_tools_upgrade on the local host (spec 043) ----------------------------


def test_the_automatic_local_upgrade_grants_no_install_consent(mocker) -> None:  # noqa: ANN001
    """A yes to "upgrade the tools" is not a yes to installing packages: the
    upgrade runs `remo local setup`, which must still ask before installing."""
    from remo_cli.providers import local

    setup = mocker.patch.object(local, "setup")
    preconnect.run_tools_upgrade(KnownHost("local", "local", "localhost", "dev"))
    setup.assert_called_once()
    assert setup.call_args.kwargs.get("install_yes", False) is False
