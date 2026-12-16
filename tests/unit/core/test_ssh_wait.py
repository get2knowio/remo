"""``wait_for_tcp_port`` (spec 036, FR-020, #10).

A provider that starts a stopped host waits for sshd before the first SSH
attempt. The helper is provider-neutral and fully injectable, so these tests
run on a fake clock with no sockets.
"""

from __future__ import annotations

import pytest

from remo_cli.core.ssh import wait_for_tcp_port


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        assert seconds >= 0
        self.sleeps.append(seconds)
        self.now += seconds


class FakeSocket:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeConnect:
    """Fails *failures* times (advancing the clock by *cost* each), then connects."""

    def __init__(self, clock: FakeClock, failures: int, cost: float = 0.0) -> None:
        self.clock = clock
        self.failures = failures
        self.cost = cost
        self.calls: list[tuple[tuple[str, int], float]] = []
        self.sockets: list[FakeSocket] = []

    def __call__(self, address: tuple[str, int], timeout: float) -> FakeSocket:
        self.calls.append((address, timeout))
        self.clock.now += self.cost
        if len(self.calls) <= self.failures:
            raise ConnectionRefusedError("refused")
        sock = FakeSocket()
        self.sockets.append(sock)
        return sock


def _wait(clock: FakeClock, connect: FakeConnect, **kwargs) -> bool:
    return wait_for_tcp_port(
        "203.0.113.7",
        22,
        kwargs.pop("timeout", 120.0),
        connect=connect,
        sleep=clock.sleep,
        clock=clock,
        **kwargs,
    )


def test_ready_on_first_try_never_sleeps_and_closes_the_socket():
    clock = FakeClock()
    connect = FakeConnect(clock, failures=0)
    assert _wait(clock, connect) is True
    assert clock.sleeps == []
    assert connect.calls[0][0] == ("203.0.113.7", 22)
    assert connect.sockets[0].closed


def test_ready_after_refusals_retries_on_the_interval():
    clock = FakeClock()
    connect = FakeConnect(clock, failures=3)
    assert _wait(clock, connect, interval=2.0) is True
    assert clock.sleeps == [2.0, 2.0, 2.0]
    assert len(connect.calls) == 4
    assert connect.sockets[-1].closed


@pytest.mark.parametrize("error", [TimeoutError("t"), OSError("no route to host")])
def test_any_oserror_is_retried(error):
    clock = FakeClock()
    attempts: list[int] = []

    def connect(address, timeout):
        attempts.append(1)
        if len(attempts) == 1:
            raise error
        return FakeSocket()

    assert wait_for_tcp_port("h", 22, 10.0, connect=connect, sleep=clock.sleep, clock=clock)
    assert len(attempts) == 2


def test_times_out_and_returns_false():
    clock = FakeClock()
    connect = FakeConnect(clock, failures=10_000)
    start = clock.now
    assert _wait(clock, connect, timeout=7.0, interval=2.0) is False
    assert clock.now - start == pytest.approx(7.0)


def test_never_sleeps_past_the_deadline():
    clock = FakeClock()
    # Each connect attempt itself burns 1.5 s, as a slow SYN timeout would.
    connect = FakeConnect(clock, failures=10_000, cost=1.5)
    start = clock.now
    assert _wait(clock, connect, timeout=5.0, interval=2.0) is False
    assert clock.now - start <= 5.0 + 1.5  # at most one in-flight connect past it
    total_sleep = sum(clock.sleeps)
    assert total_sleep <= 5.0
    for timeout in (t for _, t in connect.calls):
        assert timeout <= 2.0


def test_zero_timeout_tries_once():
    clock = FakeClock()
    connect = FakeConnect(clock, failures=10_000)
    assert _wait(clock, connect, timeout=0.0) is False
    assert len(connect.calls) == 1
    assert clock.sleeps == []
