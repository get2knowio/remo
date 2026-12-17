"""A detached job as ``remo jobs`` shows it (spec 039).

Parsed from the entries of ``remo-host jobs list --json`` and from
``remo-host jobs status --job ID --json``. The wire ``state`` keeps its three
protocol values (running / succeeded / failed) so older clients parse it
unchanged; the user-facing :attr:`DetachedJob.status` is derived here:

* ``cancelled`` — the host recorded a cancel while the job was running
  (whatever its exit code: a command may exit 0 on TERM);
* ``interrupted`` — failed with no exit code (the worker died: reboot, kill);
* otherwise the wire state.

:class:`~remo_cli.models.host_job.JobStatus` (shared with the web console's
generated types) is deliberately left untouched.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from remo_cli.models.host_job import JobState, _coerce_exit_code

STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
STATUS_INTERRUPTED = "interrupted"


@dataclass
class DetachedJob:
    """One detached job on a host."""

    job_id: str
    state: JobState
    kind: str = ""
    project: str = ""
    command: str = ""
    started_at: str = ""
    finished_at: str = ""
    exit_code: int | None = None
    cancelled: bool = False
    log_tail: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DetachedJob:
        """Parse a job entry. ``job_id`` and ``state`` are load-bearing and
        raise :class:`ValueError` when missing or unknown; every other field
        degrades to a safe default."""
        job_id = data.get("job_id")
        if not isinstance(job_id, str) or not job_id:
            raise ValueError(f"job entry has invalid 'job_id': {job_id!r}")
        raw_state = data.get("state")
        try:
            state = JobState(raw_state)
        except ValueError:
            raise ValueError(f"job entry has invalid 'state': {raw_state!r}") from None
        log_tail = data.get("log_tail")
        return cls(
            job_id=job_id,
            state=state,
            kind=str(data.get("kind") or ""),
            project=str(data.get("project") or ""),
            command=str(data.get("command") or ""),
            started_at=str(data.get("started_at") or ""),
            finished_at=str(data.get("finished_at") or ""),
            exit_code=_coerce_exit_code(data.get("exit_code")),
            cancelled=data.get("cancelled") is True,
            log_tail=log_tail if isinstance(log_tail, str) else None,
        )

    @property
    def status(self) -> str:
        """The user-facing status (see the module docstring)."""
        if self.state is JobState.RUNNING:
            return STATUS_RUNNING
        # Before the exit code: the host sets ``cancelled`` only when no exit
        # file predates its cancel marker, so a command that exited 0 on TERM
        # was still cancelled (contracts/remo-host-jobs.md).
        if self.cancelled:
            return STATUS_CANCELLED
        if self.state is JobState.SUCCEEDED:
            return STATUS_SUCCEEDED
        if self.exit_code is None:
            return STATUS_INTERRUPTED
        return STATUS_FAILED

    def to_dict(self) -> dict[str, Any]:
        """The ``remo jobs --json`` shape (contracts/json-output.md)."""
        doc: dict[str, Any] = {
            "job_id": self.job_id,
            "kind": self.kind,
            "project": self.project,
            "state": self.state.value,
            "status": self.status,
            "cancelled": self.cancelled,
            "exit_code": self.exit_code,
            "started_at": self.started_at,
            "finished_at": self.finished_at or None,
            "command": self.command,
        }
        if self.log_tail is not None:
            doc["log_tail"] = self.log_tail
        return doc
