"""Inventory of every registered host and its projects (spec 039 US3).

Reusable from code other than the CLI (FR-026): :func:`collect_inventory`
returns typed results and prints nothing.

Read-only and bounded (FR-022, FR-007): each host is asked, concurrently, only
``remo-host capabilities`` and ``remo-host projects list`` over the host's
BatchMode transport. It never uses ``sessions list`` (that verb runs the stop
rule, a lifecycle action), never runs a provider's pre-connect hook (that can
start a stopped, billable host), and never configures anything. A host that
does not answer within its budget is *unreachable*; its last observation, if
any, is shown as *stale* with the time it was observed.

The last successful observation per host lives in
``<REMO_HOME>/inventory-cache.json`` (FR-024) — never the registry. An
unreadable or newer cache is ignored with one warning and rebuilt.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

from remo_cli.models.host import KnownHost

CACHE_FILE_NAME = "inventory-cache.json"
CACHE_SCHEMA = 1
DEFAULT_TIMEOUT_S = 5.0
#: Added to the per-host timeout for the whole run (SC-004).
DEADLINE_SLACK_S = 2.0
#: Hosts asked at once. Every host is asked at the start of the run up to this
#: many, so a slow host never delays another's probe (FR-022); past it, hosts
#: wait for a free slot and one still waiting at the deadline is reported as
#: not asked rather than as silent.
MAX_CONCURRENT_PROBES = 64

# Host states (FR-023)
REACHABLE = "reachable"
UNREACHABLE = "unreachable"
NEEDS_UPGRADE = "needs-upgrade"
NOT_PROBED = "not-probed"
#: The host did not answer and its provider's read-only state query says the
#: instance is stopped (spec 042 FR-010b, FR-014).
STOPPED = "stopped"
#: A registry entry whose provider type is not installed here: shown by name
#: and type, never probed (FR-023, #350).
UNKNOWN_TYPE = "unknown-type"
UNKNOWN_TYPE_REMEDY = "install the provider plugin, see remo providers"
#: The transport of an unknown-type row: nothing but its name and type is read.
UNKNOWN_TRANSPORT = "unknown"

# A project's dev container, as the host reports it (spec 042 FR-010a).
CONTAINER_VALUES = ("running", "stopped", "absent", "none", "unknown")
CONTAINER_UNKNOWN = "unknown"

# Project freshness (FR-023)
LIVE = "live"
STALE = "stale"
CACHED = "cached"

# IDE availability
IDE_AVAILABLE = "available"
IDE_UNAVAILABLE = "unavailable"
IDE_UNKNOWN = "unknown"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class InventoryProject:
    name: str
    host: str
    terminals: int | None
    freshness: str
    observed_at: str | None
    #: ``running``/``stopped``/``absent``/``none``/``unknown`` (spec 042).
    container: str = CONTAINER_UNKNOWN
    #: The project carries the IDE marker; ``None`` when the host did not say.
    ide_enabled: bool | None = None


@dataclass
class InventoryHost:
    name: str
    type: str
    transport: str
    billable: bool
    state: str
    observed_at: str | None = None
    error: str | None = None
    remedy: str | None = None
    host_tools_version: str | None = None
    ide: str = IDE_UNKNOWN
    projects: list[InventoryProject] = field(default_factory=list)
    #: The provider can tell a stopped instance (``state_hook``) and start it
    #: (``pre_connect_hook``): "Start and open" may be offered (spec 042).
    startable: bool = False


@dataclass
class Inventory:
    generated_at: str
    hosts: list[InventoryHost]
    #: How many registry entries are of provider types that are not installed
    #: (FR-020 edge case). Each is also a ``hosts`` row in state
    #: ``unknown-type`` when the caller passed its name and type (#350); the
    #: count stays for older consumers.
    unlisted_entries: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "unlisted_entries": self.unlisted_entries,
            "hosts": [asdict(h) for h in self.hosts],
        }


class ObservedProject(NamedTuple):
    """One project in a probe's answer. A bare ``(name, terminals)`` tuple is
    accepted wherever this is: the two newer fields default to unknown."""

    name: str
    terminals: int | None
    container: str = CONTAINER_UNKNOWN
    ide_enabled: bool | None = None


@dataclass(frozen=True)
class Observation:
    """What one successful probe of a host saw."""

    host_tools_version: str | None
    ide: str
    projects: tuple[tuple[Any, ...], ...]  # ObservedProject, or (name, terminals)


class HostNeedsUpgrade(Exception):
    """The host answered but its tools cannot report projects."""


# ---------------------------------------------------------------------------
# Cache (FR-024)
# ---------------------------------------------------------------------------


def cache_path() -> Path:
    from remo_cli.core.config import get_remo_home_readonly

    return get_remo_home_readonly() / CACHE_FILE_NAME


def cache_key(host: KnownHost) -> str:
    return f"{host.type}/{host.name}"


def load_cache(path: Path, warn: Callable[[str], None] | None = None) -> dict[str, dict[str, Any]]:
    """Per-host observations, or ``{}``. Never raises (FR-024)."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema") != CACHE_SCHEMA:
            raise ValueError(
                f"unsupported schema {data.get('schema') if isinstance(data, dict) else None!r}"
            )
        hosts = data.get("hosts")
        if not isinstance(hosts, dict):
            raise ValueError("'hosts' is not an object")
        return {k: v for k, v in hosts.items() if isinstance(k, str) and isinstance(v, dict)}
    except (OSError, ValueError) as e:
        if warn is not None:
            warn(
                f"Ignoring the inventory cache {path} ({e}); it is rebuilt on the next `remo list`."
            )
        return {}


