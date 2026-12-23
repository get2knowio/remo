"""The host inventory behind `remo list` (spec 039 US3: FR-020..FR-026, FR-033)."""

from __future__ import annotations

import dataclasses
import json
import os
import threading
import time
from pathlib import Path

import pytest

from remo_cli.core import inventory as inv
from remo_cli.core.inventory import HostNeedsUpgrade, Observation, collect_inventory
from remo_cli.core.provider_registry import get_descriptor
from remo_cli.models.host import KnownHost

BOX = KnownHost("ssh", "box", "192.0.2.10", "dev", access_mode="direct")
OTHER = KnownHost("ssh", "other", "192.0.2.11", "dev", access_mode="direct")
LOCAL = KnownHost("local", "local", "localhost", "me")
NUC = KnownHost("incus", "nuc/dev1", "10.0.0.5", "remo")

T0 = "2026-12-16T10:00:00Z"
T1 = "2026-12-16T11:00:00Z"


def _obs(*projects, ide=inv.IDE_UNAVAILABLE) -> Observation:
    return Observation(host_tools_version="4.4.2", ide=ide, projects=tuple(projects))


def _probe(table):
    def probe(host, timeout):
        outcome = table[host.name]
        if isinstance(outcome, BaseException):
            raise outcome
        if callable(outcome):
            return outcome()
        return outcome

    return probe


@pytest.fixture
def cache(tmp_path: Path) -> Path:
    return tmp_path / "inventory-cache.json"


def _collect(hosts, cache, table, *, now=T1, **kw):
    return collect_inventory(hosts, cache_file=cache, probe=_probe(table), now=lambda: now, **kw)


def test_reachable_unreachable_and_needs_upgrade(cache):
    result = _collect(
        [BOX, OTHER, LOCAL],
        cache,
        {
            "box": _obs(("app", 2), ("api", None)),
            "other": OSError("ssh: connect to host 192.0.2.11 port 22: Connection refused"),
            "local": HostNeedsUpgrade("host tools cannot list projects"),
        },
    )
    box, other, local = result.hosts
    assert (box.state, box.transport, box.observed_at) == ("reachable", "direct", T1)
    assert [(p.name, p.terminals, p.freshness) for p in box.projects] == [
        ("app", 2, "live"),
        ("api", None, "live"),
    ]
    assert other.state == "unreachable" and "Connection refused" in other.error
    assert other.remedy == "check that the host is running and reachable: remo doctor other"
    assert (local.state, local.transport) == ("needs-upgrade", "local")
    assert local.remedy == "remo local setup"


def test_stale_projects_come_from_the_last_observation(cache):
    _collect([BOX], cache, {"box": _obs(("app", 1), ide=inv.IDE_AVAILABLE)}, now=T0)
    result = _collect([BOX], cache, {"box": TimeoutError("SSH timed out after 5s")})
    [box] = result.hosts
    assert box.state == "unreachable"
    assert [(p.name, p.freshness, p.observed_at) for p in box.projects] == [("app", "stale", T0)]
    assert box.observed_at == T0 and box.ide == inv.IDE_AVAILABLE


def test_offline_makes_no_probe_and_marks_cached(cache):
    _collect([BOX], cache, {"box": _obs(("app", 1))}, now=T0)

    def boom(host, timeout):
        raise AssertionError("offline must not probe")

    result = collect_inventory(
        [BOX, OTHER], cache_file=cache, offline=True, probe=boom, now=lambda: T1
    )
    box, other = result.hosts
    assert box.state == other.state == "not-probed"
    assert [(p.name, p.freshness) for p in box.projects] == [("app", "cached")]
    assert other.projects == []


def test_a_slow_host_is_bounded_and_does_not_hold_up_the_others(cache):
    release = threading.Event()

    def slow():
        release.wait(30)
        return _obs()

    started = time.monotonic()
    try:
        result = _collect([BOX, OTHER], cache, {"box": slow, "other": _obs(("x", 0))}, timeout=0.5)
    finally:
        release.set()
    elapsed = time.monotonic() - started
    assert elapsed < 0.5 + inv.DEADLINE_SLACK_S + 1.0
    box, other = result.hosts
    assert box.state == "unreachable" and box.error == "no answer within 0.5s"
    assert other.state == "reachable"


