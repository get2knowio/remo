"""``remo home`` backend: rows, targets and launch jobs (spec 042).

Layer: providers. Orchestrates ``core/inventory`` (read-only discovery),
``providers/ide`` (the same host-side open as ``remo ide``) and
``core/home_forwards`` (Home-owned forwards). It implements the
``HomeBackend`` protocol of ``core/home_server`` and never prompts: whatever
needs a person's decision is either asked in the page (starting a billable host)
or refused with the CLI command that does it (FR-025).

What Home never does: enable a project, recreate a container, upgrade a host's
tools, enroll a host key, approve a workspace (``providers.ide.enable``,
``open_editor(recreate=True)``, the tools upgrade, ``auto_start_host``).
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from remo_cli.core import ide as workstation
from remo_cli.core import inventory as inv
from remo_cli.core.config import LOCAL_HOST_TYPE
from remo_cli.core.diagnostics import classify_ssh_error
from remo_cli.core.errors import (
    ConsentRequiredError,
    OperationFailedError,
    PreconditionError,
    ProviderError,
    TargetChangedError,
    UnknownTargetError,
)
from remo_cli.core.home_forwards import ForwardPool
from remo_cli.core.home_security import redact
from remo_cli.core.known_hosts import upgrade_command_for
from remo_cli.models.host import KnownHost
from remo_cli.providers import ide as provider

__all__ = [
    "HomeService",
    "LaunchJob",
    "TargetRecord",
    "derive_action",
]

#: Launch workers: a container build can take 30 minutes, so the pool is bounded (R9).
MAX_LAUNCH_WORKERS = 4
#: Final jobs older than this are dropped.
JOB_TTL_S = 600.0
#: How long shutdown waits for in-flight launches.
SHUTDOWN_GRACE_S = 5.0

ASKING = "asking"

EMPTY_HINT = (
    "Nothing to open yet. Set up this machine with `remo local setup`, add a host with "
    "`remo add NAME HOST`, or add a project with `remo projects add HOST PATH`."
)

_WORKSPACE_TRUST_STEP = (
    "Review the project's dev container configuration on the host and approve the workspace "
    "there: see docs/workspace-trust.md"
)


@dataclass(frozen=True)
class TargetRecord:
    """What a row's opaque identifier stands for (data-model.md TargetRecord)."""

    target: str
    registry_key: str
    fingerprint: str
    project: str
    issued_at: float


@dataclass
class LaunchJob:
    """One launch (data-model.md LaunchJob)."""

    id: str
    target: str
    action: str
    state: str = "running"
    stage: str = "resolving"
    error: dict[str, Any] | None = None
    #: The editor's login URL, released once (FR-023); never logged or stored elsewhere.
    url: str | None = None
    address: str | None = None
    finished_at: float | None = None
    _released: bool = field(default=False, repr=False)