def save_cache(path: Path, entries: dict[str, dict[str, Any]]) -> None:
    from remo_cli.core.atomic_file import atomic_write_json

    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        path,
        {"schema": CACHE_SCHEMA, "hosts": entries},
        indent=2,
        trailing_newline=True,
        mode=0o600,
    )


def cached_project_names(host_name: str | None = None, *, path: Path | None = None) -> list[str]:
    """Project names from the cache, for shell completion (FR-027). No network."""
    entries = load_cache(path or cache_path())
    names: list[str] = []
    for key, entry in entries.items():
        _, _, name = key.partition("/")
        if host_name is not None and name != host_name and not name.endswith(f"/{host_name}"):
            continue
        for project in entry.get("projects", []):
            if isinstance(project, dict) and isinstance(project.get("name"), str):
                names.append(project["name"])
    return sorted(set(names))


def _container_value(value: object) -> str:
    return value if isinstance(value, str) and value in CONTAINER_VALUES else CONTAINER_UNKNOWN


def _observation_to_cache(obs: Observation, observed_at: str) -> dict[str, Any]:
    projects = []
    for raw in obs.projects:
        p = ObservedProject(*raw)
        projects.append(
            {
                "name": p.name,
                "terminals": p.terminals,
                "container": p.container,
                "ide": p.ide_enabled,
            }
        )
    return {
        "observed_at": observed_at,
        "host_tools_version": obs.host_tools_version,
        "ide": obs.ide,
        "projects": projects,
    }


def _projects_from_cache(
    entry: dict[str, Any], host: str, freshness: str
) -> list[InventoryProject]:
    observed_at = entry.get("observed_at") if isinstance(entry.get("observed_at"), str) else None
    out = []
    for p in entry.get("projects", []):
        if not isinstance(p, dict) or not isinstance(p.get("name"), str):
            continue
        terminals = p.get("terminals")
        out.append(
            InventoryProject(
                name=p["name"],
                host=host,
                terminals=terminals
                if isinstance(terminals, int) and not isinstance(terminals, bool)
                else None,
                freshness=freshness,
                observed_at=observed_at,
                container=_container_value(p.get("container")),
                ide_enabled=p["ide"] if isinstance(p.get("ide"), bool) else None,
            )
        )
    return out


# ---------------------------------------------------------------------------
# Probing
# ---------------------------------------------------------------------------

Probe = Callable[[KnownHost, float], Observation]