def test_many_slow_hosts_do_not_delay_the_others_probes(cache):
    """Every host is asked at the start: a host listed after many slow ones
    is not queued behind them (FR-022)."""
    release = threading.Event()
    slow_hosts = [KnownHost("ssh", f"slow{i}", "192.0.2.20", "dev") for i in range(20)]
    table = {}
    for h in slow_hosts:
        # A real probe can take up to its timeout plus a second.
        table[h.name] = lambda: (release.wait(1.9), _obs())[1]

    def quick():
        time.sleep(1.2)  # two remote commands over a distant link
        return _obs(("app", 1))

    table["box"] = quick
    try:
        result = _collect([*slow_hosts, BOX], cache, table, timeout=1.0)
    finally:
        release.set()
    assert result.hosts[-1].state == "reachable"


def test_a_host_never_asked_says_so(cache, monkeypatch):
    monkeypatch.setattr(inv, "MAX_CONCURRENT_PROBES", 1)
    release = threading.Event()
    try:
        result = _collect(
            [BOX, OTHER],
            cache,
            {"box": lambda: (release.wait(30), _obs())[1], "other": _obs()},
            timeout=0.2,
        )
    finally:
        release.set()
    box, other = result.hosts
    assert box.error == "no answer within 0.2s"
    assert other.state == "unreachable" and other.error.startswith("not asked")


def test_corrupt_cache_warns_and_is_ignored(cache):
    cache.write_text("{broken")
    warnings: list[str] = []
    result = _collect([BOX], cache, {"box": TimeoutError("x")}, warn=warnings.append)
    assert result.hosts[0].projects == []
    assert len(warnings) == 1 and "Ignoring the inventory cache" in warnings[0]


def test_cache_schema_mismatch_is_ignored(cache):
    cache.write_text(json.dumps({"schema": 99, "hosts": {}}))
    assert inv.load_cache(cache) == {}


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes")
def test_cache_is_written_private_and_separate_from_the_registry(cache):
    _collect([BOX], cache, {"box": _obs(("app", 1))})
    data = json.loads(cache.read_text())
    assert data["schema"] == 1 and "ssh/box" in data["hosts"]
    assert (cache.stat().st_mode & 0o777) == 0o600
    assert cache.name != "registry.json"


def test_same_named_projects_on_two_hosts_stay_distinct(cache):
    result = _collect([BOX, OTHER], cache, {"box": _obs(("app", 1)), "other": _obs(("app", 3))})
    pairs = [(p.host, p.name, p.terminals) for h in result.hosts for p in h.projects]
    assert pairs == [("box", "app", 1), ("other", "app", 3)]
    assert inv.cached_project_names("box", path=cache) == ["app"]


def test_cached_project_names_for_a_host_scoped_short_name(cache):
    _collect([NUC], cache, {"nuc/dev1": _obs(("svc", 1))})
    assert inv.cached_project_names("dev1", path=cache) == ["svc"]
    assert inv.cached_project_names("nuc/dev1", path=cache) == ["svc"]
    assert inv.cached_project_names("nope", path=cache) == []


def test_billable_follows_the_descriptor_cost_notice(cache, monkeypatch):
    assert _collect([NUC], cache, {"nuc/dev1": _obs()}).hosts[0].billable is False
    billed = dataclasses.replace(get_descriptor("incus"), cost_notice="bills")
    monkeypatch.setattr("remo_cli.core.provider_registry.get_descriptor", lambda name: billed)
    assert _collect([NUC], cache, {"nuc/dev1": _obs()}).hosts[0].billable is True
    assert _collect([BOX], cache, {"box": _obs()}).hosts[0].billable is False


def test_to_dict_and_text(cache):
    result = _collect([BOX], cache, {"box": _obs(("app", 2))}, unlisted_entries=2)
    doc = result.to_dict()
    assert doc["unlisted_entries"] == 2
    assert doc["hosts"][0]["projects"][0] == {
        "name": "app",
        "host": "box",
        "terminals": 2,
        "freshness": "live",
        "observed_at": T1,
        "container": "unknown",
        "ide_enabled": None,
    }
    assert doc["hosts"][0]["startable"] is False
    text = inv.render_text(result)
    assert "box  [ssh, direct]  reachable" in text and "app  terminals: 2" in text
    assert "provider types that are not installed" in text


