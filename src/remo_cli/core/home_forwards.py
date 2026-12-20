"""Home-owned SSH forwards, one per remote host (spec 042 FR-030..FR-032).

Layer: core, built on ``core/ide.Forward``. The pool owns at most one forward
per registry entry, on a loopback port chosen on first use and kept for the
process's life (so an open project tab keeps its origin and its cookie when the
forward is re-established). It only ever spawns the argv of
``core.ide.forward_argv`` (``ssh -N -L 127.0.0.1:PORT:/door.sock``, BatchMode)
and ends only the forwards it started.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from remo_cli.core import ide as workstation
from remo_cli.core.errors import OperationFailedError, TargetChangedError
from remo_cli.models.host import KnownHost

__all__ = [
    "RESTART_DELAYS_S",
    "ForwardPool",
    "OwnedForward",
]

#: Delays before the three re-establish attempts of a forward that ended (FR-031).
RESTART_DELAYS_S: tuple[float, ...] = (1.0, 3.0, 9.0)

STARTING = "starting"
UP = "up"
RESTARTING = "restarting"
DISCONNECTED = "disconnected"
CLOSED = "closed"


class ForwardLike(Protocol):
    """The part of ``core.ide.Forward`` the pool uses (a fake in tests)."""

    popen: Any

    def start(self) -> None: ...

    def wait_ready(self) -> None: ...

    def close(self) -> None: ...


ForwardFactory = Callable[[list[str], int], ForwardLike]


@dataclass
class OwnedForward:
    """One Home-owned forward (data-model.md OwnedForward)."""

    registry_key: str
    host_name: str
    port: int
    door_socket: str
    host_id: str
    host: KnownHost
    state: str = STARTING
    restarts: int = 0
    projects: set[str] = field(default_factory=set)
    forward: ForwardLike | None = None
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)


class ForwardPool:
    """At most one forward per remote host; restarted on the same port; closed at exit."""

    def __init__(
        self,
        *,
        forward_factory: ForwardFactory | None = None,
        choose_port: Callable[[int | None], int] = workstation.choose_port,
        sleep: Callable[[float], Any] | None = None,
        poll_interval_s: float = 1.0,
        watch: bool = True,
    ) -> None:
        self._factory: ForwardFactory = forward_factory or (
            lambda argv, port: workstation.Forward(argv, port)
        )
        self._choose_port = choose_port
        self._stop = threading.Event()
        self._sleep = sleep or (lambda seconds: self._stop.wait(seconds))
        self._poll_interval = poll_interval_s
        self._forwards: dict[str, OwnedForward] = {}
        self._lock = threading.Lock()
        self._watch = watch
        self._watcher: threading.Thread | None = None

    # ------------------------------------------------------------------ ensure

    def ensure(
        self,
        host: KnownHost,
        *,
        registry_key: str,
        door_socket: str,
        host_id: str,
        project: str | None = None,
    ) -> int:
        """The loopback port that reaches *host*'s door: reuse, restart or create.

        A second call for the same host and socket creates nothing (repeated
        Open and reload, FR-030). A different socket restarts the forward on
        the same port; a different host id closes it and refuses (R10)."""
        with self._lock:
            if self._stop.is_set():
                raise OperationFailedError("Home is shutting down; no new forward was started.")
            of = self._forwards.get(registry_key)
            fresh = of is None
            if of is None:
                of = OwnedForward(
                    registry_key=registry_key,
                    host_name=host.name,
                    port=self._choose_port(None),
                    door_socket=door_socket,
                    host_id=host_id,
                    host=host,
                )
                self._forwards[registry_key] = of
        with of.lock:
            # close_all may have run between the registration above and this
            # point: starting now would spawn an ssh nobody ever closes.
            if self._stop.is_set():
                with self._lock:
                    if self._forwards.get(registry_key) is of:
                        del self._forwards[registry_key]
                raise OperationFailedError("Home is shutting down; no new forward was started.")
            if not fresh and of.host_id != host_id:
                self._drop(of)
                raise TargetChangedError(
                    f"'{host.name}' now reports a different editor front door identity, so Home closed "
                    "its forward. Refresh the list and open the project again."
                )
            if fresh:
                self._start(of)
            elif of.door_socket != door_socket:
                self._close_forward(of)
                of.door_socket = door_socket
                of.host = host
                self._start(of)
            elif of.state in (DISCONNECTED, CLOSED) or self._ended(of):
                self._close_forward(of)
                of.host = host
                self._start(of)
            if project:
                of.projects.add(project)
            self._ensure_watcher()
            return of.port

    @staticmethod
    def _ended(of: OwnedForward) -> bool:
        popen = of.forward.popen if of.forward is not None else None
        return popen is not None and popen.poll() is not None and of.state == UP

    def _start(self, of: OwnedForward) -> None:
        of.state = STARTING
        argv = workstation.forward_argv(of.host, of.port, door_socket=of.door_socket)
        forward = self._factory(argv, of.port)
        try:
            forward.start()
            forward.wait_ready()
        except Exception:
            forward.close()
            if of.forward is None and not of.projects:
                # A forward that never came up leaves nothing behind.
                with self._lock:
                    if self._forwards.get(of.registry_key) is of:
                        del self._forwards[of.registry_key]
            of.state = DISCONNECTED
            raise
        of.forward = forward
        of.state = UP
        of.restarts = 0

    def _drop(self, of: OwnedForward) -> None:
        self._close_forward(of)
        of.state = CLOSED
        with self._lock:
            if self._forwards.get(of.registry_key) is of:
                del self._forwards[of.registry_key]

    @staticmethod
    def _close_forward(of: OwnedForward) -> None:
        if of.forward is not None:
            of.forward.close()
            of.forward = None

    # ----------------------------------------------------------------- watcher

    def _ensure_watcher(self) -> None:
        if not self._watch or self._watcher is not None:
            return
        self._watcher = threading.Thread(
            target=self._watch_loop, name="remo-home-forwards", daemon=True
        )
        self._watcher.start()

    def _watch_loop(self) -> None:
        while not self._stop.wait(self._poll_interval):
            self.check_once()

    def check_once(self) -> None:
        """Re-establish every forward whose ssh ended (the watcher calls this every second)."""
        with self._lock:
            owned = list(self._forwards.values())
        for of in owned:
            if self._stop.is_set():
                return
            with of.lock:
                if of.state == UP and self._ended(of):
                    self._restart(of)

    def _restart(self, of: OwnedForward) -> None:
        """Up to three attempts on the same port, after 1, 3 and 9 seconds (FR-031)."""
        self._close_forward(of)
        of.restarts = 0
        for delay in RESTART_DELAYS_S:
            of.state = RESTARTING
            self._sleep(delay)
            if self._stop.is_set():
                return
            argv = workstation.forward_argv(of.host, of.port, door_socket=of.door_socket)
            forward = self._factory(argv, of.port)
            try:
                forward.start()
                forward.wait_ready()
            except Exception:  # noqa: BLE001 - every failure counts as one attempt
                forward.close()
                of.restarts += 1
                continue
            of.forward = forward
            of.state = UP
            of.restarts = 0
            return
        of.state = DISCONNECTED

    # ---------------------------------------------------------------- reporting

    def snapshot(self) -> dict[str, str]:
        """Registry key -> forward state (``/api/inventory``'s ``forward`` field)."""
        with self._lock:
            return {key: of.state for key, of in self._forwards.items()}

    def close_all(self) -> dict[str, list[str]]:
        """End every forward this pool started and nothing else (FR-032).

        Returns, per host name, the projects whose tabs lose their connection."""
        self._stop.set()
        with self._lock:
            owned = list(self._forwards.values())
            self._forwards.clear()
        summary: dict[str, list[str]] = {}
        for of in owned:
            with of.lock:
                self._close_forward(of)
                of.state = CLOSED
                summary[of.host_name] = sorted(set(summary.get(of.host_name, [])) | of.projects)
        return summary
