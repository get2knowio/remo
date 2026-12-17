"""Business logic for ``remo jobs`` — detached jobs on a host (spec 039).

A host's jobs are kept by its host scripts (``remo-host jobs list|status|
cancel``); this module reaches them through the host's transport
(:func:`remo_cli.core.host_access.get_host_access`, SSH or this machine for
the ``local`` host). Hosts whose tools predate the job listing get the upgrade
command instead of a raw error.

No Click, no ``sys.exit``: failures raise the ``core/errors.py`` taxonomy.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from remo_cli.core.errors import OperationFailedError, PreconditionError
from remo_cli.core.host_access import get_host_access
from remo_cli.core.known_hosts import upgrade_command_for
from remo_cli.core.remo_host_client import (
    RemoHostClientError,
    RemoHostCommandError,
    cancel_job,
    get_job,
    list_jobs,
)
from remo_cli.models.detached_job import DetachedJob
from remo_cli.models.host import KnownHost
from remo_cli.providers.projects import _host_tools_too_old, resolve_host

__all__ = ["cancel", "list_host_jobs", "render_job", "render_jobs", "resolve_host", "show"]

T = TypeVar("T")


def _call(host: KnownHost, fn: Callable[[list[str]], T]) -> T:
    prefix = get_host_access(host).command_prefix(host, batch=True)
    try:
        return fn(prefix)
    except RemoHostCommandError as e:
        if e.returncode == 3:
            raise PreconditionError(e.stderr.strip() or str(e)) from e
        if _host_tools_too_old(e):
            raise PreconditionError(
                f"{host.name}'s host tools are too old to list or cancel jobs — "
                f"run: {upgrade_command_for(host)}"
            ) from e
        raise OperationFailedError(str(e)) from e
    except RemoHostClientError as e:
        raise OperationFailedError(str(e)) from e
    except ValueError as e:
        # Client-side validation of a job id or project name.
        raise PreconditionError(str(e)) from e


def list_host_jobs(host: KnownHost, project: str | None = None) -> list[DetachedJob]:
    """*host*'s jobs, newest first, optionally only *project*'s."""
    return _call(host, lambda prefix: list_jobs(prefix, project=project))


def show(host: KnownHost, job_id: str) -> DetachedJob:
    """One job with its log tail."""
    return _call(host, lambda prefix: get_job(prefix, job_id))


def cancel(host: KnownHost, job_id: str) -> bool:
    """Cancel *job_id*; returns whether it was still running."""
    return _call(host, lambda prefix: cancel_job(prefix, job_id))


def render_jobs(jobs: list[DetachedJob], host: KnownHost) -> str:
    """Plain-text job table (stdout)."""
    if not jobs:
        return f"No jobs on {host.name}."
    rows = [("JOB", "PROJECT", "KIND", "STATUS", "EXIT", "STARTED", "COMMAND")]
    for job in jobs:
        rows.append(
            (
                job.job_id,
                job.project or "-",
                job.kind or "-",
                job.status,
                "-" if job.exit_code is None else str(job.exit_code),
                job.started_at or "-",
                job.command or "-",
            )
        )
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]) - 1)]
    lines = []
    for r in rows:
        cells = [c.ljust(w) for c, w in zip(r[:-1], widths, strict=True)]
        lines.append("  ".join([*cells, r[-1]]).rstrip())
    return "\n".join(lines)


def render_job(job: DetachedJob) -> str:
    """Plain-text detail of one job, its log tail last (stdout)."""
    lines = [
        f"Job:      {job.job_id}",
        f"Project:  {job.project or '-'}",
        f"Kind:     {job.kind or '-'}",
        f"Command:  {job.command or '-'}",
        f"Status:   {job.status}",
        f"Exit:     {'-' if job.exit_code is None else job.exit_code}",
        f"Started:  {job.started_at or '-'}",
        f"Finished: {job.finished_at or '-'}",
    ]
    if job.log_tail:
        lines += ["", "--- log (last 8 KiB) ---", job.log_tail.rstrip("\n")]
    return "\n".join(lines)
