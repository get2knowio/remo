"""CLI-layer tests for `remo jobs` (spec 039 US6, contracts/cli.md)."""

from __future__ import annotations

import json
import subprocess

import pytest
from click.testing import CliRunner

from remo_cli.cli.jobs import jobs
from remo_cli.core import remo_host_client as client
from remo_cli.core.errors import PreconditionError
from remo_cli.models.detached_job import DetachedJob
from remo_cli.models.host import KnownHost
from remo_cli.providers import jobs as provider
from tests.conftest import seed_registry

HOST = KnownHost("ssh", "box", "box.example", "dev", instance_id="1", access_mode="direct")

RUNNING = DetachedJob.from_dict(
    {
        "job_id": "exec-20261216120000-1a2b3c4d",
        "kind": "exec",
        "project": "app",
        "state": "running",
        "started_at": "2026-12-16T12:00:00Z",
        "command": "make test",
    }
)
DONE = DetachedJob.from_dict(
    {
        "job_id": "exec-20261216110000-00000000",
        "kind": "exec",
        "project": "app",
        "state": "failed",
        "exit_code": 2,
        "started_at": "2026-12-16T11:00:00Z",
        "finished_at": "2026-12-16T11:01:00Z",
        "command": "make lint",
        "log_tail": "error: lint\n",
    }
)


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture(autouse=True)
def _registry(tmp_config_dir):
    seed_registry(tmp_config_dir, [HOST])


def test_list_text_table(runner, mocker):
    mocker.patch.object(provider, "list_host_jobs", return_value=[RUNNING, DONE])
    result = runner.invoke(jobs, ["list", "box"])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0].split()[:4] == ["JOB", "PROJECT", "KIND", "STATUS"]
    assert RUNNING.job_id in lines[1] and "running" in lines[1] and "make test" in lines[1]
    assert DONE.job_id in lines[2] and "failed" in lines[2]


def test_list_empty(runner, mocker):
    mocker.patch.object(provider, "list_host_jobs", return_value=[])
    result = runner.invoke(jobs, ["list", "box"])
    assert result.exit_code == 0
    assert result.output.strip() == "No jobs on box."


def test_list_json_is_one_document(runner, mocker):
    listing = mocker.patch.object(provider, "list_host_jobs", return_value=[RUNNING])
    result = runner.invoke(jobs, ["list", "box", "-p", "app", "--json"])
    assert result.exit_code == 0
    doc = json.loads(result.stdout)
    assert doc["schema"] == 1 and doc["host"] == "box"
    assert [j["job_id"] for j in doc["jobs"]] == [RUNNING.job_id]
    assert doc["jobs"][0]["status"] == "running"
    assert listing.call_args.args[1] == "app"


def test_show_text_and_json(runner, mocker):
    mocker.patch.object(provider, "show", return_value=DONE)
    text = runner.invoke(jobs, ["show", "box", DONE.job_id])
    assert text.exit_code == 0
    assert "Status:   failed" in text.output and "error: lint" in text.output
    as_json = runner.invoke(jobs, ["show", "box", DONE.job_id, "--json"])
    doc = json.loads(as_json.stdout)
    assert doc["job"]["exit_code"] == 2 and doc["job"]["log_tail"] == "error: lint\n"


def test_unknown_host_json_error_document(runner):
    result = runner.invoke(jobs, ["list", "nope", "--json"])
    assert result.exit_code == 1
    doc = json.loads(result.stdout)
    assert doc["error"]["kind"] == "PreconditionError"
    assert "nope" in result.stderr


def test_cancel_asks_and_end_of_input_declines(runner, mocker):
    cancel = mocker.patch.object(provider, "cancel")
    result = runner.invoke(jobs, ["cancel", "box", RUNNING.job_id], input="")
    assert result.exit_code == 3
    cancel.assert_not_called()
    assert "--yes" in result.stderr
    assert "No answer received" in result.stderr