def default_probe(host: KnownHost, timeout: float) -> Observation:
    """``capabilities`` then ``projects list``; read-only verbs only."""
    from remo_cli.core.host_access import get_host_access
    from remo_cli.core.remo_host_client import (
        RemoHostCommandError,
        get_capabilities,
        parse_terminal_count,
        run_remo_host_json,
    )

    started = time.monotonic()
    prefix = get_host_access(host).command_prefix(host, batch=True)
    try:
        caps = get_capabilities(prefix, timeout=timeout)
    except RemoHostCommandError as e:
        if e.returncode in (2, 4, 127):
            raise HostNeedsUpgrade("host tools missing or too old") from e
        raise
    if "projects.list" not in caps.operations:
        raise HostNeedsUpgrade("host tools cannot list projects")
    remaining = max(1.0, timeout - (time.monotonic() - started))
    payload = run_remo_host_json(prefix, "projects list", timeout=remaining)
    raw = payload.get("projects", [])
    projects: list[tuple[Any, ...]] = []
    if isinstance(raw, list):
        for p in raw:
            if isinstance(p, dict) and isinstance(p.get("name"), str):
                projects.append(
                    ObservedProject(
                        p["name"],
                        parse_terminal_count(p.get("terminals")),
                        _container_value(p.get("container")),
                        p["ide"] if isinstance(p.get("ide"), bool) else None,
                    )
                )
    ide = IDE_AVAILABLE if any(op.startswith("ide.") for op in caps.operations) else IDE_UNAVAILABLE
    return Observation(
        host_tools_version=caps.host_tools_version or None, ide=ide, projects=tuple(projects)
    )


def _transport(host: KnownHost) -> str:
    from remo_cli.core.config import LOCAL_HOST_TYPE

    if host.type == LOCAL_HOST_TYPE:
        return "local"
    return host.access_mode or "ssh"


def _billable(host: KnownHost) -> bool:
    """The provider declares a cost notice (the shared start decision, #379)."""
    from remo_cli.core.start_consent import start_decision

    return start_decision(host, confirmed=True).billable


def _startable(host: KnownHost) -> bool:
    """The provider declares both the read-only state query and the start step
    (the shared start decision, #379)."""
    from remo_cli.core.start_consent import start_decision

    return start_decision(host, confirmed=True).startable


class _NoAnswer(Exception):
    """A probe failed; ``state`` is what the provider's read-only query said."""

    def __init__(self, cause: BaseException, state: str) -> None:
        super().__init__(str(cause))
        self.cause = cause
        self.state = state


def _error_text(exc: BaseException) -> str:
    text = str(exc).strip().splitlines()
    return text[-1] if text else type(exc).__name__


