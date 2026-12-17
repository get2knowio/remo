"""What a host-tools upgrade would do, without doing it (spec 039 US5).

``remo configure NAME --dry-run`` and ``remo <type> upgrade NAME --dry-run``
build an :class:`UpgradePlan` from one bounded, BatchMode read of the host's
version marker. Building a plan never runs Ansible, never runs a provider's
pre-connect hook (so a stopped host stays stopped) and never prompts; an
unreachable host yields ``current_version = None`` and is still a plan.
"""

from __future__ import annotations

import shlex
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from remo_cli.models.host import KnownHost

DEFAULT_TIMEOUT_S = 10.0

RECOVERY_NOTE = (
    "Configuration is idempotent: re-running the same command is safe and finishes an "
    "interrupted run. Tools already at the target version are left as they are."
)


@dataclass(frozen=True)
class UpgradePlan:
    host: str
    type: str
    reachable: bool
    current_version: str | None
    target_version: str
    tools_only: tuple[str, ...]
    tools_skip: tuple[str, ...]
    command: str
    error: str | None
    recovery: str = RECOVERY_NOTE

    @property
    def up_to_date(self) -> bool:
        return self.current_version is not None and self.current_version == self.target_version

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["tools_only"] = list(self.tools_only)
        data["tools_skip"] = list(self.tools_skip)
        return data


def command_with_tools(base: str, only: Sequence[str], skip: Sequence[str]) -> str:
    parts = [base]
    parts += [f"--only {shlex.quote(t)}" for t in only]
    parts += [f"--skip {shlex.quote(t)}" for t in skip]
    return " ".join(parts)


def build_upgrade_plan(
    host: KnownHost,
    *,
    base_command: str,
    only: Sequence[str] = (),
    skip: Sequence[str] = (),
    timeout: float = DEFAULT_TIMEOUT_S,
    probe: Callable[[KnownHost, float], Any] | None = None,
    target_version: str | None = None,
) -> UpgradePlan:
    from remo_cli.core.version import get_current_version

    if probe is None:
        from remo_cli.core.ssh import probe_host_tools

        def probe(h: KnownHost, t: float) -> Any:
            return probe_host_tools(h, timeout=t)

    result = probe(host, timeout)
    error = result.error
    return UpgradePlan(
        host=host.name,
        type=host.type,
        reachable=error is None,
        current_version=None if error is not None else result.version,
        target_version=target_version or get_current_version(),
        tools_only=tuple(only),
        tools_skip=tuple(skip),
        command=command_with_tools(base_command, only, skip),
        error=error.strip().splitlines()[-1] if error else None,
    )


def render_plan(plan: UpgradePlan) -> str:
    if not plan.reachable:
        current = f"unknown (host not reachable: {plan.error})"
    elif plan.current_version is None:
        current = "not installed"
    else:
        current = f"v{plan.current_version}"
    tools = "all tool groups"
    if plan.tools_only:
        tools = "only " + ", ".join(plan.tools_only)
    if plan.tools_skip:
        tools += " except " + ", ".join(plan.tools_skip)
    lines = [
        f"Upgrade plan for {plan.host} ({plan.type}) — dry run, nothing was changed",
        f"  host tools now:   {current}",
        f"  after the run:    v{plan.target_version}",
        f"  tools:            {tools}",
        f"  command:          {plan.command}",
    ]
    if plan.up_to_date:
        lines.append("  The host already runs this version; a run re-applies configuration only.")
    lines.append(f"  {plan.recovery}")
    return "\n".join(lines)