def test_cancel_with_yes(runner, mocker):
    cancel = mocker.patch.object(provider, "cancel", return_value=True)
    result = runner.invoke(jobs, ["cancel", "box", RUNNING.job_id, "--yes"])
    assert result.exit_code == 0, result.output
    assert cancel.call_args.args[1] == RUNNING.job_id
    assert "Cancelled" in result.output


def test_cancel_confirmed_but_already_finished(runner, mocker):
    mocker.patch.object(provider, "cancel", return_value=False)
    result = runner.invoke(jobs, ["cancel", "box", DONE.job_id], input="y\n")
    assert result.exit_code == 0
    assert "already finished" in result.output


# --- provider: old host tools and client errors --------------------------------


def test_old_host_tools_get_upgrade_advice(mocker):
    mocker.patch(
        "remo_cli.providers.jobs.list_jobs",
        side_effect=client.RemoHostCommandError(
            4, "remo-host: unsupported subcommand: jobs list", verb="jobs list"
        ),
    )
    with pytest.raises(PreconditionError, match="too old.*run: remo configure box"):
        provider.list_host_jobs(HOST)


def test_unknown_job_is_a_precondition_error(mocker):
    mocker.patch(
        "remo_cli.providers.jobs.get_job",
        side_effect=client.RemoHostCommandError(
            3, "remo-host: jobs status: unknown job: x", verb="jobs status"
        ),
    )
    with pytest.raises(PreconditionError, match="unknown job"):
        provider.show(HOST, "x")


def test_malformed_job_id_is_refused_before_any_connection(mocker):
    invoke = mocker.patch("remo_cli.core.remo_host_client._invoke")
    with pytest.raises(PreconditionError):
        provider.cancel(HOST, "../x")
    invoke.assert_not_called()


# --- client argv ---------------------------------------------------------------


def test_argv_for_the_new_verbs():
    assert client.build_remo_host_argv("jobs list") == ["remo-host", "jobs", "list", "--json"]
    assert client.build_remo_host_argv("jobs list", project="app") == [
        "remo-host",
        "jobs",
        "list",
        "--project",
        "app",
        "--json",
    ]
    assert client.build_remo_host_argv("jobs cancel", job="j1") == [
        "remo-host",
        "jobs",
        "cancel",
        "--job",
        "j1",
        "--json",
    ]
    with pytest.raises(ValueError):
        client.build_remo_host_argv("jobs cancel")
    with pytest.raises(ValueError):
        client.build_remo_host_argv("jobs list", job="j1")


def test_list_jobs_skips_unparseable_entries(mocker):
    mocker.patch.object(
        client,
        "run_remo_host_json",
        return_value={
            "protocol_version": 1,
            "jobs": [{"job_id": "a", "state": "running"}, {"state": "x"}, 5],
        },
    )
    assert [j.job_id for j in client.list_jobs(["ssh", "h"])] == ["a"]


def test_list_jobs_requires_the_jobs_array(mocker):
    mocker.patch.object(client, "run_remo_host_json", return_value={"protocol_version": 1})
    with pytest.raises(client.MalformedResponseError):
        client.list_jobs(["ssh", "h"])


def test_list_jobs_accepts_an_existing_project_name_with_a_space(mocker):
    """Project names with spaces are legal on the host; the argv is quoted."""
    invoke = mocker.patch(
        "remo_cli.core.remo_host_client._invoke",
        return_value=subprocess.CompletedProcess([], 0, b'{"protocol_version":1,"jobs":[]}', b""),
    )
    assert client.list_jobs(["ssh", "h"], project="my app") == []
    argv = invoke.call_args.args[0]
    assert argv[-3:] == ["--project", "'my app'", "--json"]


@pytest.mark.parametrize("project", ["-rf", ".", "a/b"])
def test_list_jobs_refuses_unsafe_project_names_before_any_connection(mocker, project):
    invoke = mocker.patch("remo_cli.core.remo_host_client._invoke")
    with pytest.raises(PreconditionError):
        client.list_jobs(["ssh", "h"], project=project)
    invoke.assert_not_called()