def collect_inventory(
    hosts: Iterable[KnownHost],
    *,
    timeout: float = DEFAULT_TIMEOUT_S,
    offline: bool = False,
    cache_file: Path | None = None,
    probe: Probe | None = None,
    now: Callable[[], str] = utc_now,
    warn: Callable[[str], None] | None = None,
    unlisted_entries: int = 0,
    write_cache: bool = True,
    on_host: Callable[[InventoryHost], None] | None = None,
    unknown_types: Iterable[tuple[str, str]] = (),
) -> Inventory:
    """Inventory *hosts*. Bounded: returns within ``timeout + DEADLINE_SLACK_S``.

    *unknown_types* are ``(name, type)`` pairs of registry entries whose
    provider type is not installed (``RegistryView.unknown``): each becomes a
    row after the hosts, in state ``unknown-type`` with the install remedy,
    never probed and never cached (FR-023, #350).

    *on_host*, when given, is called once per host, in completion order, with
    the host's final result as soon as it is known (spec 042: rows of hosts
    that answer appear while slower hosts are still being asked). It is called
    from the collecting thread only.
    """
    from remo_cli.core.known_hosts import upgrade_command_for

    host_list = list(hosts)
    unknown_rows = [_unknown_type_row(name, type_) for name, type_ in unknown_types]
    path = cache_file or cache_path()
    cache = load_cache(path, warn)
    probe_fn = probe or default_probe
    generated_at = now()

    results: dict[int, InventoryHost] = {}
    base: dict[int, InventoryHost] = {}
    for i, host in enumerate(host_list):
        # The registry name: what `remo shell NAME` accepts.
        name = host.name
        base[i] = InventoryHost(
            name=name,
            type=host.type,
            transport=_transport(host),
            billable=_billable(host),
            state=NOT_PROBED,
            startable=_startable(host),
        )

    def emit(i: int) -> None:
        if on_host is None:
            return
        try:
            on_host(results[i])
        except Exception as e:  # noqa: BLE001 — a consumer's bug never breaks discovery
            if warn is not None:
                warn(f"Inventory callback failed for {results[i].name}: {e}")

    def from_cache(i: int, freshness: str) -> None:
        host = host_list[i]
        item = base[i]
        entry = cache.get(cache_key(host))
        if entry is not None:
            item.projects = _projects_from_cache(entry, item.name, freshness)
            item.observed_at = (
                entry.get("observed_at") if isinstance(entry.get("observed_at"), str) else None
            )
            tv = entry.get("host_tools_version")
            item.host_tools_version = tv if isinstance(tv, str) else None
            ide = entry.get("ide")
            item.ide = ide if ide in (IDE_AVAILABLE, IDE_UNAVAILABLE) else IDE_UNKNOWN
        results[i] = item

    def finish() -> Inventory:
        for row in unknown_rows:
            if on_host is not None:
                try:
                    on_host(row)
                except Exception as e:  # noqa: BLE001 — as emit()
                    if warn is not None:
                        warn(f"Inventory callback failed for {row.name}: {e}")
        return Inventory(
            generated_at,
            [results[i] for i in range(len(host_list))] + unknown_rows,
            unlisted_entries,
        )

    if offline or not host_list:
        for i in base:
            from_cache(i, CACHED)
            emit(i)
        return finish()

    from remo_cli.core import ssh as _ssh

    updated = dict(cache)
    deadline = time.monotonic() + timeout + DEADLINE_SLACK_S
    pool = ThreadPoolExecutor(max_workers=min(MAX_CONCURRENT_PROBES, len(host_list)))
    asked: set[int] = set()

    def query_state(i: int) -> str:
        try:
            return _ssh.run_state_hook(host_list[i])
        except Exception:  # noqa: BLE001 — run_state_hook never raises; belt and braces
            return "unknown"

    # A host whose provider declares a read-only state query is asked it
    # ALONGSIDE its probe, not after the probe fails (#381): a stopped instance
    # reached by direct SSH makes the probe hang to its full timeout, which
    # would leave a sequential query only the deadline slack. Both share the
    # host's one deadline; the answer is used only if the probe gets none
    # (spec 042 FR-010b). The query never runs a pre-connect step.
    with_state = [i for i, host in enumerate(host_list) if _ssh.declares_state_hook(host)]
    state_pool = (
        ThreadPoolExecutor(max_workers=min(MAX_CONCURRENT_PROBES, len(with_state)))
        if with_state
        else None
    )
    state_futures: dict[int, Future[str]] = {}
    if state_pool is not None:
        for i in with_state:
            state_futures[i] = state_pool.submit(query_state, i)

    def state_of(i: int) -> str:
        """The state query's answer within the deadline, else ``"unknown"``."""
        future = state_futures.get(i)
        if future is None:
            # No declared query: run_state_hook answers "unknown" at once.
            return query_state(i)
        try:
            return future.result(timeout=max(0.0, deadline - time.monotonic()))
        except Exception:  # noqa: BLE001 — a timeout or a cancelled query is "unknown"
            return "unknown"

    def state_if_known(i: int) -> str:
        """The concurrent query's answer if it has already arrived, without waiting."""
        future = state_futures.get(i)
        if future is None or not future.done() or future.cancelled():
            return "unknown"
        try:
            return future.result(timeout=0)
        except Exception:  # noqa: BLE001
            return "unknown"

    def ask(i: int) -> Observation:
        asked.add(i)
        try:
            return probe_fn(host_list[i], timeout)
        except HostNeedsUpgrade:
            raise
        except Exception as e:
            raise _NoAnswer(e, state_of(i)) from e

    futures: dict[Future[Observation], int] = {
        pool.submit(ask, i): i for i in range(len(host_list))
    }
    pending = set(futures)
    try:
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            done, pending = wait(pending, timeout=remaining, return_when=FIRST_COMPLETED)
            for future in done:
                i = futures[future]
                host = host_list[i]
                item = base[i]
                try:
                    obs = future.result()
                except HostNeedsUpgrade as e:
                    from_cache(i, STALE)
                    item.state = NEEDS_UPGRADE
                    item.error = str(e)
                    item.remedy = upgrade_command_for(host)
                    emit(i)
                    continue
                except Exception as e:  # noqa: BLE001 — one host never breaks another (FR-022)
                    from_cache(i, STALE)
                    if isinstance(e, _NoAnswer) and e.state == "stopped":
                        item.state = STOPPED
                        item.error = "the instance is stopped"
                        item.remedy = None
                    else:
                        item.state = UNREACHABLE
                        item.error = _error_text(e.cause if isinstance(e, _NoAnswer) else e)
                        item.remedy = (
                            "check that the host is running and reachable: remo doctor " + item.name
                        )
                    emit(i)
                    continue
                observed_at = now()
                item.state = REACHABLE
                item.observed_at = observed_at
                item.host_tools_version = obs.host_tools_version
                item.ide = obs.ide
                item.projects = []
                for raw in obs.projects:
                    p = ObservedProject(*raw)
                    item.projects.append(
                        InventoryProject(
                            name=p.name,
                            host=item.name,
                            terminals=p.terminals,
                            freshness=LIVE,
                            observed_at=observed_at,
                            container=_container_value(p.container),
                            ide_enabled=p.ide_enabled,
                        )
                    )
                results[i] = item
                updated[cache_key(host)] = _observation_to_cache(obs, observed_at)
                emit(i)
    finally:
        # Late hosts are abandoned, not awaited: their subprocess timeouts end
        # them in the background (the probe's own timeout bounds each call).
        pool.shutdown(wait=False, cancel_futures=True)
        if state_pool is not None:
            state_pool.shutdown(wait=False, cancel_futures=True)

    for future in pending:
        i = futures[future]
        from_cache(i, STALE)
        if state_if_known(i) == "stopped":
            # The probe is still hanging (a stopped instance reached by direct
            # SSH), but the concurrent state query said stopped (#381).
            base[i].state = STOPPED
            base[i].error = "the instance is stopped"
            base[i].remedy = None
            emit(i)
            continue
        base[i].state = UNREACHABLE
        if i in asked:
            base[i].error = f"no answer within {timeout:g}s"
        else:
            base[
                i
            ].error = f"not asked: more than {MAX_CONCURRENT_PROBES} hosts were still answering when time ran out"
        base[i].remedy = "check that the host is running and reachable: remo doctor " + base[i].name
        emit(i)

    if write_cache and updated != cache:
        try:
            save_cache(path, updated)
        except OSError as e:
            if warn is not None:
                warn(f"Could not update the inventory cache {path}: {e}")

    return finish()


