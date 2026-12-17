"""DetachedJob parsing and the derived user-facing status (spec 039 US6)."""

from __future__ import annotations

import pytest

from remo_cli.models.detached_job import DetachedJob
from remo_cli.models.host_job import JobState


def _entry(**overrides: object) -> dict:
    base = {
        "job_id": "exec-20261216120000-1a2b3c4d",
        "kind": "exec",
        "project": "app",
        "state": "running",
        "exit_code": None,
        "started_at": "2026-12-16T12:00:00Z",
        "finished_at": None,
        "cancelled": False,
        "command": "make test",
    }
    base.update(overrides)
    return base


@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        ({}, "running"),
        ({"state": "succeeded", "exit_code": 0}, "succeeded"),
        ({"state": "failed", "exit_code": 2}, "failed"),
        ({"state": "failed", "exit_code": None}, "interrupted"),
        ({"state": "failed", "exit_code": None, "cancelled": True}, "cancelled"),
        ({"state": "failed", "exit_code": 143, "cancelled": True}, "cancelled"),
        # A command that exits 0 on TERM was still cancelled: the host reports
        # ``cancelled`` only when no exit file predates the cancel, so a job that
        # had already finished never carries it (contracts/remo-host-jobs.md).
        ({"state": "succeeded", "exit_code": 0, "cancelled": True}, "cancelled"),
    ],
)
def test_status_derivation(overrides: dict, status: str) -> None:
    assert DetachedJob.from_dict(_entry(**overrides)).status == status


def test_to_dict_carries_the_wire_state_and_the_derived_status() -> None:
    doc = DetachedJob.from_dict(_entry(state="failed", cancelled=True)).to_dict()
    assert doc["state"] == "failed"
    assert doc["status"] == "cancelled"
    assert doc["job_id"].startswith("exec-")
    assert doc["finished_at"] is None
    assert "log_tail" not in doc
    assert DetachedJob.from_dict(_entry(log_tail="x\n")).to_dict()["log_tail"] == "x\n"


@pytest.mark.parametrize(
    "bad", [{"job_id": ""}, {"job_id": None}, {"state": "paused"}, {"state": None}]
)
def test_load_bearing_fields_are_validated(bad: dict) -> None:
    with pytest.raises(ValueError):
        DetachedJob.from_dict(_entry(**bad))


def test_other_fields_degrade() -> None:
    job = DetachedJob.from_dict(
        {"job_id": "j1", "state": "running", "cancelled": "yes", "exit_code": True}
    )
    assert job.state is JobState.RUNNING
    assert job.cancelled is False
    assert job.exit_code is None
    assert job.kind == "" and job.command == ""
