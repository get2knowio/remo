"""One decision about starting a stopped host, shared by Home and the CLI (#379).

``core.start_consent`` answers billable / startable / consent required from
the provider descriptor and carries the cost notice. ``remo home`` asks in the
page; ``remo shell`` / ``remo ide`` / ``remo resume`` name the host, which is
the request, so they keep starting it without a prompt. Fixture descriptors
only: no provider literal.
"""

from __future__ import annotations

import pytest

from remo_cli.core import start_consent
from remo_cli.core.errors import ConsentRequiredError
from remo_cli.core.provider_registry import (
    ConnectionSpec,
    NameFormat,
    ProviderDescriptor,
    temporary_registration,
)
from remo_cli.models.host import KnownHost

NOTICE = "Running instances bill per hour; stop them when idle."


def _provider(name: str, *, cost_notice: str | None, state: bool = True, start: bool = True):  # noqa: ANN202
    return temporary_registration(
        ProviderDescriptor(
            type_name=name,
            display_name=name,
            default_instance_name="",
            name_format=NameFormat.FLAT,
            registry_fields=(),
            connection=ConnectionSpec(
                state_hook="x.state" if state else None,
                pre_connect_hook="x.start" if start else None,
            ),
            implementation="remo_cli.providers._nonexistent",
            cost_notice=cost_notice,
        )
    )


def _host(type_: str) -> KnownHost:
    return KnownHost(type_, "vm1", "192.0.2.50", "remo")


def test_a_billable_startable_host_needs_consent_until_confirmed() -> None:
    with _provider("bill379", cost_notice=NOTICE):
        unconfirmed = start_consent.start_decision(_host("bill379"), confirmed=False)
        confirmed = start_consent.start_decision(_host("bill379"), confirmed=True)
    assert unconfirmed == start_consent.StartDecision(
        billable=True, startable=True, consent_required=True, cost_notice=NOTICE
    )
    assert confirmed.consent_required is False
    assert confirmed.cost_notice == NOTICE and confirmed.billable and confirmed.startable


def test_a_host_without_a_cost_notice_never_needs_consent() -> None:
    with _provider("free379", cost_notice=None):
        decision = start_consent.start_decision(_host("free379"), confirmed=False)
    assert decision == start_consent.StartDecision(
        billable=False, startable=True, consent_required=False, cost_notice=""
    )


@pytest.mark.parametrize(("state", "start"), [(False, True), (True, False), (False, False)])
def test_startable_needs_both_the_state_query_and_the_start_step(state: bool, start: bool) -> None:
    with _provider("half379", cost_notice=NOTICE, state=state, start=start):
        decision = start_consent.start_decision(_host("half379"), confirmed=False)
    assert decision.startable is False
    assert decision.billable is True and decision.consent_required is True


@pytest.mark.parametrize("type_", ["ssh", "not-a-registered-type"])
def test_a_host_of_no_registered_provider_is_neither_billable_nor_startable(type_: str) -> None:
    decision = start_consent.start_decision(_host(type_), confirmed=False)
    assert decision == start_consent.StartDecision(
        billable=False, startable=False, consent_required=False, cost_notice=""
    )


def test_the_gate_refuses_an_unconfirmed_billable_start_with_the_cost_notice() -> None:
    with _provider("bill379", cost_notice=NOTICE), pytest.raises(ConsentRequiredError) as raised:
        start_consent.gate_start(_host("bill379"), confirmed=False, how_to_confirm="Say yes")
    assert raised.value.cost_notice == NOTICE
    assert str(raised.value) == "Starting 'vm1' can cost money. Say yes; nothing was started."
    assert str(raised.value) == start_consent.consent_message("vm1", "Say yes")


def test_the_gate_uses_its_default_hint_when_the_surface_names_none() -> None:
    with _provider("bill379", cost_notice=NOTICE), pytest.raises(ConsentRequiredError) as raised:
        start_consent.gate_start(_host("bill379"), confirmed=False)
    assert str(raised.value) == start_consent.consent_message("vm1", start_consent.CONFIRM_TO_START)


def test_the_gate_passes_a_confirmed_start_and_a_free_one() -> None:
    with _provider("bill379", cost_notice=NOTICE):
        assert start_consent.gate_start(_host("bill379"), confirmed=True).billable is True
    with _provider("free379", cost_notice=None):
        assert start_consent.gate_start(_host("free379"), confirmed=False).billable is False


# ---- the CLI's auto-start goes through the same gate and never prompts -------


def test_auto_start_takes_its_decision_from_the_shared_gate_and_still_starts(mocker) -> None:  # noqa: ANN001
    from remo_cli.cli import preconnect

    calls: list[str] = []
    gate = mocker.patch(
        "remo_cli.core.start_consent.gate_start",
        side_effect=lambda host, **kw: (
            calls.append("gate") or start_consent.start_decision(host, **kw)
        ),
    )
    refreshed = KnownHost("bill379", "vm1", "198.51.100.7", "remo")
    mocker.patch(
        "remo_cli.core.ssh.run_pre_connect_hook",
        side_effect=lambda host: calls.append("start") or refreshed,
    )
    confirm = mocker.patch("remo_cli.core.output.confirm")
    with _provider("bill379", cost_notice=NOTICE):
        assert preconnect.auto_start_host(_host("bill379")) is refreshed
    assert calls == ["gate", "start"]
    assert gate.call_args.kwargs == {"confirmed": True}
    confirm.assert_not_called()


