"""remo list — every registered host and its projects (spec 039 US3).

Click wiring only; the inventory itself is ``core/inventory.py``. Also home to
the shell-completion callbacks for host names and cached project names (FR-027),
which never make a network call.
"""

from __future__ import annotations

from typing import Any

import click

from remo_cli.cli._json import json_command


def complete_host_names(ctx: click.Context, param: click.Parameter, incomplete: str) -> list[str]:
    """Registered host names, as ``remo shell NAME`` accepts them. Read-only."""
    try:
        from remo_cli.core.registry import read_registry

        names = {h.name for h in read_registry(readonly=True).hosts}
    except Exception:  # noqa: BLE001 — completion must never print a traceback
        return []
    return sorted(n for n in names if n.startswith(incomplete))


def complete_project_names(
    ctx: click.Context, param: click.Parameter, incomplete: str
) -> list[str]:
    """Project names seen by the last ``remo list``, for the host already typed."""
    host: Any = None
    params = ctx.params if ctx is not None else {}
    for key in ("name", "host"):
        if params.get(key):
            host = params[key]
            break
    try:
        from remo_cli.core.inventory import cached_project_names

        names = cached_project_names(host)
    except Exception:  # noqa: BLE001
        return []
    return [n for n in names if n.startswith(incomplete)]


@click.command("list")
@click.option(
    "--json", "as_json", is_flag=True, default=False, help="Print one JSON document on stdout."
)
@click.option(
    "--offline",
    is_flag=True,
    default=False,
    help="Make no connection: show the registry and the last observed projects.",
)
@click.option(
    "--timeout",
    type=click.FloatRange(min=0.5, max=120),
    default=5.0,
    show_default=True,
    help="Seconds to wait for each host.",
)
@json_command
def list_command(as_json: bool, offline: bool, timeout: float) -> None:
    """List every registered host and, for each reachable host, its projects.

    Hosts are asked concurrently and read-only: a slow or unreachable host
    never holds up the others, nothing is started or configured, and a host
    that does not answer shows its last observed projects marked stale.

    \b
    Examples:
      remo list
      remo list --offline
      remo list --json --timeout 10
    """
    from remo_cli.core.inventory import collect_inventory, render_text
    from remo_cli.core.output import emit_json, print_warning
    from remo_cli.core.registry import read_registry

    view = read_registry(readonly=True)
    inventory = collect_inventory(
        view.hosts,
        timeout=timeout,
        offline=offline,
        warn=print_warning,
        unlisted_entries=view.unknown_entries,
        unknown_types=[(entry.name, entry.type) for entry in view.unknown],
    )
    if as_json:
        emit_json(inventory.to_dict())
    else:
        click.echo(render_text(inventory))
