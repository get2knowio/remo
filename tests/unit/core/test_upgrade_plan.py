"""Upgrade preview (spec 039 US5: FR-040, FR-041) — core and CLI."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from remo_cli.core.ssh import HostToolsProbe
from remo_cli.core.upgrade_plan import build_upgrade_plan, command_with_tools, render_plan
from remo_cli.models.host import KnownHost
from tests.conftest import seed_registry

BOX = KnownHost("ssh", "box", "192.0.2.10", "dev", access_mode="direct")
NUC = KnownHost("incus", "nuc/dev1", "10.0.0.5", "remo")


def _plan(probe_result, **kw):
    return build_upgrade_plan(
        BOX,
        base_command="remo configure box",
        probe=lambda host, timeout: probe_result,
        target_version="4.5.0",
        **kw,
    )


def test_outdated_host():
    plan = _plan(HostToolsProbe(version="4.4.2"), only=("docker",), skip=("node",))
    assert plan.reachable and plan.current_version == "4.4.2" and not plan.up_to_date
    assert plan.command == "remo configure box --only docker --skip node"
    text = render_plan(plan)
    assert "v4.4.2" in text and "v4.5.0" in text and "nothing was changed" in text
    assert "only docker except node" in text


def test_up_to_date_host():
    plan = _plan(HostToolsProbe(version="4.5.0"))
    assert plan.up_to_date and "already runs this version" in render_plan(plan)


def test_not_installed_and_unreachable():
    assert "not installed" in render_plan(_plan(HostToolsProbe()))
    plan = _plan(HostToolsProbe(error="ssh: connect to host box port 22: Connection refused\n"))
    assert not plan.reachable and plan.current_version is None
    assert plan.error == "ssh: connect to host box port 22: Connection refused"
    assert "unknown (host not reachable" in render_plan(plan)


def test_to_dict_shape():
    doc = _plan(HostToolsProbe(version="4.4.2")).to_dict()
    assert set(doc) == {
        "host",
        "type",
        "reachable",
        "current_version",
        "target_version",
        "tools_only",
        "tools_skip",
        "command",
        "error",
        "recovery",
    }
    assert doc["tools_only"] == [] and "idempotent" in doc["recovery"]


def test_tool_names_are_shell_quoted():
    assert (
        command_with_tools("remo configure box", ("a b",), ()) == "remo configure box --only 'a b'"
    )


# --- CLI: never runs configuration --------------------------------------------------


@pytest.fixture
def no_configuration(mocker):
    spies = [
        mocker.patch(
            "remo_cli.core.ansible_runner.run_playbook", side_effect=AssertionError("ran ansible")
        ),
        mocker.patch(
            "remo_cli.core.ssh.run_pre_connect_hook", side_effect=AssertionError("pre-connect")
        ),
    ]
    mocker.patch(
        "remo_cli.core.ssh.probe_host_tools",
        side_effect=lambda host, timeout=15: HostToolsProbe(version="4.0.0"),
    )
    return spies


def test_configure_dry_run_json(tmp_config_dir, no_configuration, mocker):
    from remo_cli.cli.added import configure

    seed_registry(tmp_config_dir, [BOX])
    provider = mocker.patch(
        "remo_cli.providers.added.configure", side_effect=AssertionError("configured")
    )
    result = CliRunner().invoke(configure, ["box", "--dry-run", "--json", "--skip", "docker"])
    assert result.exit_code == 0, result.output
    plan = json.loads(result.stdout)["plan"]
    assert (
        plan["current_version"] == "4.0.0" and plan["command"] == "remo configure box --skip docker"
    )
    provider.assert_not_called()


def test_configure_json_requires_dry_run(tmp_config_dir):
    from remo_cli.cli.added import configure

    seed_registry(tmp_config_dir, [BOX])
    assert CliRunner().invoke(configure, ["box", "--json"]).exit_code == 2


def test_provider_upgrade_dry_run_never_calls_the_provider(
    tmp_config_dir, no_configuration, mocker
):
    from remo_cli.cli.providers.factory import build_provider_group
    from remo_cli.core.provider_registry import get_descriptor

    seed_registry(tmp_config_dir, [NUC])
    upgrade = mocker.patch(
        "remo_cli.providers.incus.upgrade", side_effect=AssertionError("upgraded")
    )
    group = build_provider_group(get_descriptor("incus"))
    result = CliRunner().invoke(group, ["upgrade", "dev1", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "Upgrade plan for nuc/dev1 (incus)" in result.stdout
    assert "remo incus upgrade dev1 --host nuc" in result.stdout
    upgrade.assert_not_called()


def test_provider_upgrade_json_without_dry_run_is_a_usage_error(tmp_config_dir):
    from remo_cli.cli.providers.factory import build_provider_group
    from remo_cli.core.provider_registry import get_descriptor

    seed_registry(tmp_config_dir, [NUC])
    result = CliRunner().invoke(
        build_provider_group(get_descriptor("incus")), ["upgrade", "dev1", "--json"]
    )
    assert result.exit_code == 2
