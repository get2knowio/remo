"""``remo home``'s forward pool (spec 042 FR-030..FR-032), with a fake forward and injected sleep."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from remo_cli.core import home_forwards
from remo_cli.core.errors import OperationFailedError, TargetChangedError
from remo_cli.core.home_forwards import RESTART_DELAYS_S, ForwardPool
from remo_cli.models.host import KnownHost

BOX = KnownHost("ssh", "box", "192.0.2.10", "dev", access_mode="direct")
GPU = KnownHost("ssh", "gpu", "192.0.2.11", "dev", access_mode="direct")
SOCK = "/home/dev/.local/state/remo/ide/door/door.sock"
SOCK2 = "/home/dev/.local/state/remo/ide/door2/door.sock"
HID = "h0123456789"
HID2 = "h9876543210"


class FakePopen:
    def __init__(self) -> None:
        self.exit: int | None = None

    def poll(self) -> int | None:
        return self.exit


class FakeForward:
    created: list[FakeForward] = []
    fail_ready: list[bool] = []

    def __init__(self, argv: list[str], port: int) -> None:
        self.argv = argv
        self.port = port
        self.popen = FakePopen()
        self.started = False
        self.closed = False
        FakeForward.created.append(self)

    def start(self) -> None:
        self.started = True

    def wait_ready(self) -> None:
        if FakeForward.fail_ready and FakeForward.fail_ready.pop(0):
            raise OperationFailedError(
                "The server refused the port forward to the editor's socket."
            )

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def _reset() -> None:
    FakeForward.created = []
    FakeForward.fail_ready = []


def pool(**kw: Any) -> tuple[ForwardPool, list[float], list[int]]:
    slept: list[float] = []
    ports = iter(range(41000, 41100))
    chosen: list[int] = []

    def choose(requested: int | None) -> int:
        port = next(ports)
        chosen.append(port)
        return port

    p = ForwardPool(
        forward_factory=FakeForward,
        choose_port=choose,
        sleep=slept.append,
        watch=False,
        **kw,
    )
    return p, slept, chosen


def ensure(
    p: ForwardPool,
    host: KnownHost = BOX,
    sock: str = SOCK,
    hid: str = HID,
    project: str | None = "api",
) -> int:
    return p.ensure(
        host,
        registry_key=f"{host.type}/{host.name}",
        door_socket=sock,
        host_id=hid,
        project=project,
    )


def test_the_first_ensure_starts_one_forward_on_a_free_loopback_port() -> None:
    p, _, chosen = pool()
    port = ensure(p)
    assert port == chosen[0] == 41000
    [fwd] = FakeForward.created
    assert fwd.started and not fwd.closed and fwd.port == 41000
    assert p.snapshot() == {"ssh/box": "up"}


def test_the_argv_is_the_door_forward_over_ssh_on_loopback_only() -> None:
    p, _, _ = pool()
    ensure(p)
    argv = FakeForward.created[0].argv
    assert argv[0] == "ssh" and "-N" in argv
    assert f"127.0.0.1:41000:{SOCK}" in argv
    assert (
        "BatchMode=yes" in argv
        and "ExitOnForwardFailure=yes" in argv
        and "ControlPath=none" in argv
    )


def test_a_second_ensure_for_the_same_host_and_socket_starts_nothing() -> None:
    p, _, _ = pool()
    assert ensure(p, project="api") == ensure(p, project="other") == ensure(p, project="api")
    assert len(FakeForward.created) == 1


def test_two_hosts_get_two_forwards_on_two_ports() -> None:
    p, _, _ = pool()
    assert ensure(p, BOX) != ensure(p, GPU)
    assert len(FakeForward.created) == 2


def test_a_different_door_socket_restarts_the_forward_on_the_same_port() -> None:
    p, _, _ = pool()
    port = ensure(p, sock=SOCK)
    assert ensure(p, sock=SOCK2) == port
    first, second = FakeForward.created
    assert first.closed and not second.closed and f"127.0.0.1:{port}:{SOCK2}" in second.argv


def test_a_different_host_id_closes_the_forward_and_raises_target_changed() -> None:
    p, _, _ = pool()
    ensure(p, hid=HID)
    with pytest.raises(TargetChangedError):
        ensure(p, hid=HID2)
    assert FakeForward.created[0].closed
    assert p.snapshot() == {}


def test_a_forward_that_exits_is_restarted_on_the_same_port_after_1_3_and_9_seconds() -> None:
    assert RESTART_DELAYS_S == (1.0, 3.0, 9.0)
    p, slept, _ = pool()
    port = ensure(p)
    FakeForward.created[0].popen.exit = 255
    # the first two re-establish attempts fail, the third succeeds
    FakeForward.fail_ready = [True, True, False]
    p.check_once()
    assert slept == [1.0, 3.0, 9.0]
    assert p.snapshot() == {"ssh/box": "up"}
    assert {f.port for f in FakeForward.created} == {port}
    assert len(FakeForward.created) == 4
    assert FakeForward.created[0].closed and not FakeForward.created[-1].closed


def test_a_forward_that_comes_back_at_once_restarts_after_one_second() -> None:
    p, slept, _ = pool()
    ensure(p)
    FakeForward.created[0].popen.exit = 1
    p.check_once()
    assert slept == [1.0] and p.snapshot() == {"ssh/box": "up"}


def test_three_failures_mean_disconnected_and_the_next_ensure_starts_again() -> None:
    p, slept, _ = pool()
    port = ensure(p)
    FakeForward.created[0].popen.exit = 255
    FakeForward.fail_ready = [True, True, True]
    p.check_once()
    assert slept == [1.0, 3.0, 9.0]
    assert p.snapshot() == {"ssh/box": "disconnected"}
    # a disconnected forward is not retried by the watcher, only by the next ensure
    p.check_once()
    assert slept == [1.0, 3.0, 9.0]
    assert ensure(p, project="again") == port
    assert p.snapshot() == {"ssh/box": "up"}
    assert not FakeForward.created[-1].closed


def test_a_healthy_forward_is_left_alone_by_the_watcher() -> None:
    p, slept, _ = pool()
    ensure(p)
    p.check_once()
    assert slept == [] and len(FakeForward.created) == 1


def test_a_forward_that_ended_between_checks_is_restarted_by_ensure() -> None:
    p, _, _ = pool()
    port = ensure(p)
    FakeForward.created[0].popen.exit = 255
    assert ensure(p) == port
    assert len(FakeForward.created) == 2 and FakeForward.created[0].closed


def test_a_forward_that_never_becomes_ready_surfaces_the_refusal_hint_and_leaves_nothing() -> None:
    p, _, _ = pool()
    FakeForward.fail_ready = [True]
    with pytest.raises(OperationFailedError, match="refused the port forward"):
        ensure(p)
    assert FakeForward.created[0].closed
    assert p.snapshot() == {}
    assert ensure(p) == 41001  # a later attempt starts afresh


def test_close_all_closes_only_pool_owned_forwards_and_returns_the_projects_per_host() -> None:
    p, _, _ = pool()
    ensure(p, BOX, project="api")
    ensure(p, BOX, project="web")
    ensure(p, GPU, project="train")
    foreign = subprocess.Popen(["sleep", "30"])
    try:
        summary = p.close_all()
        assert summary == {"box": ["api", "web"], "gpu": ["train"]}
        assert all(f.closed for f in FakeForward.created)
        assert foreign.poll() is None
    finally:
        foreign.kill()
        foreign.wait()
    assert p.snapshot() == {}


def test_close_all_with_no_forwards_is_empty_and_ensure_afterwards_is_refused() -> None:
    p, _, _ = pool()
    assert p.close_all() == {}
    with pytest.raises(OperationFailedError, match="shutting down"):
        ensure(p)
    assert FakeForward.created == []


def test_a_close_all_that_lands_while_an_ensure_registers_leaves_no_ssh_behind() -> None:
    # close_all runs after ensure registered the host but before it started the
    # forward: the ensure must refuse, not spawn an ssh nobody will ever close.
    holder: dict[str, ForwardPool] = {}

    def choose(requested: int | None) -> int:
        holder["pool"]._stop.set()  # close_all's first step, landing mid-ensure
        return 41000

    p = ForwardPool(
        forward_factory=FakeForward, choose_port=choose, sleep=lambda s: None, watch=False
    )
    holder["pool"] = p
    with pytest.raises(OperationFailedError, match="shutting down"):
        ensure(p)
    assert FakeForward.created == []
    assert p.snapshot() == {}
    assert p.close_all() == {}


def test_the_pool_spawns_nothing_but_the_ide_forward_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []
    real = home_forwards.workstation.forward_argv

    def spy(host: KnownHost, port: int, **kw: Any) -> list[str]:
        argv = real(host, port, **kw)
        seen.append(argv)
        return argv

    monkeypatch.setattr(home_forwards.workstation, "forward_argv", spy)
    p, _, _ = pool()
    ensure(p)
    assert [f.argv for f in FakeForward.created] == seen


def test_the_default_factory_builds_a_real_forward_object() -> None:
    p = ForwardPool(watch=False)
    fwd = p._factory(["ssh", "-N"], 4000)
    assert type(fwd).__name__ == "Forward" and fwd.port == 4000  # type: ignore[attr-defined]


def test_the_watcher_thread_restarts_a_dead_forward() -> None:
    import threading

    restarted = threading.Event()
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        restarted.set()

    p = ForwardPool(
        forward_factory=FakeForward, choose_port=lambda _: 41500, sleep=sleep, poll_interval_s=0.01
    )
    ensure(p)
    FakeForward.created[0].popen.exit = 255
    assert restarted.wait(5)
    p.close_all()
    assert slept[0] == 1.0
