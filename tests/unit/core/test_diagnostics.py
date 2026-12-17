"""`remo doctor`'s checks (spec 039 US2: FR-010..FR-014).

Each induced fault must be reported with a remedy; planted secrets must not
appear anywhere in the report; and doctor must never configure, start,
register or write anything.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from remo_cli.core import diagnostics as d
from remo_cli.core.diagnostics import CheckStatus, DoctorReport, HostSeams
from remo_cli.core.remo_host_client import IncompatibleProtocolError, RemoHostCommandError
from remo_cli.core.ssh import HostToolsProbe
from remo_cli.models.capability import RemoteCapability
from remo_cli.models.host import KnownHost
from remo_cli.models.host_stats import HostStats
from tests.conftest import seed_registry

HOST = KnownHost("ssh", "box", "192.0.2.10", "dev", access_mode="direct")
GIB = 1024**3


def _caps(**overrides) -> RemoteCapability:
    data = {
        "protocol_version": 1,
        "host_tools_version": "4.4.2",
        "projects_root": "/home/dev/projects",
        "operations": ["capabilities", "host.stats", "projects.list"],
        "tmux": True,
        "docker": True,
    }
    data.update(overrides)
    return RemoteCapability.from_dict(data)


def _stats(avail: int = 50 * GIB, size: int = 100 * GIB) -> HostStats:
    return HostStats.from_dict(
        {
            "protocol_version": 1,
            "disks": [
                {"mount": "/", "size_bytes": size, "used_bytes": size - avail, "avail_bytes": avail}
            ],
        }
    )


def _seams(probe=None, caps=None, stats=None) -> HostSeams:
    def as_fn(value, default):
        if callable(value):
            return value
        result = default if value is None else value
        return lambda host, timeout: result

    return HostSeams(
        probe=as_fn(probe, HostToolsProbe(version="4.4.2")),
        capabilities=as_fn(caps, _caps()),
        stats=as_fn(stats, _stats()),
    )


def _by_suffix(checks, suffix):
    [check] = [c for c in checks if c.id.endswith(f".{suffix}")]
    return check


def _host(seams, local_version="4.4.2"):
    return d.run_host_checks(HOST, local_version=local_version, timeout=1, seams=seams)


# --- a healthy host ------------------------------------------------------------


def test_healthy_host_is_all_ok_with_ids_and_scope():
    checks = _host(_seams())
    assert [c.id for c in checks] == [
        f"host.box.{s}"
        for s in ("reachable", "tools", "protocol", "terminals", "runtime", "ide", "disk")
    ]
    assert {c.scope for c in checks} == {"box"}
    statuses = {c.id.rsplit(".", 1)[1]: c.status for c in checks}
    assert statuses.pop("ide") is CheckStatus.SKIP  # not advertised
    assert set(statuses.values()) == {CheckStatus.OK}


def test_ide_advertised_is_ok():
    checks = _host(_seams(caps=_caps(operations=["capabilities", "ide.open"])))
    assert _by_suffix(checks, "ide").status is CheckStatus.OK


# --- induced faults (>= 8), each with a remedy -------------------------------------

SSH_FAULTS = [
    ("@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@", "key changed", "ssh-host-trust"),
    ("Host key verification failed.", "not trusted", "ssh-host-trust"),
    ("dev@192.0.2.10: Permission denied (publickey).", "authentication failed", "SSH key"),
    (
        "ssh: Could not resolve hostname box.invalid: Name or service not known",
        "does not resolve",
        "address",
    ),
    ("ssh: connect to host 192.0.2.10 port 22: Connection refused", "refused", "sshd"),
    ("SSH timed out after 1s", "did not answer in time", "running"),
]


@pytest.mark.parametrize(("error", "summary", "remedy"), SSH_FAULTS)
def test_unreachable_host_is_classified(error, summary, remedy):
    checks = _host(_seams(probe=HostToolsProbe(error=error)))
    reach = _by_suffix(checks, "reachable")
    assert reach.status is CheckStatus.FAIL
    assert summary in reach.summary
    assert remedy in reach.remedy
    assert all(c.status is CheckStatus.SKIP for c in checks[1:])


def test_host_tools_missing_names_the_configure_command():
    tools = _by_suffix(_host(_seams(probe=HostToolsProbe())), "tools")
    assert tools.status is CheckStatus.FAIL
    assert tools.remedy == "remo configure box"


def test_older_host_tools_name_the_upgrade_and_dry_run():
    tools = _by_suffix(_host(_seams(probe=HostToolsProbe(version="4.0.0"))), "tools")
    assert tools.status is CheckStatus.WARN
    assert "older" in tools.summary
    assert tools.remedy == "remo configure box (preview first with --dry-run)"
    assert tools.details == {"host": "4.0.0", "workstation": "4.4.2"}


def test_newer_host_tools_suggest_self_update():
    tools = _by_suffix(_host(_seams(probe=HostToolsProbe(version="9.0.0"))), "tools")
    assert tools.status is CheckStatus.WARN and tools.remedy == "remo self-update"


def test_unsupported_protocol_fails_and_skips_the_rest():
    def caps(host, timeout):
        raise IncompatibleProtocolError(9, (1, 1))

    checks = _host(_seams(caps=caps))
    assert _by_suffix(checks, "protocol").status is CheckStatus.FAIL
    assert _by_suffix(checks, "protocol").remedy == "remo configure box"
    assert _by_suffix(checks, "disk").status is CheckStatus.SKIP


def test_host_tools_that_do_not_answer_fail_protocol():
    def caps(host, timeout):
        raise RemoHostCommandError(127, "remo-host: command not found", verb="capabilities")

    assert _by_suffix(_host(_seams(caps=caps)), "protocol").status is CheckStatus.FAIL


def test_no_tmux_and_no_container_engine_warn_with_remedies():
    checks = _host(_seams(caps=_caps(tmux=False, docker=False)))
    assert _by_suffix(checks, "terminals").status is CheckStatus.WARN
    runtime = _by_suffix(checks, "runtime")
    assert runtime.status is CheckStatus.WARN and runtime.remedy


@pytest.mark.parametrize(("avail", "size"), [(2 * GIB, 100 * GIB), (8 * GIB, 1000 * GIB)])
def test_low_disk_warns(avail, size):
    disk = _by_suffix(_host(_seams(stats=_stats(avail=avail, size=size))), "disk")
    assert disk.status is CheckStatus.WARN and "prune" in disk.remedy


def test_missing_required_and_optional_tools():
    def which(name):
        return None if name in ("ssh", "rsync") else f"/usr/bin/{name}"

    checks = {c.id: c for c in d.check_tools(which=which, run=lambda argv: (0, f"{argv[0]} 1.0"))}
    assert checks["workstation.tool.ssh"].status is CheckStatus.FAIL
    assert checks["workstation.tool.rsync"].status is CheckStatus.WARN
    assert checks["workstation.tool.git"].status is CheckStatus.OK
    assert checks["workstation.tool.ssh"].remedy


def test_unreadable_registry_fails(tmp_config_dir):
    (tmp_config_dir / "registry.json").write_text("{not json")
    checks, hosts = d.check_registry()
    assert hosts == []
    assert checks[0].status is CheckStatus.FAIL and checks[0].remedy


def test_empty_registry_points_at_getting_started(tmp_config_dir):
    checks, hosts = d.check_registry()
    assert hosts == [] and checks[0].status is CheckStatus.WARN
    assert "docs/getting-started.md" in checks[0].remedy


def test_registry_hosts_are_returned(tmp_config_dir):
    seed_registry(tmp_config_dir, [HOST])
    checks, hosts = d.check_registry()
    assert [h.name for h in hosts] == ["box"] and checks[0].status is CheckStatus.OK


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes")
def test_group_writable_state_dir_and_open_tab_secret_warn(tmp_path: Path):
    tmp_path.chmod(0o775)
    secret = tmp_path / "tab-secret"
    secret.write_text("x")
    secret.chmod(0o644)
    [check] = d.check_state_dir(tmp_path)
    assert check.status is CheckStatus.WARN
    assert "expected 600" in check.summary and "chmod" in check.remedy


def test_collections_marker(tmp_path: Path):
    ansible = tmp_path / "ansible"
    ansible.mkdir()
    (ansible / "requirements.yml").write_text("collections: []\n")
    home = tmp_path / "home"
    home.mkdir()
    assert d.check_collections(home, ansible)[0].status is CheckStatus.WARN
    import hashlib

    (home / "collections.lock").write_text(hashlib.sha256(b"collections: []\n").hexdigest())
    assert d.check_collections(home, ansible)[0].status is CheckStatus.OK


# --- secrets never appear (FR-014) -------------------------------------------------

SECRETS = [
    "AKIAABCDEFGHIJKLMNOP",
    "ghp_" + "a" * 36,
    "github_pat_" + "b" * 30,
    "xoxb-1234567890-abcdef",
    "hunter2-password-value",
    "ACTIVATION-CODE-123",
]


def test_planted_secrets_are_absent_from_text_and_json(tmp_path: Path):
    error = (
        f"ssh: Permission denied. AWS_ACCESS_KEY_ID={SECRETS[0]} token={SECRETS[1]} "
        f"{SECRETS[2]} {SECRETS[3]} password: {SECRETS[4]} activation_code={SECRETS[5]}\n"
        "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAAB3NzaC1yc2EAAAADAQABAAABAQ\n-----END OPENSSH PRIVATE KEY-----"
    )
    host_checks = _host(_seams(probe=HostToolsProbe(error=error)))
    tool_checks = d.check_tools(
        which=lambda name: f"/usr/bin/{name}",
        run=lambda argv: (0, f"{argv[0]} 1.0 api_key={SECRETS[4]}"),
    )
    report = DoctorReport(remo_version="4.4.2", checks=[*tool_checks, *host_checks])
    rendered = d.render_text(report) + json.dumps(report.to_dict())
    for secret in SECRETS:
        assert secret not in rendered
    assert "PRIVATE KEY" not in rendered or "AAAAB3" not in rendered
    assert "AAAAB3NzaC1yc2E" not in rendered


def test_sanitize_spells_home_as_tilde():
    assert d.sanitize("/home/dev/.config/remo", home="/home/dev") == "~/.config/remo"


# --- read-only (FR-013) ----------------------------------------------------------


@pytest.fixture
def forbid_writes(mocker):
    forbidden = [
        "remo_cli.core.ansible_runner.run_playbook",
        "remo_cli.core.known_hosts.save_known_host",
        "remo_cli.core.registry.mutate_registry",
        "remo_cli.core.ssh.run_pre_connect_hook",
    ]
    return [
        mocker.patch(target, side_effect=AssertionError(f"doctor called {target}"))
        for target in forbidden
    ]


def test_workstation_and_host_checks_change_nothing(tmp_config_dir, forbid_writes):
    seed_registry(tmp_config_dir, [HOST])
    before = (tmp_config_dir / "registry.json").read_bytes()
    checks, hosts = d.run_workstation_checks(
        version="4.4.2",
        remo_home=tmp_config_dir,
        ansible_dir=tmp_config_dir,
        which=lambda name: f"/usr/bin/{name}",
        run=lambda argv: (0, "1.0"),
    )
    checks += d.run_hosts_checks(hosts, local_version="4.4.2", timeout=1, seams=_seams())
    assert checks
    assert (tmp_config_dir / "registry.json").read_bytes() == before
    for spy in forbid_writes:
        spy.assert_not_called()


def test_hosts_are_checked_concurrently_in_order():
    hosts = [KnownHost("ssh", f"h{i}", "192.0.2.1", "dev", access_mode="direct") for i in range(4)]
    checks = d.run_hosts_checks(hosts, local_version="4.4.2", timeout=1, seams=_seams())
    scopes = []
    for c in checks:
        if c.scope not in scopes:
            scopes.append(c.scope)
    assert scopes == ["h0", "h1", "h2", "h3"]


def test_report_counts_and_failed():
    ok = d._check("a", "workstation", CheckStatus.OK, "fine")
    bad = d._check("b", "workstation", CheckStatus.FAIL, "broken", "fix it")
    report = DoctorReport(remo_version="1", checks=[ok, bad])
    assert report.failed
    assert report.to_dict()["summary"] == {"ok": 1, "warn": 0, "fail": 1, "skip": 0}
    assert not DoctorReport(remo_version="1", checks=[ok]).failed


def test_local_host_with_incomplete_setup_is_a_failed_check_not_a_crash(tmp_path, monkeypatch):
    """The local host's transport refuses to run before `remo local setup`
    has finished; doctor reports that with the remedy instead of aborting."""
    monkeypatch.setattr(
        "remo_cli.core.host_access.local_env_path", lambda: tmp_path / "missing.env"
    )
    local = KnownHost("local", "local", "localhost", "me")
    checks = d.run_hosts_checks([local], local_version="4.4.2", timeout=1)
    reachable = _by_suffix(checks, "reachable")
    assert reachable.status is CheckStatus.FAIL
    assert reachable.remedy is not None and "remo local setup" in reachable.remedy
    assert {c.status for c in checks if c is not reachable} == {CheckStatus.SKIP}


def test_one_host_failing_unexpectedly_does_not_lose_the_others():
    def probe(host, timeout):
        if host.name == "bad":
            raise RuntimeError("unexpected")
        return HostToolsProbe(version="4.4.2")

    bad = KnownHost("ssh", "bad", "192.0.2.12", "dev", access_mode="direct")
    seams = _seams(probe=probe)
    checks = d.run_hosts_checks([bad, HOST], local_version="4.4.2", timeout=1, seams=seams)
    assert [c.status for c in checks if c.scope == "bad"][0] is CheckStatus.FAIL
    assert [c for c in checks if c.scope == "box"] == _host(seams)