class _Refusal(Exception):  # noqa: N818
    """A launch that stops without changing anything, with the step that unblocks it."""

    def __init__(
        self, kind: str, message: str, next_step: str | None, *, state: str = "refused"
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.next_step = next_step
        self.state = state


def _read_registry() -> tuple[list[KnownHost], int]:
    from remo_cli.core.registry import RegistryError, read_registry

    try:
        view = read_registry(readonly=True)
    except (RegistryError, OSError) as exc:
        # An unreadable, newer or busy registry is a typed failure with the registry's own message.
        raise OperationFailedError(str(exc)) from exc
    return list(view.hosts), view.unknown_entries


def _fingerprint(host: KnownHost) -> str:
    from remo_cli.core.registry import canonical_entry

    return hashlib.sha256(canonical_entry(host).encode("utf-8")).hexdigest()


def _is_local(host: KnownHost | inv.InventoryHost) -> bool:
    return host.type == LOCAL_HOST_TYPE


def _host_upgrade_step(host: KnownHost) -> str:
    return "remo local setup" if _is_local(host) else upgrade_command_for(host)


def start_next_step(host: KnownHost) -> str | None:
    """The CLI step that starts a stopped host: ``remo TYPE start NAME`` when the
    provider declares such a command, else ``remo shell NAME`` when its
    pre-connect step starts it, else ``None``: the provider reports a stopped
    host (``state_hook``) but remo has no step that starts one (#378). Home
    itself never runs any of these without the person's consent."""
    from remo_cli.core.provider_registry import get_descriptor, is_provider_type

    if is_provider_type(host.type):
        descriptor = get_descriptor(host.type)
        if any(
            spec.name == "start" for spec in (*descriptor.extra_commands, *descriptor.host_commands)
        ):
            return f"remo {host.type} start {host.name}"
        if not descriptor.connection.pre_connect_hook:
            return None
    return f"remo shell {host.name}"


def _cost_notice(host: KnownHost) -> str:
    from remo_cli.core.provider_registry import get_descriptor, is_provider_type

    if not is_provider_type(host.type):
        return ""
    return get_descriptor(host.type).cost_notice or ""


def _ide_value(host: inv.InventoryHost, project: inv.InventoryProject) -> str:
    """The IDE column (data-model.md HomeRow.ide)."""
    if host.ide == inv.IDE_UNAVAILABLE:
        return "needs-upgrade"
    if project.container == "none":
        return "unsupported"
    if project.ide_enabled is True:
        return "enabled"
    if project.ide_enabled is False:
        return "disabled"
    return "unknown"


def derive_action(
    host: inv.InventoryHost, project: inv.InventoryProject, known: KnownHost
) -> tuple[str, str | None, str | None]:
    """``(action, reason, next_step)`` of one row, in the order of data-model.md."""
    ide = _ide_value(host, project)
    name = host.name
    if host.state == inv.STOPPED and host.startable:
        return "start-and-open", None, None
    if host.state == inv.STOPPED:
        step = start_next_step(known)
        if step is None:
            return (
                "blocked",
                "The instance is stopped, and remo has no command that starts this kind "
                "of host. Start it with the provider's own tools, then refresh.",
                None,
            )
        return "blocked", "The instance is stopped.", step
    if host.state in (inv.UNREACHABLE, inv.NOT_PROBED):
        why = host.error or "The host was not asked."
        return "blocked", f"The host is not reachable ({why}).", f"remo doctor {name}"
    if host.state == inv.NEEDS_UPGRADE or ide == "needs-upgrade":
        return (
            "blocked",
            "The host's tools are too old for the browser editor.",
            _host_upgrade_step(known),
        )
    if ide == "unsupported":
        return (
            "blocked",
            "The project has no dev container, and the browser editor opens projects through one.",
            f"add a .devcontainer/ to '{project.name}' on '{name}', then run: remo ide {name} -p {project.name}",
        )
    if ide == "disabled":
        return (
            "blocked",
            "The browser editor is not enabled for this project.",
            f"remo ide {name} -p {project.name}",
        )
    if project.container in ("stopped", "absent"):
        return "start-and-open", None, None
    return "open", None, None


class HomeService:
    """The ``HomeBackend`` of ``remo home``: discovery, rows, launch jobs."""

    def __init__(
        self,
        *,
        timeout: float = inv.DEFAULT_TIMEOUT_S,
        forwards: ForwardPool | None = None,
        collect: Callable[..., inv.Inventory] = inv.collect_inventory,
        read_hosts: Callable[[], tuple[list[KnownHost], int]] = _read_registry,
        warn: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._timeout = timeout
        self.forwards = forwards if forwards is not None else ForwardPool()
        self._collect = collect
        self._read_hosts = read_hosts
        self._warn = warn
        self._clock = clock
        self._lock = threading.RLock()
        # discovery
        self._thread: threading.Thread | None = None
        self._discovering = False
        self._order: list[str] = []
        self._known: dict[str, KnownHost] = {}
        self._results: dict[str, inv.InventoryHost] = {}
        self._unlisted = 0
        self._generated_at = inv.utc_now()
        # targets and jobs
        self._targets: dict[str, TargetRecord] = {}
        self._slots: dict[tuple[str, str], str] = {}
        self._jobs: dict[str, LaunchJob] = {}
        self._slots_sem = threading.Semaphore(MAX_LAUNCH_WORKERS)
        self._closing = False

    # ------------------------------------------------------------------ discovery

    def refresh(self) -> bool:
        """Start a read-only discovery, or join the one that runs (FR-012, SC-002)."""
        with self._lock:
            if self._closing:
                return False
            if self._thread is not None and self._thread.is_alive():
                return True
            hosts, unlisted = self._read_hosts()
            self._order = [inv.cache_key(h) for h in hosts]
            self._known = {inv.cache_key(h): h for h in hosts}
            self._unlisted = unlisted
            self._discovering = True
            self._thread = threading.Thread(
                target=self._discover,
                args=(hosts, unlisted),
                name="remo-home-discovery",
                daemon=True,
            )
            self._thread.start()
            return True

    def _discover(self, hosts: list[KnownHost], unlisted: int) -> None:
        try:
            self._collect(
                hosts,
                timeout=self._timeout,
                warn=self._warn,
                unlisted_entries=unlisted,
                on_host=self._on_host,
            )
        except Exception as exc:  # noqa: BLE001 - a failed run leaves the rows it has
            if self._warn is not None:
                self._warn(f"Discovery ended early: {redact(str(exc))}")
        finally:
            with self._lock:
                for key in [k for k in self._results if k not in self._known]:
                    del self._results[key]
                self._generated_at = inv.utc_now()
                self._discovering = False

    def _on_host(self, host: inv.InventoryHost) -> None:
        with self._lock:
            self._results[f"{host.type}/{host.name}"] = host

    def wait_for_discovery(self, timeout: float | None = None) -> bool:
        """Block until the running discovery ends (tests and shutdown); whether it ended."""
        thread = self._thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    # ----------------------------------------------------------------------- rows

    def _target_for(self, key: str, known: KnownHost, project: str) -> str:
        fingerprint = _fingerprint(known)
        existing = self._slots.get((key, project))
        if existing is not None and self._targets[existing].fingerprint == fingerprint:
            return existing
        target = "t_" + secrets.token_urlsafe(16)
        self._targets[target] = TargetRecord(target, key, fingerprint, project, self._clock())
        self._slots[(key, project)] = target
        return target

    def inventory(self) -> dict[str, Any]:
        """The ``GET /api/inventory`` body (contracts/home-http.md)."""
        forward = self.forwards.snapshot()
        with self._lock:
            hosts: list[dict[str, Any]] = []
            rows: list[dict[str, Any]] = []
            for key in self._order:
                known = self._known[key]
                result = self._results.get(key)
                local = _is_local(known)
                if result is None:
                    hosts.append(
                        {
                            "name": known.name,
                            "context": "local" if local else "remote",
                            "state": ASKING,
                            "billable": False,
                            "observed_at": None,
                            "error": None,
                            "next_step": None,
                            "forward": forward.get(key, "none"),
                        }
                    )
                    continue
                step = result.remedy
                if result.state == inv.STOPPED:
                    step = None if result.startable else start_next_step(known)
                hosts.append(
                    {
                        "name": result.name,
                        "context": "local" if local else "remote",
                        "state": result.state,
                        "billable": result.billable,
                        "observed_at": result.observed_at,
                        "error": redact(result.error) if result.error else None,
                        "next_step": step,
                        "forward": forward.get(key, "none"),
                    }
                )
                for project in result.projects:
                    action, reason, next_step = derive_action(result, project, known)
                    rows.append(
                        {
                            "target": self._target_for(key, known, project.name),
                            "project": project.name,
                            "host": result.name,
                            "context": "local" if local else "remote",
                            "host_state": result.state,
                            "billable": result.billable,
                            "ide": _ide_value(result, project),
                            "container": project.container,
                            "terminals": project.terminals,
                            "freshness": "live" if project.freshness == inv.LIVE else "stale",
                            "observed_at": project.observed_at,
                            "action": action,
                            "reason": redact(reason) if reason else None,
                            "next_step": next_step,
                        }
                    )
            # FR-016: no hosts, or no projects on any host that answered.
            empty = EMPTY_HINT if not self._discovering and not rows else None
            return {
                "generated_at": self._generated_at,
                "discovering": self._discovering,
                "hosts": hosts,
                "rows": rows,
                "unlisted_entries": self._unlisted,
                "empty_hint": empty,
            }

    # --------------------------------------------------------------------- launch

    def _record(self, target: str) -> TargetRecord:
        with self._lock:
            record = self._targets.get(target)
        if record is None:
            raise UnknownTargetError(
                "Home did not issue that target in this run. Refresh the list and try again."
            )
        return record

    def _resolve(self, record: TargetRecord) -> KnownHost:
        """Re-read the registry; the entry must still exist and be the one the row showed (R10)."""
        hosts, _ = self._read_hosts()
        for host in hosts:
            if inv.cache_key(host) == record.registry_key:
                if _fingerprint(host) != record.fingerprint:
                    raise TargetChangedError(
                        f"The host entry '{host.name}' changed since this list was made. "
                        "Refresh the list and try again."
                    )
                return host
        raise TargetChangedError(
            "That host is no longer registered. Refresh the list and try again."
        )

    def launch(self, target: str, action: str, confirm_start: bool) -> str:
        """Start or join a launch job; its id (FR-020, FR-021, FR-024)."""
        record = self._record(target)
        with self._lock:
            joined = self._running_job(target)
        if joined is not None:
            return joined
        known = self._resolve(record)
        with self._lock:
            result = self._results.get(record.registry_key)
        stopped = result is not None and result.state == inv.STOPPED
        if action == "start-and-open" and stopped and result is not None and result.startable:
            notice = _cost_notice(known)
            if (result.billable or notice) and not confirm_start:
                raise ConsentRequiredError(
                    f"Starting '{known.name}' can cost money. Confirm in the page to start it; "
                    "nothing was started.",
                    cost_notice=notice,
                )
        job = LaunchJob(id="l_" + secrets.token_urlsafe(16), target=target, action=action)
        with self._lock:
            if self._closing:
                raise OperationFailedError("Home is shutting down.")
            # Checked again under the same lock as the insert: two clicks that both
            # passed the first check must still share one job (one open, one secret).
            running = self._running_job(target)
            if running is not None:
                return running
            self._purge()
            self._jobs[job.id] = job
        threading.Thread(
            target=self._work,
            args=(job, record, known, stopped),
            name=f"remo-home-launch-{job.id[:6]}",
            daemon=True,
        ).start()
        return job.id

    def _running_job(self, target: str) -> str | None:
        """The id of *target*'s running job, if any (caller holds ``_lock``)."""
        for job in self._jobs.values():
            if job.target == target and job.state == "running":
                return job.id
        return None

    def _purge(self) -> None:
        now = self._clock()
        for jid in [
            j.id
            for j in self._jobs.values()
            if j.finished_at is not None and now - j.finished_at > JOB_TTL_S
        ]:
            del self._jobs[jid]

    def _stage(self, job: LaunchJob, stage: str) -> None:
        with self._lock:
            job.stage = stage

    def launch_status(self, launch_id: str) -> dict[str, Any] | None:
        """The ``GET /api/launch/<id>`` body; the login URL is released exactly once."""
        with self._lock:
            self._purge()
            job = self._jobs.get(launch_id)
            if job is None:
                return None
            url = None
            if job.state == "ready" and not job._released:
                url = job.url
                job._released = True
                job.url = None
            return {
                "launch": job.id,
                "state": job.state,
                "stage": job.stage,
                "address": job.address,
                "url": url,
                "error": job.error,
            }

    def _finish(self, job: LaunchJob, state: str, error: dict[str, Any] | None = None) -> None:
        with self._lock:
            job.state = state
            job.error = error
            job.finished_at = self._clock()

    # -------------------------------------------------------------------- worker

    def _work(self, job: LaunchJob, record: TargetRecord, known: KnownHost, stopped: bool) -> None:
        self._slots_sem.acquire()
        try:
            self._launch_job(job, record, known, stopped)
        except _Refusal as r:
            self._finish(
                job,
                r.state,
                {"kind": r.kind, "message": redact(r.message), "next_step": r.next_step},
            )
        except ProviderError as exc:
            self._finish(job, *self._classify(exc, known, record.project))
        except Exception as exc:  # noqa: BLE001 - never a traceback in the page (FR-026)
            self._finish(
                job,
                "failed",
                {
                    "kind": "failed",
                    "message": redact(
                        f"Opening '{record.project}' failed unexpectedly ({type(exc).__name__})."
                    ),
                    "next_step": f"Try again; if it persists run: remo doctor {known.name}",
                },
            )
        finally:
            self._slots_sem.release()

    def _launch_job(
        self, job: LaunchJob, record: TargetRecord, known: KnownHost, stopped: bool
    ) -> None:
        project = record.project
        name = known.name
        host = known
        local = _is_local(known)
        with self._lock:
            result = self._results.get(record.registry_key)
        startable = result is not None and result.startable

        if stopped:
            if not startable:
                raise _Refusal(
                    "blocked",
                    f"'{name}' is stopped and Home cannot start this kind of host.",
                    start_next_step(known),
                )
            if job.action != "start-and-open":
                raise _Refusal(
                    "blocked",
                    f"'{name}' is stopped. Use \"Start and open\" to start it.",
                    start_next_step(known),
                )
            self._stage(job, "starting-host")
            from remo_cli.core.ssh import run_pre_connect_hook

            host = run_pre_connect_hook(known)
            self._after_host_start()

        self._stage(job, "checking")
        reason = provider.ide_unavailable_reason(host)
        if reason is not None:
            raise _Refusal(
                "blocked",
                f"'{name}' cannot run the browser editor: {reason}.",
                _host_upgrade_step(known),
            )
        try:
            st = provider.status(host, project)
        except provider.ProjectNotFound as exc:
            raise TargetChangedError(
                f"'{project}' is no longer on '{name}' ({redact(str(exc))}). Refresh the list."
            ) from exc
        blocker = provider.open_blocker(host, st)
        if blocker is not None:
            raise _Refusal("blocked", blocker.message, blocker.next_step)

        door = f"tcp:{provider.local_door_port(host, None, st.door_port)}" if local else "unix"
        self._stage(job, "opening")
        try:
            opened = provider.open_editor(host, project, door=door, mint=True, recreate=False)
        except provider.NeedsRecreate as exc:
            raise _Refusal(
                "blocked",
                f"'{project}' has a dev container made before the browser editor existed; it must be "
                f"recreated, and Home never recreates a container ({redact(str(exc))}).",
                f"remo ide {name} -p {project}",
            ) from exc
        if opened.secret is None:
            raise OperationFailedError("the host returned no editor login secret")

        if local:
            if opened.door_port is None:
                raise OperationFailedError("the host returned no door port")
            port = opened.door_port
        else:
            if opened.door_socket is None:
                raise OperationFailedError("the host returned no door socket")
            self._stage(job, "forwarding")
            port = self.forwards.ensure(
                host,
                registry_key=record.registry_key,
                door_socket=opened.door_socket,
                host_id=opened.host_id,
                project=project,
            )
        address = workstation.origin(opened.label, opened.host_id, port)
        with self._lock:
            job.address = address
            job.url = workstation.login_url(address, opened.secret)
            job.stage = "forwarding" if not local else "opening"
            job.state = "ready"
            job.finished_at = self._clock()

    def _after_host_start(self) -> None:
        """The host was just started: re-run the read-only discovery so the rows catch up."""
        try:
            threading.Timer(0, self._refresh_quietly).start()
        except RuntimeError:
            pass

    def _refresh_quietly(self) -> None:
        try:
            self.refresh()
        except ProviderError as exc:
            if self._warn is not None:
                self._warn(f"Could not refresh after starting the host: {redact(str(exc))}")

    def _classify(
        self, exc: ProviderError, known: KnownHost, project: str
    ) -> tuple[str, dict[str, Any]]:
        """Job state and error object for a typed error (FR-026)."""
        name = known.name
        message = redact(str(exc))
        refresh_step = "Refresh the list."
        if isinstance(exc, UnknownTargetError):
            return "refused", {
                "kind": "unknown-target",
                "message": message,
                "next_step": refresh_step,
            }
        if isinstance(exc, TargetChangedError):
            return "refused", {
                "kind": "target-changed",
                "message": message,
                "next_step": refresh_step,
            }
        if isinstance(exc, ConsentRequiredError):
            return "refused", {
                "kind": "consent-required",
                "message": message,
                "next_step": "Confirm the start in the page.",
            }
        if isinstance(exc, PreconditionError):
            return "refused", {
                "kind": "blocked",
                "message": message,
                "next_step": getattr(exc, "next_step", None) or f"remo ide {name} -p {project}",
            }
        low = str(exc).lower()
        if "untrusted" in low and "workspace-trust" in low:
            return "refused", {
                "kind": "blocked",
                "message": message,
                "next_step": _WORKSPACE_TRUST_STEP,
            }
        summary, remedy = classify_ssh_error(str(exc))
        if summary != "the host could not be reached":
            if "host key" in low or "identification has changed" in low:
                step = f"remo shell {name}"
            else:
                step = f"{remedy[0].upper()}{remedy[1:]}, or run: remo doctor {name}"
            return "refused", {
                "kind": "blocked",
                "message": redact(f"'{name}' cannot be reached: {summary}."),
                "next_step": step,
            }
        return "failed", {
            "kind": "failed",
            "message": message,
            "next_step": f"Try again; if it persists run: remo doctor {name}",
        }

    # ------------------------------------------------------------------- shutdown

    def shutdown(self, *, grace_s: float = SHUTDOWN_GRACE_S) -> dict[str, list[str]]:
        """Stop discovery and launches, close Home's forwards (only), and report them.

        In-flight host calls are let finish on the host and waited for at most
        *grace_s*; Home never stops an editor, door, container or terminal (FR-032)."""
        with self._lock:
            self._closing = True
        deadline = self._clock() + grace_s
        while self._clock() < deadline:
            with self._lock:
                busy = any(j.state == "running" for j in self._jobs.values())
            if not busy:
                break
            time.sleep(0.05)
        return self.forwards.close_all()
