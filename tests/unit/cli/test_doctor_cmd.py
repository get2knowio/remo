"""CLI tests for `remo doctor` (spec 039 US2, contracts/cli.md)."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from remo_cli.cli.doctor import doctor
from remo_cli.core.diagnostics import CheckStatus, _check
from remo_cli.models.host import KnownHost
from tests.conftest import seed_registry

BOX = KnownHost("ssh", "box", "192.0.2.10", "dev", access_mode="direct")
NUC = KnownHost("incus", "nuc/dev1", "10.0.0.5", "remo")


@pytest.fixture(autouse=True)
def _registry(tmp_config_dir):
    seed_registry(tmp_config_dir, [BOX, NUC])


@pytest.fixture
def host_checks(mocker):
    def fake(hosts, *, local_version, timeout):
        return [
            _check(f"host.{h.name}.reachable", h.name, CheckStatus.OK, "reachable") for h in hosts
        ]

    return mocker.patch("remo_cli.core.diagnostics.run_hosts_checks", side_effect=fake)


@pytest.fixture
def healthy_workstation(mocker):
    from remo_cli.core import diagnostics

    real = diagnostics.run_workstation_checks

    def fake(**kw):
        _, hosts = real(**kw)
        return [_check("workstation.platform", "workstation", CheckStatus.OK, "fine")], hosts

    return mocker.patch("remo_cli.core.diagnostics.run_workstation_checks", side_effect=fake)


def test_workstation_only_by_default(host_checks, healthy_workstation):
    result = CliRunner().invoke(doctor, [])
    assert result.exit_code == 0, result.output
    assert host_checks.call_args.args[0] == []
    assert "Workstation" in result.stdout


def test_named_hosts_including_a_short_host_scoped_name(host_checks, healthy_workstation):
    result = CliRunner().invoke(doctor, ["box", "dev1", "--timeout", "3"])
    assert result.exit_code == 0, result.output
    assert [h.name for h in host_checks.call_args.args[0]] == ["box", "nuc/dev1"]
    assert host_checks.call_args.kwargs["timeout"] == 3


def test_all_checks_every_host(host_checks, healthy_workstation):
    CliRunner().invoke(doctor, ["--all"])
    assert {h.name for h in host_checks.call_args.args[0]} == {"box", "nuc/dev1"}


def test_json_is_the_only_stdout(host_checks, healthy_workstation):
    result = CliRunner().invoke(doctor, ["box", "--json"])
    doc = json.loads(result.stdout)
    assert doc["schema"] == 1 and doc["summary"]["fail"] == 0
    assert [c["id"] for c in doc["checks"]] == ["workstation.platform", "host.box.reachable"]


def test_a_failed_check_exits_1(mocker, healthy_workstation):
    mocker.patch(
        "remo_cli.core.diagnostics.run_hosts_checks",
        return_value=[_check("host.box.reachable", "box", CheckStatus.FAIL, "down", "fix")],
    )
    result = CliRunner().invoke(doctor, ["box", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["summary"]["fail"] == 1


def test_unknown_name_is_an_error_document(host_checks, healthy_workstation):
    result = CliRunner().invoke(doctor, ["nope", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"]["kind"] == "PreconditionError"
    host_checks.assert_not_called()
