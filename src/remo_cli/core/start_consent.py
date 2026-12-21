"""The one decision about starting a stopped host (issue #379).

Layer: core. Reads provider descriptors only (``core/provider_registry``),
never a provider module, so it carries no provider literal.

Every surface that may start a stopped instance asks this module the same
three questions and shows the same cost notice:

- **billable** — the provider declares a ``cost_notice`` (spec 039 FR-031):
  a running host of this type costs money.
- **startable** — the provider declares both the read-only ``state_hook`` and
  the ``pre_connect_hook`` that starts the instance (spec 042): a surface can
  tell a stopped host apart and start it.
- **consent required** — the host is billable and the person has not asked
  for the start.

What counts as the person asking differs by surface, and that is the only
thing a caller supplies:

- ``remo shell`` / ``remo ide`` / ``remo resume`` name the host on the command
  line; connecting to it starts a stopped instance and always has (spec 028
  FR-014). The command is the request, so they pass ``confirmed=True`` and
  keep starting the instance without a prompt. They do print the cost notice,
  on stderr, when a start is about to happen (:func:`notice_before_start`;
  owner decision 2026-12-21).
- ``remo home`` lists hosts nobody named; it passes the page's explicit
  confirmation, and an unconfirmed start of a billable host is refused with
  the cost notice so the page can ask (spec 042 FR-024).
"""

from __future__ import annotations

from dataclasses import dataclass

from remo_cli.core.errors import ConsentRequiredError
from remo_cli.models.host import KnownHost

__all__ = [
    "CONFIRM_TO_START",
    "StartDecision",
    "consent_message",
    "gate_start",
    "notice_before_start",
    "start_decision",
]


@dataclass(frozen=True)
class StartDecision:
    """What a surface may do about starting *host* (issue #379)."""

    #: The provider bills a running host (it declares a cost notice).
    billable: bool
    #: The provider can tell a stopped instance and start it.
    startable: bool
    #: Starting needs the person's explicit confirmation first.
    consent_required: bool
    #: The provider's cost notice, verbatim; ``""`` when it declares none.
    cost_notice: str


def _descriptor_fields(host: KnownHost) -> tuple[str, bool]:
    from remo_cli.core.provider_registry import get_descriptor, is_provider_type

    if not is_provider_type(host.type):
        return "", False
    descriptor = get_descriptor(host.type)
    connection = descriptor.connection
    startable = bool(getattr(connection, "state_hook", None) and connection.pre_connect_hook)
    return descriptor.cost_notice or "", startable


def start_decision(host: KnownHost, *, confirmed: bool) -> StartDecision:
    """The decision for *host*. *confirmed*: the person asked for this start
    (a command naming the host, or an explicit confirmation in a page)."""
    notice, startable = _descriptor_fields(host)
    billable = bool(notice)
    return StartDecision(
        billable=billable,
        startable=startable,
        consent_required=billable and not confirmed,
        cost_notice=notice,
    )


def consent_message(name: str, how_to_confirm: str) -> str:
    """The refusal shown when consent is missing; the same words on every surface."""
    return f"Starting '{name}' can cost money. {how_to_confirm}; nothing was started."


#: The confirmation hint when a surface names none of its own.
CONFIRM_TO_START = "Confirm to start it"


def gate_start(
    host: KnownHost, *, confirmed: bool, how_to_confirm: str = CONFIRM_TO_START
) -> StartDecision:
    """:func:`start_decision`, raising ``ConsentRequiredError`` (carrying the
    cost notice) when consent is required and missing. Starts nothing."""
    decision = start_decision(host, confirmed=confirmed)
    if decision.consent_required:
        raise ConsentRequiredError(
            consent_message(host.name, how_to_confirm), cost_notice=decision.cost_notice
        )
    return decision


def notice_before_start(decision: StartDecision, host: KnownHost) -> str:
    """The cost notice to show before a confirmed start of *host*, or ``""``.

    Non-empty only when a start is about to happen: the provider bills
    (*decision* ``billable``), can start the instance (``startable``) and its
    read-only ``state_hook`` reports ``"stopped"``. The start itself remains
    the provider's ``pre_connect_hook``'s call, made a moment later. The text is the provider's
    ``cost_notice`` verbatim, the same words ``remo home``'s page and
    ``remo <provider> create`` show.

    The state is queried only for a billable, startable host, so a free or
    unstartable provider pays no extra round trip. The query is the provider's
    bounded ``state_hook`` (spec 042: one short attempt), so on a running
    billable host a connect costs one extra read-only call.
    """
    if not (decision.billable and decision.startable):
        return ""
    from remo_cli.core.ssh import run_state_hook

    if run_state_hook(host) != "stopped":
        # "running": nothing will start. "unknown": the query failed or timed
        # out, and the provider's own pre_connect_hook still decides whether to
        # start, as before. A notice there would claim a start that may not
        # happen, so none is shown; the hook says what it does itself.
        return ""
    return decision.cost_notice