def test_unknown_type_entries_are_rows_with_the_install_remedy(cache):
    """#350, FR-023: an entry whose provider type is not installed is a row in
    state unknown-type, never probed or cached; the count stays additive."""
    seen = []
    probe_calls = []

    def probe(host, timeout):
        probe_calls.append(host.name)
        return _obs(("app", 1))

    result = collect_inventory(
        [BOX],
        cache_file=cache,
        probe=probe,
        now=lambda: T1,
        unlisted_entries=1,
        unknown_types=[("far", "future")],
        on_host=lambda h: seen.append((h.name, h.state)),
    )
    box, far = result.hosts
    assert box.state == "reachable"
    assert (far.name, far.type, far.state, far.transport) == ("far", "future", "unknown-type", "unknown")
    assert far.remedy == "install the provider plugin, see remo providers"
    assert far.projects == [] and far.billable is False
    assert probe_calls == ["box"]
    assert seen == [("box", "reachable"), ("far", "unknown-type")]
    assert "future/far" not in json.loads(cache.read_text())["hosts"]
    doc = result.to_dict()
    assert doc["unlisted_entries"] == 1
    assert doc["hosts"][1]["state"] == "unknown-type"
    text = inv.render_text(result)
    assert "far  [future, unknown]  unknown-type" in text
    assert "→ install the provider plugin, see remo providers" in text
    # Every unlisted entry is a row: no extra summary line.
    assert "provider types that are not installed" not in text


@pytest.mark.parametrize("offline", [True, False])
def test_unknown_type_rows_with_no_other_hosts_and_offline(cache, offline):
    result = _collect([], cache, {}, offline=offline, unlisted_entries=1, unknown_types=[("far", "future")])
    assert [(h.name, h.state) for h in result.hosts] == [("far", "unknown-type")]
    assert "No hosts registered" not in inv.render_text(result)


def test_empty_registry_text():
    assert "remo local setup" in inv.render_text(inv.Inventory(T1, []))


# --- the default probe is read-only ----------------------------------------------


def test_default_probe_uses_only_capabilities_and_projects_list(mocker):
    from remo_cli.models.capability import RemoteCapability

    caps = RemoteCapability.from_dict(
        {
            "protocol_version": 1,
            "host_tools_version": "4.4.2",
            "projects_root": "/p",
            "operations": ["projects.list"],
        }
    )
    mocker.patch(
        "remo_cli.core.host_access.get_host_access"
    ).return_value.command_prefix.return_value = ["ssh", "box"]
    mocker.patch("remo_cli.core.remo_host_client.get_capabilities", return_value=caps)
    run = mocker.patch(
        "remo_cli.core.remo_host_client.run_remo_host_json",
        return_value={"projects": [{"name": "app", "terminals": 1}]},
    )
    hook = mocker.patch("remo_cli.core.ssh.run_pre_connect_hook")
    obs = inv.default_probe(BOX, 5)
    assert obs.projects == (("app", 1, "unknown", None),)
    verbs = [c.args[1] for c in run.call_args_list]
    assert verbs == ["projects list"]
    hook.assert_not_called()


@pytest.mark.parametrize("rc", [2, 4, 127])
def test_default_probe_old_tools_need_upgrade(mocker, rc):
    from remo_cli.core.remo_host_client import RemoHostCommandError

    mocker.patch("remo_cli.core.host_access.get_host_access")
    mocker.patch(
        "remo_cli.core.remo_host_client.get_capabilities",
        side_effect=RemoHostCommandError(rc, "nope", verb="capabilities"),
    )
    with pytest.raises(HostNeedsUpgrade):
        inv.default_probe(BOX, 5)


# ---------------------------------------------------------------------------
# spec 042: container state, IDE marker, on_host, stopped hosts
# ---------------------------------------------------------------------------


def test_container_and_ide_fields_are_parsed_from_the_probe(cache):
    obs = _obs(
        inv.ObservedProject("app", 2, "running", True),
        inv.ObservedProject("api", None, "stopped", False),
        ("old", 1),  # a plain two-field tuple
    )
    [box] = _collect([BOX], cache, {"box": obs}).hosts
    assert [(p.name, p.container, p.ide_enabled) for p in box.projects] == [
        ("app", "running", True),
        ("api", "stopped", False),
        ("old", "unknown", None),
    ]


def test_an_unknown_container_value_reads_as_unknown(cache):
    obs = _obs(inv.ObservedProject("app", 0, "weird", None))
    [box] = _collect([BOX], cache, {"box": obs}).hosts
    assert box.projects[0].container == "unknown"


