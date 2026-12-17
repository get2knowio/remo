"""``remo jobs`` — detached jobs on a host: list, show, cancel (spec 039 US6).

Click wiring only; the work is in ``providers/jobs.py``. A detached job is
what ``remo shell HOST -p PROJECT --detach --exec CMD`` (and a project clone
or rebuild) starts on the host.
"""

from __future__ import annotations

import click

from remo_cli.cli._json import json_command
from remo_cli.cli.inventory import complete_host_names, complete_project_names

_JSON_HELP = "Print one JSON document on stdout."


@click.group("jobs")
def jobs() -> None:
    """Detached jobs on a host: list them, show one with its log, cancel one.

    HOST resolves like `remo shell HOST` (including the `local` host).
    """


@jobs.command("list")
@click.argument("host", shell_complete=complete_host_names)
@click.option(
    "-p",
    "--project",
    default=None,
    shell_complete=complete_project_names,
    help="Only this project's jobs.",
)
@click.option("--json", "as_json", is_flag=True, default=False, help=_JSON_HELP)
@json_command
def list_(host: str, project: str | None, as_json: bool) -> None:
    """List HOST's jobs, newest first."""
    from remo_cli.core.output import emit_json  # noqa: PLC0415
    from remo_cli.providers import jobs as provider  # noqa: PLC0415

    target = provider.resolve_host(host)
    found = provider.list_host_jobs(target, project)
    if as_json:
        emit_json({"host": host, "jobs": [j.to_dict() for j in found]})
    else:
        click.echo(provider.render_jobs(found, target))


@jobs.command("show")
@click.argument("host", shell_complete=complete_host_names)
@click.argument("job_id")
@click.option("--json", "as_json", is_flag=True, default=False, help=_JSON_HELP)
@json_command
def show(host: str, job_id: str, as_json: bool) -> None:
    """Show one job: its command, status, exit code and the end of its log."""
    from remo_cli.core.output import emit_json  # noqa: PLC0415
    from remo_cli.providers import jobs as provider  # noqa: PLC0415

    job = provider.show(provider.resolve_host(host), job_id)
    if as_json:
        emit_json({"host": host, "job": job.to_dict()})
    else:
        click.echo(provider.render_job(job))


@jobs.command("cancel")
@click.argument("host", shell_complete=complete_host_names)
@click.argument("job_id")
@click.option("--yes", "-y", is_flag=True, default=False, help="Do not ask for confirmation.")
@json_command
def cancel(host: str, job_id: str, yes: bool) -> None:
    """Cancel a running job (TERM, then KILL after a grace period).

    Asks first; with no answer (end of input) nothing is cancelled. A job
    that already finished is left as it is.
    """
    from remo_cli.core.errors import UserAbortedError  # noqa: PLC0415
    from remo_cli.core.output import confirm, print_info, print_success  # noqa: PLC0415
    from remo_cli.providers import jobs as provider  # noqa: PLC0415

    target = provider.resolve_host(host)
    if not yes and not confirm(f"Cancel job {job_id} on {host}?", yes_flag="--yes"):
        raise UserAbortedError("Not cancelled.")
    if provider.cancel(target, job_id):
        print_success(f"Cancelled {job_id}.")
    else:
        print_info(f"{job_id} had already finished; nothing to cancel.")