def _unknown_type_row(name: str, type_: str) -> InventoryHost:
    return InventoryHost(
        name=name,
        type=type_,
        transport=UNKNOWN_TRANSPORT,
        billable=False,
        state=UNKNOWN_TYPE,
        error="no provider for this type is installed",
        remedy=UNKNOWN_TYPE_REMEDY,
    )


def render_text(inventory: Inventory) -> str:
    if not inventory.hosts:
        return "No hosts registered. Set up this machine with `remo local setup` or add one with `remo add NAME HOST`."
    lines: list[str] = []
    for host in inventory.hosts:
        if lines:
            lines.append("")
        flags = []
        if host.billable:
            flags.append("billable")
        if host.host_tools_version:
            flags.append(f"tools v{host.host_tools_version}")
        if host.ide == IDE_AVAILABLE:
            flags.append("IDE")
        meta = f" ({', '.join(flags)})" if flags else ""
        lines.append(f"{host.name}  [{host.type}, {host.transport}]  {host.state}{meta}")
        if host.error:
            lines.append(f"  ! {host.error}")
        if host.remedy and host.state != REACHABLE:
            lines.append(f"  → {host.remedy}")
        if host.projects:
            width = max(len(p.name) for p in host.projects)
            for p in host.projects:
                count = "?" if p.terminals is None else str(p.terminals)
                note = (
                    ""
                    if p.freshness == LIVE
                    else f"  ({p.freshness}, seen {p.observed_at or 'unknown'})"
                )
                container = (
                    "" if p.container == CONTAINER_UNKNOWN else f"  container: {p.container}"
                )
                lines.append(f"  {p.name:<{width}}  terminals: {count}{container}{note}")
        elif host.state == REACHABLE:
            lines.append("  (no projects)")
    # Entries counted but not passed as rows (a caller without their names).
    unshown = inventory.unlisted_entries - sum(h.state == UNKNOWN_TYPE for h in inventory.hosts)
    if unshown > 0:
        lines.append("")
        lines.append(
            f"{unshown} registered host(s) use provider types that are not installed "
            "(see `remo providers`)."
        )
    return "\n".join(lines)