def test_the_cache_round_trips_both_new_keys(cache):
    _collect([BOX], cache, {"box": _obs(inv.ObservedProject("app", 1, "absent", True))}, now=T0)
    stored = json.loads(cache.read_text())["hosts"]["ssh/box"]["projects"]
    assert stored == [{"name": "app", "terminals": 1, "container": "absent", "ide": True}]
    [box] = _collect([BOX], cache, {"box": OSError("down")}).hosts
    assert [(p.name, p.container, p.ide_enabled, p.freshness) for p in box.projects] == [
        ("app", "absent", True, "stale")
    ]


def test_an_old_cache_without_the_new_keys_still_loads(cache):
    cache.write_text(
        json.dumps(
            {
                "schema": 1,
                "hosts": {
                    "ssh/box": {
                        "observed_at": T0,
                        "host_tools_version": "4.4.2",
                        "ide": "available",
                        "projects": [{"name": "app", "terminals": 1}],
                    }
                },
            }
        )
    )
    [box] = _collect([BOX], cache, {"box": OSError("down")}).hosts
    assert [(p.container, p.ide_enabled) for p in box.projects] == [("unknown", None)]


def test_a_malformed_cached_value_reads_as_unknown(cache):
    cache.write_text(
        json.dumps(
            {
                "schema": 1,
                "hosts": {"ssh/box": {"projects": [{"name": "app", "container": 7, "ide": "yes"}]}},
            }
        )
    )
    [box] = _collect([BOX], cache, {"box": OSError("down")}).hosts
    assert (box.projects[0].container, box.projects[0].ide_enabled) == ("unknown", None)


def test_on_host_is_called_once_per_host_in_completion_order(cache):
    gate = threading.Event()

    def slow():
        gate.wait(5)
        return _obs(("s", 0))

    seen: list[tuple[str, str]] = []

    def on_host(h):
        seen.append((h.name, h.state))
        if h.name == "other":
            gate.set()

    table = {
        "box": slow,
        "other": _obs(("x", 0)),
        "local": HostNeedsUpgrade("old"),
    }
    _collect([BOX, OTHER, LOCAL], cache, table, on_host=on_host, timeout=3)
    assert sorted(seen) == [("box", "reachable"), ("local", "needs-upgrade"), ("other", "reachable")]
    assert seen.index(("other", "reachable")) < seen.index(("box", "reachable"))


def test_on_host_gets_unreachable_and_not_asked_results(cache, monkeypatch):
    monkeypatch.setattr(inv, "MAX_CONCURRENT_PROBES", 1)
    release = threading.Event()
    seen = {}
    try:
        _collect(
            [BOX, OTHER],
            cache,
            {"box": lambda: release.wait(30), "other": _obs()},
            on_host=lambda h: seen.__setitem__(h.name, (h.state, h.error)),
            timeout=0.5,
        )
    finally:
        release.set()
    assert seen["box"] == ("unreachable", "no answer within 0.5s")
    assert seen["other"][0] == "unreachable" and "not asked" in seen["other"][1]


def test_on_host_is_not_required_and_a_failing_callback_never_breaks_discovery(cache):
    warnings = []

    def boom(h):
        raise RuntimeError("ui bug")

    result = _collect([BOX], cache, {"box": _obs(("a", 0))}, on_host=boom, warn=warnings.append)
    assert result.hosts[0].state == "reachable"
    assert any("ui bug" in w for w in warnings)
    assert _collect([BOX], cache, {"box": _obs(("a", 0))}).hosts[0].state == "reachable"


def test_offline_calls_on_host_too(cache):
    seen = []
    collect_inventory([BOX], cache_file=cache, offline=True, on_host=lambda h: seen.append(h.name))
    assert seen == ["box"]


@pytest.fixture
def state_hook(monkeypatch):
    """Patch the provider's state query: a dict host name -> answer or callable."""
    answers: dict[str, object] = {}
    calls: list[str] = []

    def fake(host):
        calls.append(host.name)
        answer = answers.get(host.name, "unknown")
        if callable(answer):
            return answer()
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr("remo_cli.core.ssh.run_state_hook", fake)
    return answers, calls


def test_a_silent_host_whose_provider_says_stopped_is_stopped(cache, state_hook):
    answers, calls = state_hook
    answers["box"] = "stopped"
    [box] = _collect([BOX], cache, {"box": OSError("timed out")}).hosts
    assert box.state == "stopped"
    assert calls == ["box"]


