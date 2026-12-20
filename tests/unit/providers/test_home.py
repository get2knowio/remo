"""``remo home``'s backend: rows, targets, read-only refresh, launch jobs (spec 042)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from remo_cli.core import inventory as inv
from remo_cli.core.home_forwards import ForwardPool
from remo_cli.models.host import KnownHost
from remo_cli.providers import home as home_mod
from remo_cli.providers.home import HomeService, derive_action

BOX = KnownHost("ssh", "box", "192.0.2.10", "dev", access_mode="direct")
GPU = KnownHost("ssh", "gpu", "192.0.2.11", "dev", access_mode="direct")
LOCAL = KnownHost("local", "local", "localhost", "me")
T0 = "2026-12-20T10:00:00Z"


def ip(
    name: str,
    host: str,
    *,
    container: str = "running",
    ide: bool | None = True,
    terminals: int | None = 1,
    freshness: str = "live",
    observed_at: str | None = T0,
) -> inv.InventoryProject:
    return inv.InventoryProject(
        name=name,
        host=host,
        terminals=terminals,
        freshness=freshness,
        observed_at=observed_at,
        container=container,
        ide_enabled=ide,
    )


def ih(
    name: str,
    *projects: inv.InventoryProject,
    type: str = "ssh",
    state: str = "reachable",
    ide: str = "available",
    startable: bool = False,
    billable: bool = False,
    error: str | None = None,
    remedy: str | None = None,
    transport: str = "direct",
) -> inv.InventoryHost:
    return inv.InventoryHost(
        name=name,
        type=type,
        transport=transport,
        billable=billable,
        state=state,
        observed_at=T0,
        error=error,
        remedy=remedy,
        ide=ide,
        projects=list(projects),
        startable=startable,
    )


class Backend:
    """A fake discovery: ``results`` maps host name -> InventoryHost (or a callable returning one)."""

    def __init__(self, hosts: list[KnownHost], results: dict[str, Any]) -> None:
        self.hosts = hosts
        self.results = results
        self.collect_calls = 0

    def read_hosts(self) -> tuple[list[KnownHost], int]:
        return list(self.hosts), 0

    def collect(self, hosts, *, on_host, **kwargs):  # noqa: ANN001, ANN003
        self.collect_calls += 1
        threads = []

        def one(h: KnownHost) -> None:
            outcome = self.results[h.name]
            on_host(outcome() if callable(outcome) else outcome)

        for h in hosts:
            t = threading.Thread(target=one, args=(h,))
            t.start()
            threads.append(t)
        for t in threads:
            t.join()
        return inv.Inventory("now", [], 0)


def service(backend: Backend, **kw: Any) -> HomeService:
    return HomeService(
        collect=backend.collect,
        read_hosts=backend.read_hosts,
        forwards=kw.pop("forwards", ForwardPool(watch=False)),
        **kw,
    )


def settled(svc: HomeService) -> dict[str, Any]:
    assert svc.refresh() in (True, False)
    assert svc.wait_for_discovery(5)
    return svc.inventory()


# ---------------------------------------------------------------------------
# rows
# ---------------------------------------------------------------------------


def test_one_row_per_host_and_project_with_distinct_targets_for_same_named_projects() -> None:
    b = Backend(
        [BOX, GPU],
        {
            "box": ih("box", ip("api", "box")),
            "gpu": ih("gpu", ip("api", "gpu"), ip("train", "gpu")),
        },
    )
    body = settled(service(b))
    rows = body["rows"]
    assert [(r["host"], r["project"]) for r in rows] == [
        ("box", "api"),
        ("gpu", "api"),
        ("gpu", "train"),
    ]
    targets = [r["target"] for r in rows]
    assert len(set(targets)) == 3 and all(t.startswith("t_") and len(t) == 24 for t in targets)


def test_row_fields_are_mapped_from_the_inventory() -> None:
    stale = ip("old", "box", freshness="stale", observed_at="2026-12-19T00:00:00Z", terminals=None)
    b = Backend(
        [BOX, LOCAL],
        {
            "box": ih(
                "box", ip("api", "box", container="stopped", terminals=2), stale, billable=True
            ),
            "local": ih("local", ip("app", "local"), type="local", transport="local"),
        },
    )
    rows = {(r["host"], r["project"]): r for r in settled(service(b))["rows"]}
    api = rows[("box", "api")]
    assert (
        api["context"] == "remote" and api["host_state"] == "reachable" and api["billable"] is True
    )
    assert (api["ide"], api["container"], api["terminals"], api["freshness"]) == (
        "enabled",
        "stopped",
        2,
        "live",
    )
    assert api["observed_at"] == T0
    old = rows[("box", "old")]
    assert (old["freshness"], old["observed_at"], old["terminals"]) == (
        "stale",
        "2026-12-19T00:00:00Z",
        None,
    )
    assert rows[("local", "app")]["context"] == "local"


def test_hosts_are_listed_with_their_state_and_forward() -> None:
    b = Backend(
        [BOX], {"box": ih("box", state="unreachable", error="timed out", remedy="remo doctor box")}
    )
    host = settled(service(b))["hosts"][0]
    assert host == {
        "name": "box",
        "context": "remote",
        "state": "unreachable",
        "billable": False,
        "observed_at": T0,
        "error": "timed out",
        "next_step": "remo doctor box",
        "forward": "none",
    }


# the action derivation table, in order (data-model.md HomeRow.action)
CASES = [
    # (host kwargs, project kwargs, action, reason fragment, next step)
    ({"state": "stopped", "startable": True}, {}, "start-and-open", None, None),
    ({"state": "stopped"}, {}, "blocked", "stopped", "remo shell box"),
    ({"state": "unreachable", "error": "timed out"}, {}, "blocked", "timed out", "remo doctor box"),
    ({"state": "not-probed"}, {}, "blocked", "not asked", "remo doctor box"),
    ({"state": "needs-upgrade"}, {}, "blocked", "too old", "remo configure box"),
    ({"ide": "unavailable"}, {}, "blocked", "too old", "remo configure box"),
    ({}, {"container": "none"}, "blocked", "no dev container", "remo ide box -p api"),
    ({}, {"ide": False}, "blocked", "not enabled", "remo ide box -p api"),
    ({}, {"container": "stopped"}, "start-and-open", None, None),
    ({}, {"container": "absent"}, "start-and-open", None, None),
    ({}, {"container": "running"}, "open", None, None),
    ({}, {"container": "unknown", "ide": None}, "open", None, None),
]


@pytest.mark.parametrize(("host_kw", "project_kw", "action", "reason", "step"), CASES)
def test_the_action_derivation_table(host_kw, project_kw, action, reason, step) -> None:  # noqa: ANN001
    host = ih("box", ip("api", "box", **project_kw), **host_kw)
    got_action, got_reason, got_step = derive_action(host, host.projects[0], BOX)
    assert got_action == action
    if reason is None:
        assert got_reason is None
    else:
        assert got_reason is not None and reason.lower() in got_reason.lower()
    assert (got_step is None) if step is None else (step in (got_step or ""))


def test_a_local_host_that_needs_the_ide_names_remo_local_setup() -> None:
    host = ih("local", ip("app", "local"), type="local", transport="local", ide="unavailable")
    assert derive_action(host, host.projects[0], LOCAL)[2] == "remo local setup"


def test_stale_rows_of_an_unreachable_host_are_blocked_not_openable() -> None:
    stale = ip("api", "box", freshness="stale")
    host = ih("box", stale, state="unreachable", error="no answer within 5s")
    action, reason, step = derive_action(host, stale, BOX)
    assert (
        action == "blocked"
        and "no answer within 5s" in (reason or "")
        and step == "remo doctor box"
    )


def test_unknown_fields_never_block() -> None:
    p = ip("api", "box", container="unknown", ide=None)
    assert derive_action(ih("box", p), p, BOX)[0] == "open"


def test_start_next_step_uses_the_providers_start_command_else_remo_shell() -> None:
    import dataclasses

    from remo_cli.core.provider_registry import (
        CommandSpec,
        ConnectionSpec,
        NameFormat,
        ProviderDescriptor,
        temporary_registration,
    )

    def descriptor(name: str, commands: tuple[CommandSpec, ...]) -> ProviderDescriptor:
        return ProviderDescriptor(
            type_name=name,
            display_name=name,
            default_instance_name="",
            name_format=NameFormat.FLAT,
            registry_fields=(),
            connection=ConnectionSpec(),
            implementation="remo_cli.providers._nonexistent",
            extra_commands=commands,
        )

    with temporary_registration(
        descriptor("withstart042", (CommandSpec("start", "Start", "start_it"),))
    ):
        assert (
            home_mod.start_next_step(KnownHost("withstart042", "vm1", "h", "u"))
            == "remo withstart042 start vm1"
        )
    with temporary_registration(
        dataclasses.replace(
            descriptor("hookstart042", ()), connection=ConnectionSpec(pre_connect_hook="x.start")
        )
    ):
        assert (
            home_mod.start_next_step(KnownHost("hookstart042", "vm1", "h", "u"))
            == "remo shell vm1"
        )
    # No start command and no pre-connect step: remo cannot start it (#378).
    with temporary_registration(descriptor("nostart042", ())):
        assert home_mod.start_next_step(KnownHost("nostart042", "vm1", "h", "u")) is None
    assert home_mod.start_next_step(BOX) == "remo shell box"


def test_empty_hint_for_no_hosts_and_for_hosts_without_projects() -> None:
    none = settled(service(Backend([], {})))
    assert none["rows"] == [] and none["hosts"] == []
    for cmd in ("remo local setup", "remo add NAME HOST", "remo projects add HOST PATH"):
        assert cmd in none["empty_hint"]
    bare = settled(service(Backend([BOX], {"box": ih("box")})))
    assert bare["empty_hint"] and "remo projects add HOST PATH" in bare["empty_hint"]
    full = settled(service(Backend([BOX], {"box": ih("box", ip("api", "box"))})))
    assert full["empty_hint"] is None


def test_the_empty_hint_is_not_shown_while_discovery_still_runs() -> None:
    gate = threading.Event()
    svc = service(Backend([BOX], {"box": lambda: (gate.wait(10), ih("box"))[1]}))
    try:
        svc.refresh()
        assert svc.inventory()["empty_hint"] is None
    finally:
        gate.set()
    svc.wait_for_discovery(5)
    assert svc.inventory()["empty_hint"] is not None


def test_rows_of_a_host_that_answered_are_present_while_another_probe_is_blocked() -> None:
    gate = threading.Event()

    def slow() -> inv.InventoryHost:
        gate.wait(10)
        return ih("gpu", ip("train", "gpu"))

    b = Backend([BOX, GPU], {"box": ih("box", ip("api", "box")), "gpu": slow})
    svc = service(b)
    try:
        assert svc.refresh()
        deadline = time.monotonic() + 5
        body = svc.inventory()
        while not body["rows"] and time.monotonic() < deadline:
            time.sleep(0.01)
            body = svc.inventory()
        assert [r["project"] for r in body["rows"]] == ["api"]
        assert body["rows"][0]["action"] == "open"  # actionable while gpu is still being asked
        assert body["discovering"] is True
        states = {h["name"]: h["state"] for h in body["hosts"]}
        assert states == {"box": "reachable", "gpu": "asking"}
    finally:
        gate.set()
    assert svc.wait_for_discovery(5)
    done = svc.inventory()
    assert done["discovering"] is False and len(done["rows"]) == 2


def test_a_refresh_while_one_runs_joins_it() -> None:
    gate = threading.Event()

    def slow() -> inv.InventoryHost:
        gate.wait(10)
        return ih("box", ip("api", "box"))

    b = Backend([BOX], {"box": slow})
    svc = service(b)
    try:
        assert svc.refresh() and svc.refresh() and svc.refresh()
        time.sleep(0.05)
        assert b.collect_calls == 1
    finally:
        gate.set()
    assert svc.wait_for_discovery(5)
    assert svc.refresh()
    assert svc.wait_for_discovery(5)
    assert b.collect_calls == 2


def test_a_host_removed_from_the_registry_disappears_after_the_next_discovery() -> None:
    b = Backend([BOX, GPU], {"box": ih("box", ip("api", "box")), "gpu": ih("gpu", ip("t", "gpu"))})
    svc = service(b)
    assert len(settled(svc)["rows"]) == 2
    b.hosts = [BOX]
    assert [r["host"] for r in settled(svc)["rows"]] == ["box"]


def test_targets_are_stable_across_refreshes_until_the_registry_entry_changes() -> None:
    b = Backend([BOX], {"box": ih("box", ip("api", "box"))})
    svc = service(b)
    first = settled(svc)["rows"][0]["target"]
    assert settled(svc)["rows"][0]["target"] == first
    b.hosts = [KnownHost("ssh", "box", "192.0.2.99", "dev", access_mode="direct")]  # reassigned
    assert settled(svc)["rows"][0]["target"] != first


# ---------------------------------------------------------------------------
# Refresh is read-only (SC-002)
# ---------------------------------------------------------------------------


def test_ten_refreshes_call_only_the_inventory_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    from remo_cli.core import ssh
    from remo_cli.providers import ide as ide_mod

    def forbidden(name: str) -> Callable[..., Any]:
        def boom(*a: Any, **k: Any) -> Any:
            pytest.fail(f"refresh called {name}")

        return boom

    monkeypatch.setattr(ssh, "run_pre_connect_hook", forbidden("run_pre_connect_hook"))
    for fn in ("open_editor", "enable", "stop", "logout"):
        monkeypatch.setattr(ide_mod, fn, forbidden(fn))
    import remo_cli.cli.preconnect as preconnect

    monkeypatch.setattr(preconnect, "run_tools_upgrade", forbidden("run_tools_upgrade"))
    import remo_cli.core.registry as registry

    for fn in ("write_registry", "add_host", "remove_host", "update_host"):
        if hasattr(registry, fn):
            monkeypatch.setattr(registry, fn, forbidden(fn))

    b = Backend([BOX], {"box": ih("box", ip("api", "box", container="stopped"), state="reachable")})
    svc = service(b)
    for _ in range(10):
        settled(svc)
    assert b.collect_calls == 10


def test_refresh_never_starts_a_stopped_billable_host(monkeypatch: pytest.MonkeyPatch) -> None:
    from remo_cli.core import ssh

    monkeypatch.setattr(ssh, "run_pre_connect_hook", lambda host: pytest.fail("a host was started"))
    b = Backend([BOX], {"box": ih("box", state="stopped", startable=True, billable=True)})
    body = settled(service(b))
    assert body["hosts"][0]["state"] == "stopped"


# ===========================================================================
# launch jobs (US2), re-resolution and refusals (US3)
# ===========================================================================

from remo_cli.core import ide as workstation  # noqa: E402
from remo_cli.core.errors import (  # noqa: E402
    ConsentRequiredError,
    OperationFailedError,
    PreconditionError,
    TargetChangedError,
    UnknownTargetError,
)
from remo_cli.providers import ide as ide_mod  # noqa: E402

LABEL = "p0123456789ab"
HID = "h0123456789"
SOCK = "/home/dev/.local/state/remo/ide/door/door.sock"
SECRET = "S3cr3tEditorLoginValue0123456789"


def ide_status(**over: Any) -> ide_mod.IdeStatus:
    base: dict[str, Any] = {
        "project": "api",
        "enabled": True,
        "devcontainer": True,
        "runtime": "deacon",
        "runtime_supported": True,
        "container": "running",
        "mounted": True,
        "terminals": 1,
        "editor": False,
        "editors": 0,
        "door_port": None,
    }
    base.update(over)
    return ide_mod.IdeStatus(**base)


def opened(**over: Any) -> ide_mod.OpenResult:
    base: dict[str, Any] = {
        "host_id": HID,
        "label": LABEL,
        "door_socket": SOCK,
        "door_port": None,
        "editors": 1,
        "secret": SECRET,
    }
    base.update(over)
    return ide_mod.OpenResult(**base)


class FakePool:
    """Stands in for ForwardPool: records ensure() calls."""

    def __init__(self, order: list[str]) -> None:
        self.order = order
        self.ensures: list[dict[str, Any]] = []
        self.closed = 0
        self.summary: dict[str, list[str]] = {}

    def ensure(self, host: KnownHost, **kw: Any) -> int:
        self.order.append("ensure")
        self.ensures.append({"host": host, **kw})
        return 41234

    def snapshot(self) -> dict[str, str]:
        return {}

    def close_all(self) -> dict[str, list[str]]:
        self.closed += 1
        return self.summary


class Env:
    """A Home over fake hosts with the IDE calls replaced; ``order`` records the call sequence."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, hosts: list[KnownHost], results: dict[str, Any]
    ) -> None:
        self.order: list[str] = []
        self.hosts = hosts
        self.backend = Backend(hosts, results)
        self.pool = FakePool(self.order)
        self.svc = HomeService(
            collect=self.backend.collect,
            read_hosts=self.backend.read_hosts,
            forwards=self.pool,  # type: ignore[arg-type]
        )
        self.reason: str | None = None
        self.status: Any = ide_status()
        self.open_result: Any = opened()
        self.open_calls: list[dict[str, Any]] = []
        self.status_hosts: list[KnownHost] = []
        self.hook_calls: list[KnownHost] = []
        self.hook_result: Any = None
        self.gate: threading.Event | None = None

        def unavailable(host: KnownHost) -> str | None:
            self.order.append("ide_unavailable_reason")
            if isinstance(self.reason, BaseException):
                raise self.reason
            return self.reason

        def status(host: KnownHost, project: str) -> ide_mod.IdeStatus:
            self.order.append("status")
            self.status_hosts.append(host)
            if isinstance(self.status, BaseException):
                raise self.status
            return self.status  # type: ignore[no-any-return]

        real_blocker = ide_mod.open_blocker

        def blocker(host: KnownHost, st: ide_mod.IdeStatus, **kw: Any) -> Any:
            self.order.append("open_blocker")
            return real_blocker(host, st, **kw)

        def open_editor(host: KnownHost, project: str, **kw: Any) -> ide_mod.OpenResult:
            self.order.append("open_editor")
            self.open_calls.append({"host": host, "project": project, **kw})
            if self.gate is not None:
                self.gate.wait(10)
            if isinstance(self.open_result, BaseException):
                raise self.open_result
            return self.open_result  # type: ignore[no-any-return]

        def hook(host: KnownHost) -> KnownHost:
            self.order.append("run_pre_connect_hook")
            self.hook_calls.append(host)
            if isinstance(self.hook_result, BaseException):
                raise self.hook_result
            return self.hook_result or host

        monkeypatch.setattr(ide_mod, "ide_unavailable_reason", unavailable)
        monkeypatch.setattr(ide_mod, "status", status)
        monkeypatch.setattr(ide_mod, "open_blocker", blocker)
        monkeypatch.setattr(ide_mod, "open_editor", open_editor)
        monkeypatch.setattr("remo_cli.core.ssh.run_pre_connect_hook", hook)
        # Home must never reach any of these:
        for name in ("enable", "stop", "logout"):
            monkeypatch.setattr(
                ide_mod,
                name,
                lambda *a, _n=name, **k: pytest.fail(f"Home called providers.ide.{_n}"),
            )
        import remo_cli.cli.preconnect as preconnect

        monkeypatch.setattr(
            preconnect, "run_tools_upgrade", lambda *a, **k: pytest.fail("Home upgraded a host")
        )
        monkeypatch.setattr(
            preconnect, "auto_start_host", lambda *a, **k: pytest.fail("Home auto-started a host")
        )

    def rows(self) -> dict[tuple[str, str], dict[str, Any]]:
        return {(r["host"], r["project"]): r for r in settled(self.svc)["rows"]}

    def target(self, host: str = "box", project: str = "api") -> str:
        return self.rows()[(host, project)]["target"]  # type: ignore[no-any-return]

    def run(
        self, target: str | None = None, action: str = "open", confirm: bool = False
    ) -> dict[str, Any]:
        """Launch and poll to the first non-running status (carries the url when ready)."""
        launch_id = self.svc.launch(target or self.target(), action, confirm)
        return self.wait(launch_id)

    def wait(self, launch_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status = self.svc.launch_status(launch_id)
            assert status is not None
            if status["state"] != "running":
                return status
            time.sleep(0.01)
        raise AssertionError("the launch never finished")


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Env:
    return Env(monkeypatch, [BOX], {"box": ih("box", ip("api", "box"))})


# ---- US2: the launch path -------------------------------------------------


def test_a_remote_open_runs_the_remo_ide_path_in_order_and_forwards_once(env: Env) -> None:
    status = env.run()
    assert status["state"] == "ready", status
    assert env.order == [
        "ide_unavailable_reason",
        "status",
        "open_blocker",
        "open_editor",
        "ensure",
    ]
    [call] = env.open_calls
    assert (call["door"], call["mint"], call["recreate"]) == ("unix", True, False)
    [ensure] = env.pool.ensures
    assert (
        ensure["registry_key"],
        ensure["door_socket"],
        ensure["host_id"],
        ensure["project"],
    ) == ("ssh/box", SOCK, HID, "api")
    address = workstation.origin(LABEL, HID, 41234)
    assert status["address"] == address
    assert status["url"] == workstation.login_url(address, SECRET)


def test_the_login_url_is_released_once_then_forgotten(env: Env) -> None:
    launch_id = env.svc.launch(env.target(), "open", False)
    first = env.wait(launch_id)
    assert first["url"] is not None and SECRET in first["url"]
    again = env.svc.launch_status(launch_id)
    assert again is not None and again["state"] == "ready" and again["url"] is None
    assert again["address"] == first["address"] and SECRET not in str(again)
    job = env.svc._jobs[launch_id]
    assert job.url is None  # the secret is gone from memory, too


def test_a_local_open_uses_a_tcp_door_on_the_host_port_and_creates_no_forward(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    e = Env(
        monkeypatch,
        [LOCAL],
        {"local": ih("local", ip("app", "local"), type="local", transport="local")},
    )
    e.open_result = opened(door_socket=None, door_port=38123)
    e.status = ide_status(project="app", door_port=None)
    status = e.run(e.target("local", "app"))
    assert status["state"] == "ready", status
    [call] = e.open_calls
    assert call["door"].startswith("tcp:") and call["mint"] is True and call["recreate"] is False
    assert e.pool.ensures == [] and "ensure" not in e.order
    assert status["address"] == workstation.origin(LABEL, HID, 38123)


def test_a_local_open_reuses_the_running_doors_port(monkeypatch: pytest.MonkeyPatch) -> None:
    e = Env(
        monkeypatch,
        [LOCAL],
        {"local": ih("local", ip("app", "local"), type="local", transport="local")},
    )
    e.status = ide_status(project="app", door_port=38124)
    e.open_result = opened(door_socket=None, door_port=38124)
    e.run(e.target("local", "app"))
    assert e.open_calls[0]["door"] == "tcp:38124"


def test_a_second_open_of_the_same_target_while_running_returns_the_same_job(env: Env) -> None:
    env.gate = threading.Event()
    target = env.target()
    try:
        first = env.svc.launch(target, "open", False)
        second = env.svc.launch(target, "open", False)
        assert first == second
        assert env.svc.launch_status(first)["state"] == "running"  # type: ignore[index]
    finally:
        env.gate.set()
    env.wait(first)
    assert len(env.open_calls) == 1
    # once final, a new Open is a new job (the host call is idempotent)
    assert env.svc.launch(target, "open", False) != first


def test_two_simultaneous_opens_of_the_same_target_share_one_job(env: Env) -> None:
    # Both clicks pass the first "already running?" check before either job exists
    # (they meet inside the registry re-read); they must still get one job and one open.
    target = env.target()
    env.gate = threading.Event()
    barrier = threading.Barrier(2, timeout=5)
    real_read = env.svc._read_hosts

    def read_hosts() -> Any:
        barrier.wait()
        return real_read()

    env.svc._read_hosts = read_hosts
    ids: list[str] = []
    threads = [
        threading.Thread(target=lambda: ids.append(env.svc.launch(target, "open", False)))
        for _ in range(2)
    ]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
    finally:
        env.gate.set()
    assert len(ids) == 2 and ids[0] == ids[1]
    env.wait(ids[0])
    assert len(env.open_calls) == 1
    assert len(env.svc._jobs) == 1


def test_the_job_reports_its_stage_while_running(env: Env) -> None:
    env.gate = threading.Event()
    try:
        launch_id = env.svc.launch(env.target(), "open", False)
        deadline = time.monotonic() + 5
        while (
            env.svc.launch_status(launch_id)["stage"] != "opening" and time.monotonic() < deadline
        ):  # type: ignore[index]
            time.sleep(0.01)
        assert env.svc.launch_status(launch_id)["stage"] == "opening"  # type: ignore[index]
    finally:
        env.gate.set()
    assert env.wait(launch_id)["state"] == "ready"


def test_final_jobs_older_than_ten_minutes_are_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    e = Env(monkeypatch, [BOX], {"box": ih("box", ip("api", "box"))})
    e.svc._clock = lambda: now[0]
    launch_id = e.svc.launch(e.target(), "open", False)
    e.wait(launch_id)
    now[0] += 599
    assert e.svc.launch_status(launch_id) is not None
    now[0] += 2
    assert e.svc.launch_status(launch_id) is None


def test_an_unknown_launch_id_is_none(env: Env) -> None:
    assert env.svc.launch_status("l_" + "x" * 22) is None


def test_needs_recreate_is_refused_and_never_retried_with_recreate(env: Env) -> None:
    env.open_result = ide_mod.NeedsRecreate(
        "the dev container must be recreated to carry the editor's mounts."
    )
    status = env.run()
    assert status["state"] == "refused"
    assert (
        status["error"]["kind"] == "blocked"
        and status["error"]["next_step"] == "remo ide box -p api"
    )
    assert len(env.open_calls) == 1 and env.open_calls[0]["recreate"] is False
    assert env.pool.ensures == []


def test_a_stopped_container_proceeds_through_open_editor_without_a_host_start(env: Env) -> None:
    env.backend.results["box"] = ih("box", ip("api", "box", container="stopped"))
    env.status = ide_status(container="stopped", mounted=True)
    assert env.rows()[("box", "api")]["action"] == "start-and-open"
    status = env.run(env.target(), "start-and-open")
    assert status["state"] == "ready"
    assert env.hook_calls == [] and "run_pre_connect_hook" not in env.order
    assert env.open_calls[0]["recreate"] is False


def test_a_missing_login_secret_fails_without_a_forward(env: Env) -> None:
    env.open_result = opened(secret=None)
    status = env.run()
    assert status["state"] == "failed" and env.pool.ensures == []


def test_a_host_that_returns_no_socket_fails(env: Env) -> None:
    env.open_result = opened(door_socket=None, door_port=None)
    assert env.run()["state"] == "failed"


# ---- US3: re-resolution ---------------------------------------------------


def test_an_identifier_never_issued_is_unknown(env: Env) -> None:
    env.rows()
    with pytest.raises(UnknownTargetError):
        env.svc.launch("t_" + "Q" * 22, "open", False)
    assert env.open_calls == []


def test_an_identifier_from_a_previous_home_is_unknown(
    monkeypatch: pytest.MonkeyPatch, env: Env
) -> None:
    old = env.target()
    fresh = HomeService(
        collect=env.backend.collect, read_hosts=env.backend.read_hosts, forwards=env.pool
    )  # type: ignore[arg-type]
    with pytest.raises(UnknownTargetError):
        fresh.launch(old, "open", False)
    assert env.open_calls == []


def test_a_removed_registry_entry_refuses_with_target_changed(env: Env) -> None:
    target = env.target()
    env.backend.hosts = []
    with pytest.raises(TargetChangedError, match="no longer registered"):
        env.svc.launch(target, "open", False)
    assert env.open_calls == []


def test_a_reassigned_entry_refuses_with_target_changed(env: Env) -> None:
    target = env.target()
    env.backend.hosts = [KnownHost("ssh", "box", "203.0.113.9", "dev", access_mode="direct")]
    with pytest.raises(TargetChangedError, match="changed"):
        env.svc.launch(target, "open", False)
    assert env.open_calls == []


def test_a_project_that_left_the_host_is_a_changed_target(env: Env) -> None:
    env.status = ide_mod.ProjectNotFound("no such project: api")
    status = env.run()
    assert status["state"] == "refused"
    assert (
        status["error"]["kind"] == "target-changed"
        and status["error"]["next_step"] == "Refresh the list."
    )
    assert env.open_calls == []


# ---- US3: refusals name the CLI step and change nothing --------------------


def refused(status: dict[str, Any]) -> tuple[str, str | None]:
    assert status["state"] == "refused", status
    assert status["error"]["kind"] == "blocked"
    return status["error"]["message"], status["error"]["next_step"]


def test_an_ide_that_is_not_enabled_names_remo_ide(env: Env) -> None:
    env.status = ide_status(enabled=False)
    _, step = refused(env.run())
    assert step == "remo ide box -p api"
    assert env.open_calls == []


def test_old_host_tools_name_the_upgrade_command_and_upgrade_nothing(env: Env) -> None:
    env.reason = "its host tools are too old"
    message, step = refused(env.run())
    assert "too old" in message and step == "remo configure box"
    assert env.open_calls == []


def test_a_local_host_without_the_ide_names_remo_local_setup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    e = Env(
        monkeypatch,
        [LOCAL],
        {"local": ih("local", ip("app", "local"), type="local", transport="local")},
    )
    e.reason = "the browser editor is not installed on it"
    _, step = refused(e.run(e.target("local", "app")))
    assert step == "remo local setup"


def test_an_unsupported_runtime_names_deacon(env: Env) -> None:
    env.status = ide_status(runtime_supported=False)
    _, step = refused(env.run())
    assert step is not None and "--devcontainer-runtime deacon" in step


@pytest.mark.parametrize("container", ["running", "stopped"])
def test_a_container_that_needs_recreating_is_refused_not_recreated(
    env: Env, container: str
) -> None:
    env.status = ide_status(mounted=False, container=container)
    _, step = refused(env.run())
    assert step == "remo ide box -p api"
    assert env.open_calls == []


def test_a_project_without_a_dev_container_is_refused(env: Env) -> None:
    env.status = ide_status(devcontainer=False, mounted=None)
    message, step = refused(env.run())
    assert "no dev container" in message and step is not None and "remo ide box -p api" in step
    assert env.open_calls == []


@pytest.mark.parametrize(
    ("text", "step_has"),
    [
        ("ssh: Host key verification failed.", "remo shell box"),
        ("@@@ REMOTE HOST IDENTIFICATION HAS CHANGED! @@@", "remo shell box"),
        ("box@192.0.2.10: Permission denied (publickey).", "SSH key or agent"),
        ("ssh: connect to host 192.0.2.10 port 22: Connection timed out", "reachable"),
        ("ssh: Could not resolve hostname box", "registered address"),
    ],
)
def test_ssh_failures_are_classified_with_their_remedy(env: Env, text: str, step_has: str) -> None:
    env.status = OperationFailedError(text)
    message, step = refused(env.run())
    assert step is not None and step_has.lower() in step.lower()
    assert "box" in message and text not in message
    assert env.open_calls == []


def test_an_unclassified_failure_is_failed_not_blocked(env: Env) -> None:
    env.status = OperationFailedError("the host's listing is malformed")
    status = env.run()
    assert status["state"] == "failed" and status["error"]["kind"] == "failed"
    assert status["error"]["next_step"] and "remo doctor box" in status["error"]["next_step"]


def test_the_hosts_workspace_trust_refusal_is_blocked_with_the_trust_step(env: Env) -> None:
    env.open_result = OperationFailedError(
        "remo: reference CLI workspace is untrusted: /home/dev/projects/api. "
        "Review and approve it on the host (docs/workspace-trust.md)."
    )
    status = env.run()
    message, step = refused(status)
    assert step is not None and "docs/workspace-trust.md" in step
    assert env.open_calls[0]["recreate"] is False and env.pool.ensures == []


def test_any_other_host_failure_stays_failed(env: Env) -> None:
    env.open_result = OperationFailedError(
        "the door's socket path would be too long for a unix socket"
    )
    status = env.run()
    assert status["state"] == "failed" and status["error"]["kind"] == "failed"


def test_an_unexpected_exception_is_a_fixed_failure_without_its_text(env: Env) -> None:
    env.open_result = RuntimeError("Traceback /home/me/.ssh/secret-key")
    status = env.run()
    assert status["state"] == "failed"
    assert "RuntimeError" in status["error"]["message"] and "secret-key" not in str(status)


def test_every_message_is_sanitized(env: Env) -> None:
    env.status = OperationFailedError("boom ghp_abcdefghijklmnopqrstuvwxyz0123456789")
    status = env.run()
    assert "ghp_abcdefghijklmnopqrstuvwxyz0123456789" not in str(status)
    env.status = ide_status()
    env.open_result = PreconditionError("denied: ghp_abcdefghijklmnopqrstuvwxyz0123456789")
    assert "ghp_abcdefghijklmnopqrstuvwxyz0123456789" not in str(env.run())


def test_a_refused_launch_changes_nothing_on_the_registry(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    import remo_cli.core.registry as registry

    for name in ("write_registry", "add_host", "remove_host", "update_host", "mutate_registry"):
        if hasattr(registry, name):
            monkeypatch.setattr(
                registry, name, lambda *a, _n=name, **k: pytest.fail(f"registry writer {_n}")
            )
    env.status = ide_status(enabled=False)
    refused(env.run())


# ---- US3: starting a stopped host needs consent ---------------------------


def startable_provider(name: str, *, cost_notice: str | None, start_command: bool = False):  # noqa: ANN201
    from remo_cli.core.provider_registry import (
        CommandSpec,
        ConnectionSpec,
        NameFormat,
        ProviderDescriptor,
        temporary_registration,
    )

    descriptor = ProviderDescriptor(
        type_name=name,
        display_name=name,
        default_instance_name="",
        name_format=NameFormat.FLAT,
        registry_fields=(),
        connection=ConnectionSpec(state_hook="x.state", pre_connect_hook="x.start"),
        implementation="remo_cli.providers._nonexistent",
        cost_notice=cost_notice,
        extra_commands=(CommandSpec("start", "Start", "start_it"),) if start_command else (),
    )
    return temporary_registration(descriptor)


def stopped_env(
    monkeypatch: pytest.MonkeyPatch, type_: str, *, billable: bool, startable: bool = True
) -> Env:
    host = KnownHost(type_, "vm1", "192.0.2.50", "remo")
    result = ih(
        "vm1", ip("api", "vm1"), type=type_, state="stopped", startable=startable, billable=billable
    )
    return Env(monkeypatch, [host], {"vm1": result})


def test_starting_a_stopped_billable_host_needs_consent_and_starts_nothing_without_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with startable_provider("bill042", cost_notice="Running instances bill per hour."):
        e = stopped_env(monkeypatch, "bill042", billable=True)
        row = e.rows()[("vm1", "api")]
        assert row["action"] == "start-and-open"
        with pytest.raises(ConsentRequiredError) as raised:
            e.svc.launch(row["target"], "start-and-open", False)
        assert raised.value.cost_notice == "Running instances bill per hour."
        # The shared gate's words (#379), the same ones every surface uses.
        from remo_cli.core.start_consent import consent_message
        from remo_cli.providers.home import CONFIRM_IN_PAGE

        assert str(raised.value) == consent_message("vm1", CONFIRM_IN_PAGE)
        assert e.hook_calls == [] and e.open_calls == [] and e.order == []


def test_with_confirmation_the_host_starts_once_and_the_open_uses_the_refreshed_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with startable_provider("bill042", cost_notice="Running instances bill per hour."):
        e = stopped_env(monkeypatch, "bill042", billable=True)
        refreshed = KnownHost("bill042", "vm1", "198.51.100.7", "remo")
        e.hook_result = refreshed
        status = e.run(e.rows()[("vm1", "api")]["target"], "start-and-open", True)
        assert status["state"] == "ready", status
        assert e.order[:3] == ["run_pre_connect_hook", "ide_unavailable_reason", "status"]
        assert len(e.hook_calls) == 1
        assert e.status_hosts == [refreshed] and e.open_calls[0]["host"] == refreshed
        assert e.pool.ensures[0]["host"] == refreshed


def test_a_non_billable_startable_host_starts_without_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with startable_provider("free042", cost_notice=None):
        e = stopped_env(monkeypatch, "free042", billable=False)
        status = e.run(e.rows()[("vm1", "api")]["target"], "start-and-open", False)
        assert status["state"] == "ready" and len(e.hook_calls) == 1


def test_open_on_a_stopped_host_is_refused_with_the_start_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with startable_provider("bill042", cost_notice="bills", start_command=True):
        e = stopped_env(monkeypatch, "bill042", billable=True)
        _, step = refused(e.run(e.rows()[("vm1", "api")]["target"], "open", True))
        assert step == "remo bill042 start vm1"
        assert e.hook_calls == [] and e.open_calls == []


def test_a_stopped_host_whose_provider_cannot_start_is_never_offered_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with startable_provider("nostart042", cost_notice=None):
        e = stopped_env(monkeypatch, "nostart042", billable=False, startable=False)
        row = e.rows()[("vm1", "api")]
        assert row["action"] == "blocked" and row["next_step"] == "remo shell vm1"
        _, step = refused(e.run(row["target"], "start-and-open", True))
        assert step == "remo shell vm1" and e.hook_calls == []


def test_the_declined_step_is_remo_type_start_when_the_provider_declares_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with startable_provider("withstart042", cost_notice=None, start_command=True):
        e = stopped_env(monkeypatch, "withstart042", billable=False, startable=False)
        assert e.rows()[("vm1", "api")]["next_step"] == "remo withstart042 start vm1"


def state_only_provider(name: str):  # noqa: ANN201
    """A provider that reports a stopped host but cannot start one (#378)."""
    from remo_cli.core.provider_registry import (
        ConnectionSpec,
        NameFormat,
        ProviderDescriptor,
        temporary_registration,
    )

    return temporary_registration(
        ProviderDescriptor(
            type_name=name,
            display_name=name,
            default_instance_name="",
            name_format=NameFormat.FLAT,
            registry_fields=(),
            connection=ConnectionSpec(state_hook="x.state"),
            implementation="remo_cli.providers._nonexistent",
            cost_notice="bills while it exists",
        )
    )


def test_a_stopped_host_of_a_state_only_provider_is_stopped_without_start_or_a_false_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with state_only_provider("stateonly042"):
        e = stopped_env(monkeypatch, "stateonly042", billable=True, startable=False)
        row = e.rows()[("vm1", "api")]
        assert row["action"] == "blocked"
        assert "stopped" in row["reason"] and "provider's own tools" in row["reason"]
        # `remo shell` would not start it: no step is named rather than a wrong one.
        assert row["next_step"] is None
        host = next(h for h in settled(e.svc)["hosts"] if h["name"] == "vm1")
        assert host["state"] == "stopped" and host["next_step"] is None
        for action in ("start-and-open", "open"):
            message, step = refused(e.run(row["target"], action, True))
            assert "stopped" in message and step is None
        assert e.hook_calls == [] and e.open_calls == [] and e.order == []


def test_a_start_the_provider_refuses_is_a_refused_job(monkeypatch: pytest.MonkeyPatch) -> None:
    with startable_provider("bill042", cost_notice=None):
        e = stopped_env(monkeypatch, "bill042", billable=False)
        e.hook_result = PreconditionError("the instance is stopping; try again in a minute")
        status = e.run(e.rows()[("vm1", "api")]["target"], "start-and-open", True)
        assert status["state"] == "refused" and "stopping" in status["error"]["message"]
        assert e.open_calls == []


# ---- secrets and shutdown (FR-033, FR-044, FR-046) ------------------------


def test_the_editor_secret_never_reaches_output_inventory_or_disk(
    env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("REMO_HOME", str(tmp_path / "remo"))
    before = {p for p in tmp_path.rglob("*")}
    status = env.run()
    assert SECRET in status["url"]
    import json

    assert SECRET not in json.dumps(env.svc.inventory())
    assert SECRET not in json.dumps(env.svc.launch_status(status["launch"]))
    out = capsys.readouterr()
    assert SECRET not in out.out and SECRET not in out.err
    assert {p for p in tmp_path.rglob("*")} == before


def test_shutdown_closes_the_pool_once_and_waits_only_the_grace_for_a_launch(env: Env) -> None:
    env.gate = threading.Event()
    env.pool.summary = {"box": ["api"]}
    try:
        env.svc.launch(env.target(), "open", False)
        time.sleep(0.05)
        started = time.monotonic()
        assert env.svc.shutdown(grace_s=0.3) == {"box": ["api"]}
        assert 0.25 <= time.monotonic() - started < 2
        assert env.pool.closed == 1
    finally:
        env.gate.set()


def test_shutdown_with_no_launch_in_flight_returns_at_once(env: Env) -> None:
    env.rows()
    started = time.monotonic()
    env.svc.shutdown()
    assert time.monotonic() - started < 1 and env.pool.closed == 1


def test_a_finishing_launch_is_let_finish_within_the_grace(env: Env) -> None:
    env.gate = threading.Event()
    threading.Timer(0.2, env.gate.set).start()
    env.svc.launch(env.target(), "open", False)
    started = time.monotonic()
    env.svc.shutdown(grace_s=5)
    assert time.monotonic() - started < 2
    assert len(env.pool.ensures) == 1  # the launch completed


def test_no_new_launch_or_discovery_after_shutdown(env: Env) -> None:
    target = env.target()
    env.svc.shutdown(grace_s=0.1)
    with pytest.raises(OperationFailedError):
        env.svc.launch(target, "open", False)
    assert env.svc.refresh() is False
