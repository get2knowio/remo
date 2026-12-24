"""Concurrent per-instance session discovery.

Reads the registry via the read-only accessor
(:func:`~remo_cli.core.registry.read_registry`, ``readonly=True``), runs
`remo-host capabilities`/`sessions list` against every registered instance
concurrently (bounded by `WebSettings.discovery_concurrency`, each call
bounded by `WebSettings.discovery_timeout_s`), and maintains an in-memory TTL
cache of the resulting `DiscoverySnapshot` per instance plus a flattened
`SessionTarget` index (see data-model.md and R1/R10).

`remo_host_client`'s functions are synchronous (`subprocess.run`-based); this
module runs them in the default thread-pool executor via
`loop.run_in_executor` rather than rewriting that client as async (FR-005).

Host-failure isolation (FR-006/US1 scenario 2): a single instance's failure
is caught and mapped to a typed, non-``ok`` `DiscoverySnapshot` — it never
prevents other instances' results from being produced.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import logging
import time
from collections.abc import Callable
from datetime import datetime, timezone

from remo_cli.core.config import ADDED_HOST_TYPE
from remo_cli.core.config import LOCAL_HOST_TYPE
from remo_cli.core.known_hosts import upgrade_command_for
from remo_cli.core.registry import RegistryError, read_registry
from remo_cli.core.remo_host_client import (
    IncompatibleProtocolError,
    MalformedResponseError,
    PayloadTooLargeError,
    ProjectEntry,
    RemoHostCommandError,
    RemoteCapability,
    SshTransportError,
    get_capabilities,
    list_sessions,
)
from remo_cli.core.ssh import build_ssh_base_cmd
from remo_cli.models.discovery import DiscoverySnapshot, InstanceStatus, TypedError
from remo_cli.models.host import KnownHost
from remo_cli.models.session_target import SessionTarget, derive_session_target_id
from remo_cli.web.config import WebSettings

__all__ = [
    "DiscoveryService",
    "build_service_ssh_prefix",
    "configure_remediation",
    "derive_instance_id",
]

logger = logging.getLogger("remo_cli.web.discovery")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def derive_instance_id(host: KnownHost) -> str:
    """Derive a stable, opaque public ID for a `(type, name)` instance.

    Mirrors `models.session_target.derive_session_target_id`'s approach (a
    plain SHA-256 digest is sufficient — opacity, not secrecy, is the
    requirement here; real authorization happens via the discovery cache
    lookup, not via guessing resistance of the id itself).
    """
    stable = f"{host.type}\x1f{host.name}".encode()
    return hashlib.sha256(stable).hexdigest()[:32]


# ---------------------------------------------------------------------------
# Read-only registry access (R10)
# ---------------------------------------------------------------------------


def _read_registry_hosts_readonly() -> list[KnownHost]:
    """Read the registry via the read-only accessor (no side effects).

    Delegates to `core.registry.read_registry(readonly=True)`, which reads
    `registry.json` if present, else the legacy `known_hosts` file in place,
    with no ``mkdir``/write/lock side effects — safe against a
    read-only-mounted registry (R10). Per-entry problems come back as
    `RegistryView.warnings` (logged, never raised); structural problems
    (`RegistryReadError`, `RegistryNewerVersionError`) are caught here and
    degrade to "no known hosts", the same resilience the old
    line-parsing implementation had for a missing/unreadable file —
    discovery must never crash the whole service over one bad registry.

    Also catches a plain `OSError`: `Path.exists()`/`read_text()` (used
    internally by the accessor) raise on EACCES rather than swallowing it
    (only ENOENT-ish errors are swallowed), so an entirely untraversable
    `REMO_HOME` -- e.g. bind-mounted from a host directory this uid cannot
    traverse -- surfaces as a raw `OSError`, not a `RegistryError` subclass.
    """
    try:
        view = read_registry(readonly=True)
    except (RegistryError, OSError) as exc:
        logger.warning("registry read failed, degrading to empty host list: %s", exc)
        return []

    for warning in view.warnings:
        logger.warning("registry: %s", warning)
    # The local host is the workstation itself, never reachable from a service
    # (spec 029 FR-004a): a mount-configured service on a workstation must not
    # SSH to `localhost` for it.
    return [h for h in view.hosts if h.type != LOCAL_HOST_TYPE]


# ---------------------------------------------------------------------------
# Per-instance discovery
# ---------------------------------------------------------------------------


def build_service_ssh_prefix(host: KnownHost, settings: WebSettings) -> list[str]:
    """The SSH argv prefix this *service* uses to run ``remo-host`` on *host*.

    One construction shared by discovery and every other web-service call
    path (host stats, project maintenance) so the identity/known-hosts
    resolution can never diverge between them. Adopted mode uses the
    service's own key (R6). Other modes fall back to the mounted ``~/.ssh``
    — and to a registry identity only when that path actually resolves here;
    see :meth:`WebSettings.ssh_identity_for`.
    """
    return build_ssh_base_cmd(
        host,
        control_dir=settings.ssh_control_dir,
        identity_file=settings.ssh_identity_for(host),
        # The service must not inherit a WORKSTATION key path from the
        # registry; ssh_identity_for() decides, and only when usable here.
        use_registry_identity=False,
        known_hosts_file=settings.ssh_known_hosts_file,
    )


def _discover_one_sync(
    host: KnownHost, settings: WebSettings
) -> tuple[RemoteCapability, list[ProjectEntry]]:
    """Blocking discovery of one instance; run in a worker thread."""
    ssh_argv_prefix = build_service_ssh_prefix(host, settings)
    capability = get_capabilities(ssh_argv_prefix, timeout=settings.discovery_timeout_s)
    entries = list_sessions(ssh_argv_prefix, timeout=settings.discovery_timeout_s)
    return capability, entries


#: Exactly the failure statuses eligible for retention (spec FR-001/FR-005,
#: Assumptions: "new statuses added later default to non-retryable unless
#: classified otherwise").
#:
#: This is the ONE source of truth for "retryable" in discovery (#203): the
#: retention merge keys off it, and every probe failure's
#: `TypedError.retryable` is derived from it by `_failure_snapshot` rather
#: than spelled at each classification site, so the console's error payload
#: can never tell the user a failure is retryable while retention treats it
#: as deterministic (or the reverse).
_RETRYABLE_STATUSES = frozenset({InstanceStatus.TIMEOUT, InstanceStatus.UNREACHABLE})


def _snapshot(
    instance_id: str,
    host: KnownHost,
    status: InstanceStatus,
    *,
    capability: RemoteCapability | None = None,
    targets: list[SessionTarget] | None = None,
    error: TypedError | None = None,
) -> DiscoverySnapshot:
    return DiscoverySnapshot(
        instance_id=instance_id,
        instance_type=host.type,
        instance_name=host.name,
        status=status,
        capability=capability,
        targets=targets or [],
        error=error,
        refreshed_at=_now_iso(),
        # NOT `host.region`: for an added SSH host that slot holds the
        # operator's private key path, and this value is rendered as a badge in
        # the console.
        region=host.display_region,
    )


def _failure_snapshot(
    instance_id: str,
    host: KnownHost,
    status: InstanceStatus,
    *,
    code: str,
    message: str,
    remediation: str,
) -> DiscoverySnapshot:
    """Build a failed probe's snapshot; `retryable` follows `_RETRYABLE_STATUSES`.

    Every classification site goes through here, so the flag the console
    shows and the set retention keys off cannot drift apart (#203).
    """
    return _snapshot(
        instance_id,
        host,
        status,
        error=TypedError(
            code=code,
            message=message,
            retryable=status in _RETRYABLE_STATUSES,
            remediation=remediation,
        ),
    )


# ---------------------------------------------------------------------------
# Discovery resilience (024): retention merge (research.md D1-D4, data-model.md)
# ---------------------------------------------------------------------------


def _merge_snapshot(
    prior: DiscoverySnapshot | None,
    fresh: DiscoverySnapshot,
    *,
    now_monotonic: float,
    last_ok_monotonic: float | None,
    grace_s: float,
) -> DiscoverySnapshot:
    """Apply discovery-resilience retention to one probe result.

    Pure and unit-testable (research.md D2): the only inputs are the stored
    prior snapshot (if any), the fresh probe result, and the clock/budget
    values the caller already holds under its lock. NEITHER argument is
    mutated — *prior* is aliased by lock-free readers (an in-place write
    would be visible mid-read), and mutating *fresh* would silently rewrite
    the object the caller still holds a name for. Every outcome is either a
    brand-new `DiscoverySnapshot` or *fresh* returned untouched. See
    data-model.md "State transitions".
    """
    if fresh.status is InstanceStatus.OK:
        # Fresh success fully replaces retention state (spec FR-006).
        return dataclasses.replace(
            fresh,
            last_ok_at=fresh.refreshed_at,
            consecutive_failures=0,
            stale=False,
        )

    if prior is None:
        # Nothing to retain (spec US4 scenario 3 / edge case): served as
        # `_discover_one` built it — defaults `stale=False`,
        # `consecutive_failures=0`, `last_ok_at=None`.
        return fresh

    retryable = fresh.status in _RETRYABLE_STATUSES

    if (
        retryable
        and prior.status is InstanceStatus.OK
        and grace_s > 0
        and last_ok_monotonic is not None
        and now_monotonic - last_ok_monotonic <= grace_s
    ):
        # Retained-ok: a NEW object built from prior's capability/targets/
        # region/last_ok_at plus fresh's error/refreshed_at/identity fields.
        return dataclasses.replace(
            prior,
            instance_id=fresh.instance_id,
            instance_type=fresh.instance_type,
            instance_name=fresh.instance_name,
            status=InstanceStatus.OK,
            error=fresh.error,
            refreshed_at=fresh.refreshed_at,
            stale=True,
            consecutive_failures=prior.consecutive_failures + 1,
        )

    # The failure surfaces as-is, carrying `last_ok_at` forward for
    # observability. A retryable-but-not-retainable failure (no prior OK,
    # budget 0, or grace exhausted) keeps incrementing the streak counter; a
    # non-retryable one (deterministic misconfiguration, spec FR-005) resets
    # it, since the counter means "consecutive RETRYABLE failures".
    return dataclasses.replace(
        fresh,
        last_ok_at=prior.last_ok_at,
        consecutive_failures=prior.consecutive_failures + 1 if retryable else 0,
        stale=False,
    )


def _total_probe_budget_s(settings: WebSettings) -> float:
    """Outer `wait_for` budget for the two sequential per-instance calls.

    `_discover_one_sync` runs `get_capabilities` then `list_sessions`
    sequentially, each legitimately owning a full `discovery_timeout_s`
    (that per-call budget is unchanged). The outer bound below exists only
    as a safety net over BOTH calls together and must not be tighter than
    their sum, or
    a slow-but-healthy first call starves the second into a spurious
    instance timeout (spec FR-007, research.md D5). `+5.0` is slack for SSH
    argv/process setup between the two calls.
    """
    return 2 * settings.discovery_timeout_s + 5.0


def configure_remediation(host: KnownHost) -> str:
    """Name the exact command that installs/refreshes this host's remo tools.

    The verb differs by how the host got here, and the wrong one is worse than
    vague: a provider host routed through the generic play would be configured
    with the wrong one (no SSM ProxyCommand for AWS, no cloud-key bootstrap for
    Hetzner), and an added host has no provider verb at all. The command itself
    is the one shared spelling (``core.known_hosts.upgrade_command_for``, #243),
    so the console names the same runnable command ``remo shell`` does —
    including ``--host`` for a host-scoped provider, without which the CLI
    cannot resolve a bare container name.
    """
    command = upgrade_command_for(host)
    if host.type == ADDED_HOST_TYPE:
        return f"Install the Remo host tools with: {command}"
    return f"Update this instance's Remo host tools with: {command}"


def _looks_like_missing_remo_host(exc: RemoHostCommandError) -> bool:
    """True when a non-SSH command failure looks like "remo-host not found".

    A missing `remo-host` binary typically surfaces as the remote shell's own
    "command not found" exit (127) rather than a documented `remo-host` exit
    code (2/3/4/5) — that case isn't in `_EXIT_CODE_REASONS`, so it lands
    here as `RemoHostExitReason.UNKNOWN`. Detect it from the exit code and,
    defensively, from common shell wording in stderr.
    """
    if exc.returncode == 127:
        return True
    stderr_lower = exc.stderr.lower()
    return "command not found" in stderr_lower or "no such file or directory" in stderr_lower


def _classify_ssh_transport(exc: SshTransportError) -> tuple[InstanceStatus, str, str]:
    """Map an `SshTransportError` to `(status, error_code, remediation)`.

    No `retryable` here: it follows from the status (`_failure_snapshot`).
    """
    message = str(exc).lower()
    if "timed out" in message or "timeout" in message:
        return (
            InstanceStatus.TIMEOUT,
            "timeout",
            "Check instance is reachable and not overloaded; retry.",
        )
    auth_markers = (
        "permission denied",
        "authentication failed",
        "host key verification failed",
        "publickey",
    )
    if any(marker in message for marker in auth_markers):
        return (
            InstanceStatus.AUTH_FAILED,
            "auth_failed",
            # Name the command, not the symptom (#122): in practice this is the
            # service's key having gone missing from the instance's
            # authorized_keys, and re-pushing is the fix. "Check your
            # credentials" pointed at the identity file and dead-ended there.
            "Re-authorize the service on this instance: run "
            "`remo web push --force <service-url>` from your workstation.",
        )
    return (
        InstanceStatus.UNREACHABLE,
        "unreachable",
        "Check instance is running / reachable.",
    )


async def _discover_one(
    host: KnownHost, settings: WebSettings, semaphore: asyncio.Semaphore
) -> DiscoverySnapshot:
    """Discover one instance, bounded by *semaphore* and `_total_probe_budget_s`.

    The outer bound covers BOTH sequential remote calls together (024, spec
    FR-007); each call still gets its own full `discovery_timeout_s` inside
    `_discover_one_sync`.

    Never raises: every failure mode (SSH transport, protocol incompatibility,
    malformed/oversized payload, missing `remo-host`, timeout, or any other
    unexpected error) is caught here and mapped to a typed, non-``ok``
    `DiscoverySnapshot` so one host's failure never cancels/propagates into
    the batch (FR-006).
    """
    instance_id = derive_instance_id(host)

    async with semaphore:
        loop = asyncio.get_running_loop()
        total_budget_s = _total_probe_budget_s(settings)
        try:
            capability, entries = await asyncio.wait_for(
                loop.run_in_executor(None, _discover_one_sync, host, settings),
                timeout=total_budget_s,
            )
        except TimeoutError:
            return _failure_snapshot(
                instance_id,
                host,
                InstanceStatus.TIMEOUT,
                code="timeout",
                message=f"Discovery timed out after {total_budget_s:.0f}s",
                remediation="Check instance is reachable and not overloaded; retry.",
            )
        except IncompatibleProtocolError as exc:
            return _failure_snapshot(
                instance_id,
                host,
                InstanceStatus.INCOMPATIBLE_PROTOCOL,
                code="incompatible_protocol",
                message=str(exc),
                remediation="Update this instance's Remo host tools (re-run configure).",
            )
        except (MalformedResponseError, PayloadTooLargeError) as exc:
            return _failure_snapshot(
                instance_id,
                host,
                InstanceStatus.MALFORMED,
                code="malformed",
                message=str(exc),
                remediation=(
                    "remo-host on this instance returned an unexpected response. "
                    + configure_remediation(host)
                ),
            )
        except RemoHostCommandError as exc:
            if _looks_like_missing_remo_host(exc):
                return _failure_snapshot(
                    instance_id,
                    host,
                    InstanceStatus.NO_REMO_HOST,
                    code="no_remo_host",
                    message="remo-host not installed",
                    # Name the actual command. This used to say "re-run
                    # configure", which for a `remo add` host pointed at
                    # something that did not exist until `remo configure`.
                    remediation=configure_remediation(host),
                )
            return _failure_snapshot(
                instance_id,
                host,
                InstanceStatus.MALFORMED,
                code="malformed",
                message=str(exc),
                remediation=(
                    "remo-host on this instance returned an unexpected error. "
                    "Update this instance's Remo host tools (re-run configure)."
                ),
            )
        except SshTransportError as exc:
            status, code, remediation = _classify_ssh_transport(exc)
            return _failure_snapshot(
                instance_id, host, status, code=code, message=str(exc), remediation=remediation
            )
        except Exception as exc:  # noqa: BLE001 - host-failure isolation (FR-006):
            # any unanticipated failure for this host must not take down the
            # rest of the discovery batch.
            return _failure_snapshot(
                instance_id,
                host,
                InstanceStatus.UNREACHABLE,
                code="unreachable",
                message=str(exc),
                remediation="Check instance is running / reachable.",
            )

        targets = [
            SessionTarget(
                id=derive_session_target_id(host.type, host.name, entry.name),
                instance_type=host.type,
                instance_name=host.name,
                project=entry.name,
                has_devcontainer=entry.has_devcontainer,
                zellij_state=entry.zellij_state,
                devcontainer_running=entry.devcontainer_running,
                discovered_at=_now_iso(),
                git_tracked=entry.git_tracked,
                git_dirty=entry.git_dirty,
                git_ahead=entry.git_ahead,
                git_behind=entry.git_behind,
            )
            for entry in entries
        ]
        return _snapshot(
            instance_id, host, InstanceStatus.OK, capability=capability, targets=targets
        )


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class DiscoveryService:
    """Owns the in-memory discovery cache and drives concurrent refresh cycles.

    All cache reads (`get_snapshot`, `get_targets`, `find_target`,
    `last_refreshed_at`) are synchronous, non-blocking, and never perform I/O
    — they only ever return whatever the most recent `refresh()` produced
    (empty/unset before the first refresh). `refresh()` is the only method
    that talks to instances; it re-reads the registry fresh every time it
    actually runs (hot reload, R10) and updates the cache **per-instance as
    each completes**, not all at once at the end (incremental delivery,
    FR-035).
    """

    def __init__(
        self,
        settings: WebSettings | None = None,
        *,
        monotonic: Callable[[], float] | None = None,
    ) -> None:
        self._settings = settings or WebSettings()
        # Injectable clock (discovery-resilience, 024): lets tests advance
        # the grace budget deterministically without real sleeps. ONE clock
        # for the whole object -- the cache-TTL bookkeeping below reads it
        # too, so an injected clock can never leave `_is_fresh()` measuring
        # against a different timeline than the grace budget. The default
        # resolves `time.monotonic` at call time (not at import), so the
        # existing tests that monkeypatch `time.monotonic` still work.
        self._monotonic: Callable[[], float] = monotonic or (lambda: time.monotonic())
        self._lock = asyncio.Lock()
        self._snapshots: dict[str, DiscoverySnapshot] = {}
        self._targets_by_id: dict[str, SessionTarget] = {}
        self._last_refreshed_at: str | None = None
        self._last_refresh_monotonic: float | None = None
        # Retention bookkeeping (024): monotonic time of each instance's
        # last successful (non-stale) discovery. Written only at the store
        # site under `self._lock`; entries removed on evict/deregistration
        # prune. See research.md D2/D3.
        self._last_ok_monotonic: dict[str, float] = {}

    # -- cache reads (sync, non-blocking) ---------------------------------

    def get_snapshot(self) -> list[DiscoverySnapshot]:
        """Return the cached `DiscoverySnapshot` list (one per instance)."""
        return list(self._snapshots.values())

    def get_targets(self) -> list[SessionTarget]:
        """Return the flattened `SessionTarget[]` across ``ok`` instances."""
        return list(self._targets_by_id.values())

    def find_target(self, target_id: str) -> SessionTarget | None:
        """Look up a `SessionTarget` by its opaque id in the current cache."""
        return self._targets_by_id.get(target_id)

    def find_instance(self, instance_id: str) -> DiscoverySnapshot | None:
        """Look up an instance's `DiscoverySnapshot` by its opaque id.

        Cache-backed like :meth:`find_target` (the same re-authorization
        model the terminals API uses, FR-050): an id that the most recent
        discovery run did not produce is unknown — never guessed at.
        """
        return self._snapshots.get(instance_id)

    def find_host(self, instance_type: str, instance_name: str) -> KnownHost | None:
        """Resolve a `(instance_type, instance_name)` pair to its full `KnownHost`.

        Neither `DiscoverySnapshot` nor `SessionTarget` carries the original
        `KnownHost` (only the `(type, name)` strings), but opening a terminal
        needs the full record (`.host`, `.user`, `.access_mode`, ...) to build
        the SSH command. Rather than duplicate registry-reading logic elsewhere,
        this re-reads the read-only registry via
        `_read_registry_hosts_readonly()` and returns the first `(type, name)`
        match, or ``None`` if the instance is no longer registered.
        """
        for host in _read_registry_hosts_readonly():
            if host.type == instance_type and host.name == instance_name:
                return host
        return None

    @property
    def last_refreshed_at(self) -> str | None:
        return self._last_refreshed_at

    def _is_fresh(self) -> bool:
        if self._last_refresh_monotonic is None:
            return False
        elapsed = self._monotonic() - self._last_refresh_monotonic
        return elapsed < self._settings.discovery_cache_ttl_s

    # -- refresh (async, the only method that performs I/O) ---------------

    async def refresh(self, instance_id: str | None = None, *, force: bool = True) -> None:
        """Re-read the registry and re-run discovery.

        *instance_id*, when given, limits the run to that single instance
        (`POST /discovery/refresh` with a body); ``None`` refreshes every
        registered instance. *force* (default ``True``) makes an explicit/
        manual call always run regardless of cache freshness, per the
        contract ("re-runs concurrent discovery ... regardless of TTL").
        Callers that want TTL-gated auto-refresh (e.g. a future interval
        scheduler, T052) can pass ``force=False`` to make this a no-op when
        the cache is still fresh.
        """
        if not force and instance_id is None and self._is_fresh():
            return

        hosts = _read_registry_hosts_readonly()
        if instance_id is not None:
            hosts = [h for h in hosts if derive_instance_id(h) == instance_id]
            if not hosts:
                # Unknown/no-longer-registered instance id: nothing to do.
                return

        semaphore = asyncio.Semaphore(max(1, self._settings.discovery_concurrency))

        async def _run_and_store(host: KnownHost) -> None:
            snapshot = await _discover_one(host, self._settings, semaphore)
            async with self._lock:
                prior = self._snapshots.get(snapshot.instance_id)
                now = self._monotonic()
                merged = _merge_snapshot(
                    prior,
                    snapshot,
                    now_monotonic=now,
                    last_ok_monotonic=self._last_ok_monotonic.get(snapshot.instance_id),
                    grace_s=self._settings.discovery_offline_grace_s,
                )
                self._snapshots[merged.instance_id] = merged
                if merged.status is InstanceStatus.OK and not merged.stale:
                    self._last_ok_monotonic[merged.instance_id] = now
                self._rebuild_target_index()

        # return_exceptions=True is defense-in-depth: _discover_one already
        # catches everything itself (host-failure isolation, FR-006), but a
        # bug there must still never cancel siblings.
        await asyncio.gather(*(_run_and_store(host) for host in hosts), return_exceptions=True)

        async with self._lock:
            if instance_id is None:
                # Full refresh: drop snapshots for instances no longer in
                # the registry (hot reload — a removed host disappears).
                current_ids = {derive_instance_id(h) for h in hosts}
                for stale_id in [sid for sid in self._snapshots if sid not in current_ids]:
                    del self._snapshots[stale_id]
                    self._last_ok_monotonic.pop(stale_id, None)
                self._rebuild_target_index()
            self._last_refreshed_at = _now_iso()
            self._last_refresh_monotonic = self._monotonic()

    async def evict(self, instance_id: str) -> None:
        """Drop one instance's snapshot (a targeted prune; no I/O).

        A registry removal should disappear from the console immediately
        without re-discovering every OTHER host over SSH, which is what the
        full-refresh prune costs. No-op for an unknown id; a later full
        refresh stays authoritative either way.
        """
        async with self._lock:
            if self._snapshots.pop(instance_id, None) is not None:
                self._rebuild_target_index()
            self._last_ok_monotonic.pop(instance_id, None)

    def _rebuild_target_index(self) -> None:
        """Recompute the flattened target-by-id index from current snapshots.

        Caller must hold ``self._lock``.
        """
        index: dict[str, SessionTarget] = {}
        for snapshot in self._snapshots.values():
            if snapshot.status is InstanceStatus.OK:
                for target in snapshot.targets:
                    index[target.id] = target
        self._targets_by_id = index
