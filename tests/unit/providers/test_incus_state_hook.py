"""Incus `state_hook` for `remo home` (spec 042, #378): read-only, never starts anything."""

from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest

import remo_cli.providers.incus as incus
from remo_cli.core.inventory import _startable
from remo_cli.core.ssh import run_state_hook
from remo_cli.models.host import KnownHost

REMOTE = KnownHost("incus", "node1/dev1", "10.0.0.5", "remo", instance_id="admin")
LOCAL = KnownHost("incus", "localhost/dev1", "10.0.0.6", "remo")


class Runs:
    """Records every subprocess.run call and answers with a canned result."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.result: subprocess.CompletedProcess[str] | BaseException = self.listing("Running")

    @staticmethod
    def listing(status: str, name: str = "dev1", rc: int = 0) -> subprocess.CompletedProcess[str]:
        out = json.dumps([{"name": f"{name}-other", "status": "Running"}, {"name": name, "status": status}])
        return subprocess.CompletedProcess([], rc, stdout=out, stderr="")

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((argv, kwargs))
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch) -> Runs:
    fake = Runs()
    monkeypatch.setattr(incus.subprocess, "run", fake)
    return fake


@pytest.mark.parametrize(
    ("status", "expected"),
    [("Running", "running"), ("Stopped", "stopped"), ("Frozen", "unknown"), ("Error", "unknown")],
)
def test_state_mapping(runs: Runs, status: str, expected: str) -> None:
    runs.result = Runs.listing(status)
    assert incus.instance_state(REMOTE) == expected


def test_the_query_is_one_bounded_non_interactive_read(runs: Runs) -> None:
    runs.result = Runs.listing("Stopped")
    assert incus.instance_state(REMOTE) == "stopped"
    assert len(runs.calls) == 1
    argv, kwargs = runs.calls[0]
    assert argv[:5] == ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3"]
    assert argv[5] == "admin@node1"
    assert argv[6] == "incus list dev1 --format=json"
    # Never prompts (no stdin, BatchMode) and never outlives the host's budget.
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert 0 < kwargs["timeout"] <= 5
    # Read-only: no verb that starts, stops or changes a container.
    for verb in ("start", "stop", "restart", "set", "config", "delete", "exec"):
        assert verb not in argv[-1].split()


def test_a_localhost_container_is_asked_locally_without_a_shell(runs: Runs) -> None:
    runs.result = Runs.listing("Stopped")
    assert incus.instance_state(LOCAL) == "stopped"
    argv, kwargs = runs.calls[0]
    assert argv == ["incus", "list", "dev1", "--format=json"]
    assert kwargs["stdin"] is subprocess.DEVNULL and kwargs["timeout"] <= 5


def test_an_empty_host_user_lets_ssh_config_decide(runs: Runs) -> None:
    incus.instance_state(KnownHost("incus", "node1/dev1", "10.0.0.5", "remo"))
    assert runs.calls[0][0][5] == "node1"


@pytest.mark.parametrize(
    "result",
    [
        subprocess.TimeoutExpired(["ssh"], 5),
        FileNotFoundError("incus"),
        OSError("boom"),
        Runs.listing("Stopped", rc=255),
        subprocess.CompletedProcess([], 0, stdout="not json", stderr=""),
        subprocess.CompletedProcess([], 0, stdout='{"name": "dev1"}', stderr=""),
        subprocess.CompletedProcess([], 0, stdout="[]", stderr=""),
        Runs.listing("Stopped", name="dev10"),
    ],
    ids=["timeout", "no-incus", "oserror", "ssh-failed", "not-json", "not-a-list", "absent", "prefix-only"],
)
def test_every_failure_is_unknown(runs: Runs, result: Any) -> None:
    runs.result = result
    assert incus.instance_state(REMOTE) == "unknown"


@pytest.mark.parametrize(
    "host",
    [
        KnownHost("proxmox", "node1/dev1", "h", "remo"),
        KnownHost("incus", "dev1", "h", "remo"),
        KnownHost("incus", "/dev1", "h", "remo"),
        KnownHost("incus", "node1/", "h", "remo"),
    ],
)
def test_a_host_it_cannot_place_is_unknown_without_asking(runs: Runs, host: KnownHost) -> None:
    assert incus.instance_state(host) == "unknown"
    assert runs.calls == []


def test_the_descriptor_declares_the_hook_but_no_start_step() -> None:
    from remo_cli.providers.incus_descriptor import DESCRIPTOR

    assert DESCRIPTOR.connection.state_hook == "remo_cli.providers.incus.instance_state"
    assert DESCRIPTOR.connection.pre_connect_hook is None
    # Stopped is reported, "Start and open" is never offered.
    assert _startable(REMOTE) is False


def test_core_resolves_the_declared_hook(runs: Runs) -> None:
    runs.result = Runs.listing("Stopped")
    assert run_state_hook(REMOTE) == "stopped"