def test_auto_start_exits_with_the_code_of_a_gate_refusal(mocker) -> None:  # noqa: ANN001
    """The gate's refusal ends like any provider refusal on the CLI: one line,
    its exit code, and the host is never started."""
    from remo_cli.cli import preconnect

    mocker.patch(
        "remo_cli.core.start_consent.gate_start",
        side_effect=ConsentRequiredError("Starting 'vm1' can cost money.", cost_notice=NOTICE),
    )
    hook = mocker.patch("remo_cli.core.ssh.run_pre_connect_hook")
    printed = mocker.patch("remo_cli.core.output.print_error")
    with pytest.raises(SystemExit) as raised:
        preconnect.auto_start_host(_host("bill379"))
    assert raised.value.code == ConsentRequiredError("x").exit_code
    printed.assert_called_once_with("Starting 'vm1' can cost money.")
    hook.assert_not_called()


# ---- Home and the CLI show the same words -------------------------------------


def test_home_refuses_with_the_shared_message_and_notice() -> None:
    from remo_cli.providers import home

    with _provider("bill379", cost_notice=NOTICE), pytest.raises(ConsentRequiredError) as raised:
        start_consent.gate_start(
            _host("bill379"), confirmed=False, how_to_confirm=home.CONFIRM_IN_PAGE
        )
    assert str(raised.value) == (
        "Starting 'vm1' can cost money. Confirm in the page to start it; nothing was started."
    )
    assert raised.value.cost_notice == NOTICE


def test_inventory_flags_come_from_the_shared_decision() -> None:
    from remo_cli.core import inventory

    with _provider("bill379", cost_notice=NOTICE, state=False):
        host = _host("bill379")
        decision = start_consent.start_decision(host, confirmed=True)
        assert inventory._billable(host) is decision.billable is True
        assert inventory._startable(host) is decision.startable is False


# ---- the cost notice before a confirmed start (owner decision 2026-12-21) ------


@pytest.mark.parametrize(
    ("state", "expected"), [("stopped", NOTICE), ("running", ""), ("unknown", "")]
)
def test_the_notice_is_shown_only_when_a_start_will_happen(
    mocker,  # noqa: ANN001
    state: str,
    expected: str,
) -> None:
    query = mocker.patch("remo_cli.core.ssh.run_state_hook", return_value=state)
    with _provider("bill379", cost_notice=NOTICE):
        host = _host("bill379")
        decision = start_consent.start_decision(host, confirmed=True)
        assert start_consent.notice_before_start(decision, host) == expected
    query.assert_called_once_with(host)


def test_a_free_provider_shows_no_notice_and_is_not_queried(mocker) -> None:  # noqa: ANN001
    query = mocker.patch("remo_cli.core.ssh.run_state_hook", return_value="stopped")
    with _provider("free379", cost_notice=None):
        host = _host("free379")
        decision = start_consent.start_decision(host, confirmed=True)
        assert start_consent.notice_before_start(decision, host) == ""
    query.assert_not_called()


@pytest.mark.parametrize(("state", "start"), [(False, True), (True, False), (False, False)])
def test_an_unstartable_billable_host_shows_no_notice_and_is_not_queried(
    mocker,  # noqa: ANN001
    state: bool,
    start: bool,
) -> None:
    query = mocker.patch("remo_cli.core.ssh.run_state_hook", return_value="stopped")
    with _provider("half379", cost_notice=NOTICE, state=state, start=start):
        host = _host("half379")
        decision = start_consent.start_decision(host, confirmed=True)
        assert start_consent.notice_before_start(decision, host) == ""
    query.assert_not_called()


def test_a_host_of_no_registered_provider_is_not_queried(mocker) -> None:  # noqa: ANN001
    query = mocker.patch("remo_cli.core.ssh.run_state_hook", return_value="stopped")
    host = _host("ssh")
    decision = start_consent.start_decision(host, confirmed=True)
    assert start_consent.notice_before_start(decision, host) == ""
    query.assert_not_called()


def test_the_notice_is_the_one_home_shows(mocker) -> None:  # noqa: ANN001
    """Home's page shows the gate's ``cost_notice``; the CLI prints the same words."""
    mocker.patch("remo_cli.core.ssh.run_state_hook", return_value="stopped")
    with _provider("bill379", cost_notice=NOTICE):
        host = _host("bill379")
        with pytest.raises(ConsentRequiredError) as raised:
            start_consent.gate_start(host, confirmed=False)
        decision = start_consent.start_decision(host, confirmed=True)
        assert start_consent.notice_before_start(decision, host) == raised.value.cost_notice