@pytest.mark.parametrize("answer", ["running", "unknown", RuntimeError("no creds")])
def test_any_other_state_answer_leaves_the_host_unreachable(cache, state_hook, answer):
    answers, _ = state_hook
    answers["box"] = answer
    [box] = _collect([BOX], cache, {"box": OSError("timed out")}).hosts
    assert box.state == "unreachable" and box.error == "timed out"


def test_the_state_query_is_not_asked_of_a_host_that_answered(cache, state_hook):
    _, calls = state_hook
    _collect([BOX, OTHER], cache, {"box": _obs(), "other": HostNeedsUpgrade("old")})
    assert calls == []


def test_a_state_hook_still_running_at_the_deadline_is_abandoned(cache, state_hook):
    answers, _ = state_hook
    release = threading.Event()
    answers["box"] = lambda: release.wait(30) and "stopped"
    started = time.monotonic()
    try:
        [box] = _collect([BOX], cache, {"box": OSError("timed out")}, timeout=0.5).hosts
    finally:
        release.set()
    assert time.monotonic() - started < 0.5 + inv.DEADLINE_SLACK_S + 1.0
    assert box.state == "unreachable"


def test_startable_needs_both_the_state_hook_and_the_pre_connect_hook():
    from remo_cli.core.provider_registry import (
        ConnectionSpec,
        NameFormat,
        ProviderDescriptor,
        temporary_registration,
    )

    def descriptor(name, **connection):
        return ProviderDescriptor(
            type_name=name,
            display_name=name,
            default_instance_name="",
            name_format=NameFormat.FLAT,
            registry_fields=(),
            connection=ConnectionSpec(**connection),
            implementation="remo_cli.providers._nonexistent",
        )

    cases = {
        "both042": ({"state_hook": "a.b", "pre_connect_hook": "a.c"}, True),
        "state042": ({"state_hook": "a.b"}, False),
        "start042": ({"pre_connect_hook": "a.c"}, False),
        "none042": ({}, False),
    }
    for name, (connection, expected) in cases.items():
        with temporary_registration(descriptor(name, **connection)):
            assert inv._startable(KnownHost(name, "x", "h", "u")) is expected
    assert inv._startable(BOX) is False  # the ssh pseudo-type


def test_the_inventory_marks_startable_hosts(cache):
    result = _collect([BOX], cache, {"box": _obs()})
    assert result.hosts[0].startable is False


def test_the_probe_asks_only_capabilities_and_projects_list_and_never_a_hook(monkeypatch):
    from remo_cli.core import host_access, remo_host_client, ssh

    calls: list[str] = []

    class Caps:
        operations = ("projects.list", "ide.open")
        host_tools_version = "4.4.2"

    class Access:
        def command_prefix(self, host, batch=False):
            return ["ssh"]

    monkeypatch.setattr(host_access, "get_host_access", lambda host: Access())
    monkeypatch.setattr(remo_host_client, "get_capabilities", lambda prefix, timeout: calls.append("capabilities") or Caps())
    monkeypatch.setattr(
        remo_host_client,
        "run_remo_host_json",
        lambda prefix, verb, timeout: calls.append(verb)
        or {"projects": [{"name": "a", "terminals": 1, "container": "stopped", "ide": True}, {"name": "b"}]},
    )
    monkeypatch.setattr(ssh, "run_pre_connect_hook", lambda host: pytest.fail("a pre-connect hook ran"))
    monkeypatch.setattr(ssh, "run_state_hook", lambda host: pytest.fail("the state hook ran for a host that answered"))
    obs = inv.default_probe(BOX, 5.0)
    assert calls == ["capabilities", "projects list"]
    assert [tuple(p) for p in obs.projects] == [("a", 1, "stopped", True), ("b", None, "unknown", None)]


def test_render_text_shows_stopped_hosts_and_the_container_state(cache, state_hook):
    answers, _ = state_hook
    answers["other"] = "stopped"
    result = _collect(
        [BOX, OTHER],
        cache,
        {"box": _obs(inv.ObservedProject("app", 1, "running", True), ("old", 0)), "other": OSError("x")},
    )
    text = inv.render_text(result)
    assert "other  [ssh, direct]  stopped" in text
    assert "container: running" in text
    old_line = next(line for line in text.splitlines() if line.strip().startswith("old"))
    assert "container" not in old_line


