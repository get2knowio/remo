"""remo doctor — check this workstation and, optionally, registered hosts (spec 039 US2).

Click wiring only; the checks are ``core/diagnostics.py``. Read-only.
"""

from __future__ import annotations

import click

from remo_cli.cli._json import json_command
from remo_cli.cli.inventory import complete_host_names


@click.command("doctor")
@click.argument("names", nargs=-1, shell_complete=complete_host_names)
@click.option(
    "--all", "all_hosts", is_flag=True, default=False, help="Also check every registered host."
)
@click.option(
    "--json", "as_json", is_flag=True, default=False, help="Print one JSON report on stdout."
)
@click.option(
    "--timeout",
    type=click.FloatRange(min=1, max=120),
    default=10.0,
    show_default=True,
    help="Seconds to wait for each host.",
)
@json_command
def doctor(names: tuple[str, ...], all_hosts: bool, as_json: bool, timeout: float) -> int:
    """Check that this workstation (and optionally hosts) is ready for remo.

    Reports each check as ok, warn, fail or skip, with the exact next step for
    anything that is not ok. It never changes anything: no host is configured,
    started or registered, and no secret is printed. Exits 1 when a check
    fails.

    \b
    Examples:
      remo doctor
      remo doctor mybox
      remo doctor --all --json
    """
    import remo_cli
    from remo_cli.core.config import get_ansible_dir, get_remo_home_readonly
    from remo_cli.core.diagnostics import (
        DoctorReport,
        render_text,
        run_hosts_checks,
        run_workstation_checks,
    )
    from remo_cli.core.errors import PreconditionError
    from remo_cli.core.known_hosts import match_host_name
    from remo_cli.core.output import emit_json

    from remo_cli.core.stale_scripts import suppress

    # Doctor reports each host's tools version as a check of its own.
    suppress()
    version = remo_cli.__version__
    checks, hosts = run_workstation_checks(
        version=version, remo_home=get_remo_home_readonly(), ansible_dir=get_ansible_dir()
    )
    targets = []
    if all_hosts:
        targets = list(hosts)
    else:
        for name in names:
            match = match_host_name(list(hosts), name)
            if match is None:
                raise PreconditionError(
                    f"No host named '{name}' is registered. List them with: remo list --offline"
                )
            targets.append(match)
    checks += run_hosts_checks(targets, local_version=version, timeout=timeout)
    report = DoctorReport(remo_version=version, checks=checks)
    if as_json:
        emit_json(report.to_dict())
    else:
        click.echo(render_text(report))
    return 1 if report.failed else 0
