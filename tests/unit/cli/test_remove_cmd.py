"""CLI-layer tests for `remo remove` (feature 014, US2). Provider logic mocked."""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from remo_cli.cli.added import remove


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_success_calls_provider_and_exits_zero(runner, mocker) -> None:
    prov = mocker.patch("remo_cli.providers.added.remove", return_value=0)
    result = runner.invoke(remove, ["box", "--yes"])
    assert result.exit_code == 0
    prov.assert_called_once_with(name="box", assume_yes=True, forget=False)


def test_confirm_flag_default_false(runner, mocker) -> None:
    prov = mocker.patch("remo_cli.providers.added.remove", return_value=0)
    runner.invoke(remove, ["box"])
    assert prov.call_args.kwargs["assume_yes"] is False


def test_nonzero_rc_propagates(runner, mocker) -> None:
    mocker.patch("remo_cli.providers.added.remove", return_value=1)
    result = runner.invoke(remove, ["box", "--yes"])
    assert result.exit_code == 1


def test_forget_flag_is_forwarded(runner, mocker) -> None:
    """Spec 036 FR-004: --forget reaches the provider layer; default off."""
    prov = mocker.patch("remo_cli.providers.added.remove", return_value=0)
    result = runner.invoke(remove, ["box", "--forget", "--yes"])
    assert result.exit_code == 0
    prov.assert_called_once_with(name="box", assume_yes=True, forget=True)


def test_forget_help_says_local_registry_only(runner) -> None:
    result = runner.invoke(remove, ["--help"])
    assert "--forget" in result.output
    assert "never contacts the provider" in " ".join(result.output.split())


def test_end_of_input_declines_with_exit_3_and_keeps_the_host(runner, tmp_config_dir) -> None:
    """FR-005/FR-006: a closed stdin is "no"; declined exits 3, nothing changes."""
    from remo_cli.core.known_hosts import get_known_hosts, save_known_host
    from remo_cli.models.host import KnownHost

    save_known_host(KnownHost(type="ssh", name="box", host="192.0.2.10", user="dev"))
    result = runner.invoke(remove, ["box"], input="")
    assert result.exit_code == 3
    assert "No answer received" in result.stderr and "--yes" in result.stderr
    assert [h.name for h in get_known_hosts(type_filter="ssh")] == ["box"]