# #381: the state query runs alongside the probe, not after it fails


def _stateful_descriptor(name):
    """A provider declaring a state query and a start step (no provider literal)."""
    from remo_cli.core.provider_registry import ConnectionSpec, NameFormat, ProviderDescriptor

    return ProviderDescriptor(
        type_name=name,
        display_name=name,
        default_instance_name="",
        name_format=NameFormat.FLAT,
        registry_fields=(),
        connection=ConnectionSpec(state_hook="a.state", pre_connect_hook="a.start"),
        implementation="remo_cli.providers._nonexistent",
    )


@pytest.fixture
def stateful(monkeypatch):
    """A registered stateful provider type and a host of it."""
    from remo_cli.core.provider_registry import temporary_registration

    with temporary_registration(_stateful_descriptor("cloud381")):
        yield KnownHost("cloud381", "vm", "198.51.100.7", "dev", access_mode="direct")


def test_declares_state_hook_reads_the_descriptor_only(stateful):
    from remo_cli.core.ssh import declares_state_hook

    assert declares_state_hook(stateful) is True  # "a.state" is never imported
    assert declares_state_hook(BOX) is False  # the ssh pseudo-type
    assert declares_state_hook(KnownHost("nosuch381", "x", "h", "u")) is False


def test_a_hanging_probe_of_a_stopped_instance_is_reported_stopped(cache, state_hook, stateful):
    """A stopped instance reached by direct SSH: the probe hangs past the
    deadline, but the state query asked alongside it said stopped (#381)."""
    answers, calls = state_hook
    answers["vm"] = "stopped"
    release = threading.Event()
    started = time.monotonic()
    try:
        [vm] = _collect(
            [stateful], cache, {"vm": lambda: (release.wait(30), _obs())[1]}, timeout=0.5
        ).hosts
    finally:
        release.set()
    assert time.monotonic() - started < 0.5 + inv.DEADLINE_SLACK_S + 1.0
    assert vm.state == "stopped" and vm.error == "the instance is stopped"
    assert vm.startable is True  # so Home offers "Start and open"
    assert calls == ["vm"]


def test_a_probe_that_fails_at_its_timeout_leaves_no_slack_to_spare(cache, state_hook, stateful, monkeypatch):
    """The probe fails only at its full timeout; a state query that needs more
    than the deadline slack still answers in time, because it started with the
    probe (#381). Asked after the failure, it would miss the deadline."""
    monkeypatch.setattr(inv, "DEADLINE_SLACK_S", 0.2)
    answers, _ = state_hook
    answers["vm"] = lambda: (time.sleep(0.4), "stopped")[1]

    def probe_times_out():
        time.sleep(0.5)
        raise OSError("ssh: connect to host 198.51.100.7 port 22: Operation timed out")

    [vm] = _collect([stateful], cache, {"vm": probe_times_out}, timeout=0.5).hosts
    assert vm.state == "stopped"


@pytest.mark.parametrize("answer", ["running", "unknown", RuntimeError("no creds")])
def test_a_hanging_probe_with_any_other_state_stays_unreachable(cache, state_hook, stateful, answer):
    answers, _ = state_hook
    answers["vm"] = answer
    release = threading.Event()
    try:
        [vm] = _collect(
            [stateful], cache, {"vm": lambda: (release.wait(30), _obs())[1]}, timeout=0.3
        ).hosts
    finally:
        release.set()
    assert vm.state == "unreachable" and vm.error == "no answer within 0.3s"


def test_a_host_that_answers_is_reachable_whatever_the_state_query_says(cache, state_hook, stateful):
    answers, _ = state_hook
    answers["vm"] = "stopped"
    [vm] = _collect([stateful], cache, {"vm": _obs(("app", 1))}).hosts
    assert vm.state == "reachable"
    assert [p.name for p in vm.projects] == ["app"]


def test_a_slow_state_query_never_holds_up_the_page(cache, state_hook, stateful):
    answers, _ = state_hook
    release = threading.Event()
    answers["vm"] = lambda: release.wait(30) and "stopped"
    started = time.monotonic()
    try:
        [vm] = _collect([stateful], cache, {"vm": _obs()}, timeout=0.3).hosts
        assert vm.state == "reachable"
        assert time.monotonic() - started < 1.0  # not the query's 30 s
    finally:
        release.set()
