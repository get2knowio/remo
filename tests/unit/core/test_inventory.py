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
    }
    text = inv.render_text(result)
    assert "box  [ssh, direct]  reachable" in text and "app  terminals: 2" in text
    assert "provider types that are not installed" in text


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
    assert obs.projects == (("app", 1),)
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
