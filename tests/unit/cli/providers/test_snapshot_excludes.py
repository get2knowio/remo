"""The generated `snapshot` subgroup prints a provider's ``snapshot_excludes``
note (#329): after `create`, and before `restore` asks its question. A
provider that leaves it unset (Incus, Proxmox: the snapshot holds all the
instance's data) prints nothing. The wording is the provider's own; core only
fills in ``{instance}`` with the resolved instance name.
"""

from __future__ import annotations

import dataclasses

import pytest
from click.testing import CliRunner

from remo_cli.cli.providers.factory import build_provider_group
from remo_cli.core.provider_registry import get_descriptor
from remo_cli.models.host import KnownHost
from tests.conftest import seed_registry

NOTE = "a snapshot leaves out the '{instance}-data' disk."


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def incus_entry(tmp_config_dir):
    entry = KnownHost(type="incus", name="nuc/dev1", host="localhost", user="remo")
    seed_registry(tmp_config_dir, [entry])
    return entry


def _group(note: str | None):
    return build_provider_group(
        dataclasses.replace(get_descriptor("incus"), snapshot_excludes=note)
    )


def test_the_default_is_no_note():
    assert get_descriptor("incus").snapshot_excludes is None
    assert get_descriptor("proxmox").snapshot_excludes is None


@pytest.mark.parametrize("argv", [["create", "dev1"], ["restore", "dev1", "pre-x", "-y"]])
def test_no_note_when_the_provider_sets_none(runner, mocker, incus_entry, argv):
    mocker.patch("remo_cli.providers.incus.snapshot_create")
    mocker.patch("remo_cli.providers.incus.snapshot_restore")
    result = runner.invoke(_group(None), ["snapshot", *argv])
    assert result.exit_code == 0, result.output
    assert "Note:" not in result.output


def test_create_prints_the_note_with_the_instance_name(runner, mocker, incus_entry):
    mocker.patch("remo_cli.providers.incus.snapshot_create")
    result = runner.invoke(_group(NOTE), ["snapshot", "create", "dev1"])
    assert result.exit_code == 0, result.output
    assert "Note: a snapshot leaves out the 'nuc/dev1-data' disk." in result.output


def test_a_failed_create_prints_no_note(runner, mocker, incus_entry):
    from remo_cli.core.errors import OperationFailedError

    mocker.patch(
        "remo_cli.providers.incus.snapshot_create", side_effect=OperationFailedError("boom")
    )
    result = runner.invoke(_group(NOTE), ["snapshot", "create", "dev1"])
    assert result.exit_code != 0
    assert "Note:" not in result.output


def test_restore_prints_the_note_before_its_question(runner, mocker, incus_entry):
    spy = mocker.patch("remo_cli.providers.incus.snapshot_restore")
    result = runner.invoke(_group(NOTE), ["snapshot", "restore", "dev1", "pre-x"], input="y\n")
    assert result.exit_code == 0, result.output
    spy.assert_called_once()
    assert result.output.index("Note:") < result.output.index("Restore snapshot 'pre-x'")


def test_delete_never_prints_it(runner, mocker, incus_entry):
    mocker.patch("remo_cli.providers.incus.snapshot_delete")
    result = runner.invoke(_group(NOTE), ["snapshot", "delete", "dev1", "pre-x", "-y"])
    assert result.exit_code == 0, result.output
    assert "Note:" not in result.output
