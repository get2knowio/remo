"""Detached jobs on the host (spec 039 US6): the rendered host scripts.

`project-launch --detach --exec CMD` starts an ``exec`` job; `remo-host jobs
list|status|cancel` report and cancel it. These run the rendered templates in
a temp HOME against a plain (no dev container) project, so every job runs on
the host itself; ``ContainerJobHost`` adds a dev container project whose
engine shim runs each exec locally. The container path's stop-rule
registration is covered by
``test_session_shell_container_ownership.py::
test_detached_worker_is_protected_before_the_engine_sees_its_exec``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from remo_cli.models.detached_job import DetachedJob
from tests.unit.test_session_shell import BASH, render

SETSID = shutil.which("setsid")
pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")

PATH = "/usr/bin:/bin:/usr/local/bin"


class JobHost:
    def __init__(self, root: Path) -> None:
        self.home = root / "home"
        self.bin = self.home / ".local" / "bin"
        self.bin.mkdir(parents=True)
        self.projects = root / "projects"
        (self.projects / "app").mkdir(parents=True)
        (self.projects / "other").mkdir(parents=True)
        ctx = {"dev_workspace_dir": str(self.projects)}
        for name, template in (
            ("remo-lib.sh", "remo-lib.sh.j2"),
            ("project-launch", "project-launch.sh.j2"),
            ("remo-host", "remo-host.sh.j2"),
        ):
            path = self.bin / name
            path.write_text(render(template, **ctx))
            path.chmod(0o755)
        self.jobs = self.home / ".local" / "state" / "remo" / "jobs"

    def env(self, **extra: str) -> dict[str, str]:
        return {"PATH": PATH, "HOME": str(self.home), **extra}

    def launch(self, project: str, command: str) -> str:
        result = subprocess.run(
            [
                BASH,
                str(self.bin / "project-launch"),
                "--project",
                project,
                "--detach",
                "--exec",
                command,
            ],
            capture_output=True,
            text=True,
            env=self.env(),
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        line = result.stdout.strip().splitlines()[-1]
        assert line.startswith(f"Launched detached in {project} (job: exec-")
        return line.split("job: ", 1)[1].split(",", 1)[0]

    def host(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [BASH, str(self.bin / "remo-host"), *args],
            capture_output=True,
            text=True,
            env=self.env(**env),
            timeout=60,
        )

    def status(self, job_id: str) -> dict:
        result = self.host("jobs", "status", "--job", job_id, "--json")
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    def wait_finished(self, job_id: str, timeout: float = 20) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            payload = self.status(job_id)
            if payload["state"] != "running":
                return payload
            time.sleep(0.1)
        pytest.fail(f"job {job_id} still running")

    def wait_for(self, path: Path, timeout: float = 15) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if path.exists() and path.stat().st_size:
                return
            time.sleep(0.05)
        pytest.fail(f"timed out waiting for {path}")


@pytest.fixture
def jh(tmp_path: Path) -> JobHost:
    return JobHost(tmp_path)


def _assert_gone(pid: int, message: str, timeout: float = 10) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    os.kill(pid, 9)
    pytest.fail(message)


def test_two_jobs_have_separate_logs_and_exit_codes(jh: JobHost) -> None:
    first = jh.launch("app", "echo one-out; echo one-err >&2; exit 0")
    time.sleep(1.1)  # distinct mtimes so the newest-first order is observable
    second = jh.launch("other", "echo two-out; exit 7")
    assert first != second

    one = jh.wait_finished(first)
    two = jh.wait_finished(second)
    assert (one["state"], one["exit_code"], one["cancelled"]) == ("succeeded", 0, False)
    assert (two["state"], two["exit_code"]) == ("failed", 7)
    assert one["kind"] == "exec" and one["project"] == "app"
    assert one["command"] == "echo one-out; echo one-err >&2; exit 0"
    assert "one-out" in one["log_tail"] and "one-err" in one["log_tail"]
    assert "two-out" not in one["log_tail"]
    assert "two-out" in two["log_tail"]
    assert (jh.jobs / f"{first}.log").is_file() and (jh.jobs / f"{second}.log").is_file()

    listed = json.loads(jh.host("jobs", "list", "--json").stdout)
    assert [j["job_id"] for j in listed["jobs"]] == [second, first]
    only_app = json.loads(jh.host("jobs", "list", "--json", "--project", "app").stdout)
    assert [j["job_id"] for j in only_app["jobs"]] == [first]

    # The old shared per-project log points at the job's own log.
    legacy = (jh.home / ".local" / "state" / "remo" / "app.log").read_text()
    assert first in legacy and f"{first}.log" in legacy


def test_list_with_no_jobs_is_empty(jh: JobHost) -> None:
    result = jh.host("jobs", "list", "--json")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"protocol_version": 1, "jobs": []}


@pytest.mark.skipif(SETSID is None, reason="setsid not available")
def test_cancel_a_running_host_job(jh: JobHost) -> None:
    job = jh.launch("app", "sleep 60")
    assert jh.status(job)["state"] == "running"

    result = jh.host("jobs", "cancel", "--job", job, "--json", REMO_JOB_CANCEL_GRACE="5")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "protocol_version": 1,
        "job_id": job,
        "cancelled": True,
        "was_running": True,
    }
    payload = jh.wait_finished(job)
    assert payload["state"] == "failed"
    assert payload["cancelled"] is True


@pytest.mark.skipif(SETSID is None, reason="setsid not available")
def test_a_job_ignoring_term_is_killed_after_the_grace_period(jh: JobHost) -> None:
    ready = jh.home / "ready"
    job = jh.launch("app", f"trap '' TERM; echo $$ > {ready}; while :; do sleep 0.2; done")
    jh.wait_for(ready)
    stubborn = int(ready.read_text().strip())

    started = time.time()
    result = jh.host("jobs", "cancel", "--job", job, "--json", REMO_JOB_CANCEL_GRACE="1")
    assert result.returncode == 0, result.stderr
    assert time.time() - started < 30
    _assert_gone(stubborn, "the TERM-ignoring command survived the cancel")
    payload = jh.wait_finished(job)
    assert payload["state"] == "failed" and payload["cancelled"] is True


def test_cancel_a_finished_job_changes_nothing(jh: JobHost) -> None:
    job = jh.launch("app", "true")
    jh.wait_finished(job)
    result = jh.host("jobs", "cancel", "--job", job, "--json")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["was_running"] is False
    payload = jh.status(job)
    assert payload["state"] == "succeeded" and payload["cancelled"] is False


@pytest.mark.parametrize("verb", ["status", "cancel"])
@pytest.mark.parametrize("job_id", ["../escape", "-rf", "no-such-job"])
def test_unknown_or_malformed_job_ids_are_rejected(jh: JobHost, verb: str, job_id: str) -> None:
    result = jh.host("jobs", verb, "--job", job_id, "--json")
    assert result.returncode == 3
    assert result.stdout == ""
    assert "unknown job" in result.stderr


def test_jobs_verbs_require_json(jh: JobHost) -> None:
    assert jh.host("jobs", "list").returncode == 2
    assert jh.host("jobs", "cancel", "--job", "x").returncode == 2


@pytest.mark.skipif(SETSID is None, reason="setsid not available")
def test_prune_keeps_running_jobs_and_drops_old_finished_ones(jh: JobHost) -> None:
    running = jh.launch("app", "sleep 60")
    finished = jh.launch("app", "true")
    jh.wait_finished(finished)
    old = time.time() - 8 * 24 * 3600
    for path in jh.jobs.iterdir():
        os.utime(path, (old, old))

    # A new launch prunes: the finished job's files go, the running one stays
    # however old it is.
    fresh = jh.launch("app", "true")
    remaining = {p.name for p in jh.jobs.iterdir()}
    assert not any(name.startswith(finished) for name in remaining)
    assert f"{running}.json" in remaining and f"{running}.log" in remaining
    assert f"{fresh}.json" in remaining
    jh.host("jobs", "cancel", "--job", running, "--json", REMO_JOB_CANCEL_GRACE="2")


def test_command_with_quotes_and_unicode_is_valid_json(jh: JobHost) -> None:
    command = 'printf "%s\\n" "héllo \\"quoted\\" \\\\ back"'
    job = jh.launch("app", command)
    payload = jh.wait_finished(job)
    assert payload["command"] == command
    assert payload["state"] == "succeeded"


def test_long_command_is_capped_in_the_record(jh: JobHost) -> None:
    command = "true # " + "x" * 400
    job = jh.launch("app", command)
    payload = jh.wait_finished(job)
    assert payload["command"] == command[:200]


class ContainerJobHost(JobHost):
    """A dev container project whose engine runs every exec on the host.

    The ``deacon`` shim drops its own arguments and runs the command it was
    asked to exec, so the in-container half of a job (its PID file, the
    process tree a cancel walks through ``/proc``) runs here for real.
    """

    def __init__(self, root: Path) -> None:
        self.home = root / "home"
        self.bin = self.home / ".local" / "bin"
        self.bin.mkdir(parents=True)
        self.projects = root / "projects"
        self.project = self.projects / "app"
        (self.project / ".devcontainer").mkdir(parents=True)
        (self.project / ".devcontainer" / "devcontainer.json").write_text("{}")
        ctx = {"dev_workspace_dir": str(self.projects), "devcontainer_cli_bin": "deacon"}
        for name, template in (
            ("remo-lib.sh", "remo-lib.sh.j2"),
            ("project-launch", "project-launch.sh.j2"),
            ("remo-host", "remo-host.sh.j2"),
        ):
            path = self.bin / name
            path.write_text(render(template, **ctx))
            path.chmod(0o755)
        self.shims = root / "shims"
        self.shims.mkdir()
        shim = self.shims / "deacon"
        shim.write_text(
            "#!/bin/sh\n"
            'while [ $# -gt 0 ]; do case "$1" in up) exit 0 ;; exec) shift 3; exec "$@" ;; *) shift ;; esac; done\n'
            "exit 0\n"
        )
        shim.chmod(0o755)
        self.jobs = self.home / ".local" / "state" / "remo" / "jobs"

    def env(self, **extra: str) -> dict[str, str]:
        return {"PATH": f"{self.shims}:{PATH}", "HOME": str(self.home), **extra}


@pytest.fixture
def cjh(tmp_path: Path) -> ContainerJobHost:
    return ContainerJobHost(tmp_path)


def test_container_job_records_its_pid_and_exit_code(cjh: ContainerJobHost) -> None:
    job_id = cjh.launch("app", "echo inside; exit 7")
    payload = cjh.wait_finished(job_id)
    assert payload["exit_code"] == 7
    assert "inside" in (cjh.jobs / f"{job_id}.log").read_text()
    meta = json.loads((cjh.jobs / f"{job_id}.json").read_text())
    assert meta["container"] is True
    assert meta["kind"] == "exec"
    assert meta["project_dir"] == str(cjh.project)
    assert Path(f"/tmp/remo-job-{job_id}.pid").exists()
    Path(f"/tmp/remo-job-{job_id}.pid").unlink()


def test_cancel_reaches_the_in_container_process_tree(
    cjh: ContainerJobHost, tmp_path: Path
) -> None:
    marker = tmp_path / "grandchild.pid"
    # `wait` returns 0 when its child is killed, so this job exits 0 on TERM:
    # it must still read as cancelled. Host and "container" share one process
    # table here, so this pins that the whole tree stops, and the in-container
    # walk runs without error; a live dev container is the smoke lane's job.
    job_id = cjh.launch("app", f"sh -c 'echo $$ >{marker}; exec sleep 300' & wait")
    cjh.wait_for(marker)
    grandchild = int(marker.read_text().strip())
    result = cjh.host("jobs", "cancel", "--job", job_id, "--json", REMO_JOB_CANCEL_GRACE="2")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["was_running"] is True
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            os.kill(grandchild, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        os.kill(grandchild, 9)
        pytest.fail("the in-container process survived the cancel")
    payload = cjh.wait_finished(job_id)
    assert payload["cancelled"] is True
    # Whatever exit code the command returned on TERM, `remo jobs` says cancelled.
    assert DetachedJob.from_dict(payload).status == "cancelled"
    Path(f"/tmp/remo-job-{job_id}.pid").unlink(missing_ok=True)


class IsolatedContainerJobHost(ContainerJobHost):
    """Like :class:`ContainerJobHost`, but each exec runs in its own session,
    as a process in a real container does: signalling the host-side exec
    client (and the host worker's process group) does not reach it, and the
    client exits as soon as it is signalled while the process keeps running.
    """

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        (self.shims / "deacon").write_text(
            "#!/bin/sh\n"
            'while [ $# -gt 0 ]; do case "$1" in up) exit 0 ;; '
            'exec) shift 3; exec setsid -f -w "$@" ;; *) shift ;; esac; done\n'
            "exit 0\n"
        )


@pytest.mark.skipif(SETSID is None, reason="setsid not available")
def test_a_container_job_ignoring_term_is_killed_inside_the_container(tmp_path: Path) -> None:
    host = IsolatedContainerJobHost(tmp_path)
    ready = tmp_path / "inner.pid"
    job_id = host.launch("app", f"trap '' TERM; echo $$ > {ready}; while :; do sleep 0.2; done")
    host.wait_for(ready)
    inner = int(ready.read_text().strip())
    try:
        # A grace period longer than the host-side exec client takes to die:
        # escalation must not hinge on the client outliving it.
        result = host.host("jobs", "cancel", "--job", job_id, "--json", REMO_JOB_CANCEL_GRACE="3")
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["was_running"] is True
        _assert_gone(inner, "the in-container command ignoring TERM survived the cancel")
        assert host.wait_finished(job_id)["cancelled"] is True
    finally:
        Path(f"/tmp/remo-job-{job_id}.pid").unlink(missing_ok=True)


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="needs /proc")
def test_a_job_records_its_worker_start_time(jh: JobHost) -> None:
    # Long enough that the worker is still alive when its meta is written
    # (a worker gone by then records no start time and falls back to its pid).
    job = jh.launch("app", "sleep 2")
    meta = json.loads((jh.jobs / f"{job}.json").read_text())
    assert meta["pid_start"].isdigit()
    assert jh.wait_finished(job)["state"] == "succeeded"


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="needs /proc")
def test_a_reused_pid_is_neither_running_nor_signalled(jh: JobHost) -> None:
    """After a reboot a dead job's pid can belong to an unrelated process.

    The job must read as interrupted (not running), be prunable, and a cancel
    must not signal that process or its group.
    """
    stranger = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        job = "exec-20260101000000-deadbeef"
        jh.jobs.mkdir(parents=True, exist_ok=True)
        (jh.jobs / f"{job}.json").write_text(
            json.dumps(
                {
                    "job_id": job,
                    "kind": "exec",
                    "project": "app",
                    "started_at": "2026-01-01T00:00:00+00:00",
                    "pid": stranger.pid,
                    "pid_start": "1",
                    "container": False,
                    "project_dir": str(jh.projects / "app"),
                }
            )
        )
        (jh.jobs / f"{job}.log").write_text("")
        payload = jh.status(job)
        assert payload["state"] == "failed" and payload["exit_code"] is None

        result = jh.host("jobs", "cancel", "--job", job, "--json", REMO_JOB_CANCEL_GRACE="1")
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["was_running"] is False
        assert stranger.poll() is None, "cancel signalled an unrelated process"

        old = time.time() - 8 * 24 * 3600
        for path in jh.jobs.iterdir():
            os.utime(path, (old, old))
        jh.launch("app", "true")
        assert not (jh.jobs / f"{job}.json").exists()
    finally:
        stranger.kill()
        stranger.wait()
