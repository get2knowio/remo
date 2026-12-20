"""Proxmox `state_hook` for `remo home` (spec 042, #378): read-only, never starts anything."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

import remo_cli.providers.proxmox as proxmox
from remo_cli.core.inventory import _startable
from remo_cli.core.ssh import run_state_hook
from remo_cli.models.host import KnownHost

REMOTE = KnownHost("proxmox", "pve1/dev1", "10.0.0.5", "remo", instance_id="101", region="root")
LOCAL = KnownHost("proxmox", "localhost/dev1", "10.0.0.6", "remo", instance_id="102")


def status(text: str, rc: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], rc, stdout=text, stderr="")


class Runs:
    """Records every subprocess.run call and answers with a canned result."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.result: subprocess.CompletedProcess[str] | BaseException = status("status: running\n")

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((argv, kwargs))
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch) -> Runs:
    fake = Runs()
    monkeypatch.setattr(proxmox.subprocess, "run", fake)
    return fake


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("status: running\n", "running"),
        ("status: stopped\n", "stopped"),
        ("status: paused\n", "unknown"),
        ("", "unknown"),
        ("status: stopped extra\n", "unknown"),
        ("something else\n", "unknown"),
    ],
)
def test_state_mapping(runs: Runs, text: str, expected: str) -> None:
    runs.result = status(text)
    assert proxmox.instance_state(REMOTE) == expected


def test_the_query_is_one_bounded_non_interactive_read(runs: Runs) -> None:
    runs.result = status("status: stopped\n")
    assert proxmox.instance_state(REMOTE) == "stopped"
    assert len(runs.calls) == 1
    argv, kwargs = runs.calls[0]
    assert argv == [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", "root@pve1", "pct status 101"
    ]
    # Never prompts (no stdin, BatchMode) and never outlives the host's budget.
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert 0 < kwargs["timeout"] <= 5


def test_a_localhost_node_is_asked_locally_without_a_shell(runs: Runs) -> None:
    runs.result = status("status: stopped\n")
    assert proxmox.instance_state(LOCAL) == "stopped"
    argv, kwargs = runs.calls[0]
    assert argv == ["pct", "status", "102"]
    assert kwargs["stdin"] is subprocess.DEVNULL and kwargs["timeout"] <= 5


def test_an_empty_host_user_lets_ssh_config_decide(runs: Runs) -> None:
    proxmox.instance_state(KnownHost("proxmox", "pve1/dev1", "h", "remo", instance_id="101"))
    assert runs.calls[0][0][5] == "pve1"


@pytest.mark.parametrize(
    "result",
    [
        subprocess.TimeoutExpired(["ssh"], 5),
        FileNotFoundError("pct"),
        OSError("boom"),
        status("status: stopped\n", rc=255),
    ],
    ids=["timeout", "no-pct", "oserror", "ssh-failed"],
)
def test_every_failure_is_unknown(runs: Runs, result: Any) -> None:
    runs.result = result
    assert proxmox.instance_state(REMOTE) == "unknown"


@pytest.mark.parametrize(
    "host",
    [
        KnownHost("incus", "pve1/dev1", "h", "remo", instance_id="101"),
        KnownHost("proxmox", "dev1", "h", "remo", instance_id="101"),
        KnownHost("proxmox", "/dev1", "h", "remo", instance_id="101"),
        KnownHost("proxmox", "pve1/dev1", "h", "remo"),
        KnownHost("proxmox", "pve1/dev1", "h", "remo", instance_id="101; pct start 101"),
    ],
    ids=["other-type", "no-node", "empty-node", "no-vmid", "non-numeric-vmid"],
)
def test_a_host_it_cannot_place_is_unknown_without_asking(runs: Runs, host: KnownHost) -> None:
    assert proxmox.instance_state(host) == "unknown"
    assert runs.calls == []


def test_the_descriptor_declares_the_hook_but_no_start_step() -> None:
    from remo_cli.providers.proxmox_descriptor import DESCRIPTOR

    assert DESCRIPTOR.connection.state_hook == "remo_cli.providers.proxmox.instance_state"
    assert DESCRIPTOR.connection.pre_connect_hook is None
    # Stopped is reported, "Start and open" is never offered.
    assert _startable(REMOTE) is False


def test_core_resolves_the_declared_hook(runs: Runs) -> None:
    runs.result = status("status: stopped\n")
    assert run_state_hook(REMOTE) == "stopped"
