"""CLI and completion tests for `remo list` (spec 039 US3, FR-027)."""

from __future__ import annotations

import json

import click
import pytest
from click.testing import CliRunner

from remo_cli.cli.inventory import complete_host_names, complete_project_names, list_command
from remo_cli.core.inventory import Observation
from remo_cli.models.host import KnownHost
from tests.conftest import seed_registry

BOX = KnownHost("ssh", "box", "192.0.2.10", "dev", access_mode="direct")
NUC = KnownHost("incus", "nuc/dev1", "10.0.0.5", "remo")


@pytest.fixture(autouse=True)
def _registry(tmp_config_dir):
    seed_registry(tmp_config_dir, [BOX, NUC])


@pytest.fixture
def probe(mocker):
    return mocker.patch(
        "remo_cli.core.inventory.default_probe",
        side_effect=lambda host, timeout: Observation("4.4.2", "unavailable", (("app", 1),)),
    )


def test_json_document(probe):
    result = CliRunner().invoke(list_command, ["--json", "--timeout", "2"])
    assert result.exit_code == 0, result.output
    doc = json.loads(result.stdout)
    assert [h["name"] for h in doc["hosts"]] == ["box", "nuc/dev1"]
    assert {h["state"] for h in doc["hosts"]} == {"reachable"}
    assert probe.call_args.args[1] == 2


def test_json_carries_the_additive_home_fields(mocker):
    from remo_cli.core.inventory import ObservedProject

    mocker.patch(
        "remo_cli.core.inventory.default_probe",
        side_effect=lambda host, timeout: Observation(
            "4.4.2", "available", (ObservedProject("app", 1, "running", True), ("old", 0))
        ),
    )
    result = CliRunner().invoke(list_command, ["--json", "--timeout", "2"])
    assert result.exit_code == 0, result.output
    host = json.loads(result.stdout)["hosts"][0]
    assert host["startable"] is False
    assert [(p["container"], p["ide_enabled"]) for p in host["projects"]] == [
        ("running", True),
        ("unknown", None),
    ]
    assert "container: running" in CliRunner().invoke(list_command, ["--timeout", "2"]).stdout


def test_a_stopped_host_is_listed_as_stopped(mocker):
    mocker.patch("remo_cli.core.inventory.default_probe", side_effect=OSError("timed out"))
    mocker.patch("remo_cli.core.ssh.run_state_hook", return_value="stopped")
    result = CliRunner().invoke(list_command, ["--json", "--timeout", "1"])
    assert {h["state"] for h in json.loads(result.stdout)["hosts"]} == {"stopped"}
    assert "stopped" in CliRunner().invoke(list_command, ["--timeout", "1"]).stdout


def test_offline_never_probes(probe):
    result = CliRunner().invoke(list_command, ["--offline"])
    assert result.exit_code == 0
    probe.assert_not_called()
    assert "not-probed" in result.stdout


def test_timeout_is_bounded():
    assert CliRunner().invoke(list_command, ["--timeout", "0"]).exit_code == 2


def test_host_completion_from_the_registry_without_network(mocker):
    hook = mocker.patch("remo_cli.core.ssh.run_pre_connect_hook")
    ctx = click.Context(list_command)
    assert complete_host_names(ctx, None, "") == ["box", "nuc/dev1"]  # type: ignore[arg-type]
    assert complete_host_names(ctx, None, "n") == ["nuc/dev1"]  # type: ignore[arg-type]
    hook.assert_not_called()


def test_project_completion_from_the_cache(probe):
    CliRunner().invoke(list_command, [])  # fills the cache
    probe.reset_mock()
    ctx = click.Context(list_command)
    ctx.params = {"name": "dev1"}
    assert complete_project_names(ctx, None, "a") == ["app"]  # type: ignore[arg-type]
    probe.assert_not_called()


def test_completion_never_raises(tmp_config_dir):
    (tmp_config_dir / "registry.json").write_text("{broken")
    assert complete_host_names(click.Context(list_command), None, "") == []  # type: ignore[arg-type]


def test_entries_of_an_uninstalled_provider_type_are_unknown_type_rows(tmp_config_dir, probe):
    """#350: `remo list` shows each registry entry whose provider type is not
    installed as an unknown-type row with the install remedy, in --json
    ``hosts`` too, and keeps ``unlisted_entries``; nothing else of the entry
    is shown and it is never probed."""
    from remo_cli.core.registry import known_host_to_entry
    from tests.conftest import write_v2_registry

    write_v2_registry(
        tmp_config_dir,
        [
            known_host_to_entry(BOX),
            {"type": "future", "name": "far", "host": "203.0.113.9", "user": "secretuser"},
        ],
    )
    result = CliRunner().invoke(list_command, ["--json", "--timeout", "2"])
    assert result.exit_code == 0, result.output
    doc = json.loads(result.stdout)
    assert doc["unlisted_entries"] == 1
    far = doc["hosts"][-1]
    assert (far["name"], far["type"], far["state"]) == ("far", "future", "unknown-type")
    assert far["remedy"] == "install the provider plugin, see remo providers"
    assert "203.0.113.9" not in result.stdout and "secretuser" not in result.stdout
    assert [c.args[0].name for c in probe.call_args_list] == ["box"]

    text = CliRunner().invoke(list_command, ["--offline"]).stdout
    assert "far  [future, unknown]  unknown-type" in text
    assert "install the provider plugin, see remo providers" in text
    assert "203.0.113.9" not in text
