"""CLI-layer tests for `remo projects move` and `remo projects backups` (spec 041).

The business layer is replaced by fakes that exercise the CLI's own duties:
how confirmations are asked (or never asked with --json), what reaches stdout
and stderr, and exit codes (contracts/cli.md, contracts/json-output.md).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from click.testing import CliRunner

from remo_cli.cli.projects import projects
from remo_cli.core.errors import MoveInterruptedError, PreconditionError, UserAbortedError
from remo_cli.core.project_move import Manifest
from remo_cli.models.host import KnownHost
from remo_cli.providers import project_move as provider
from tests.conftest import seed_registry

HOST = KnownHost("ssh", "box", "box.example", "dev", instance_id="1", access_mode="direct")
MOVE_ID = "20261217T101500Z-1a2b3c4d"


def _result(**kw: Any) -> provider.MoveResult:
    base: dict[str, Any] = dict(
        project="app", source="laptop", target="box", move_id=MOVE_ID, outcome="moved",
        path="/home/dev/projects/app", backup="/u/.remo-backup.app." + MOVE_ID,
        verified=Manifest(files=12, bytes=4096, digest="a" * 64, git=None), tab_records_repointed=1,
    )
    base.update(kw)
    return provider.MoveResult(**base)


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture(autouse=True)
def _registry(tmp_config_dir):
    seed_registry(tmp_config_dir, [HOST])


@pytest.fixture
def asks(mocker):
    """A fake move that asks one question, like a live project would."""
    seen: dict[str, Any] = {}

    def fake(opts: provider.MoveOptions, *, confirm: Any) -> provider.MoveResult:
        seen["opts"] = opts
        if not confirm("app is open on laptop. Stop it to move it?"):
            raise UserAbortedError("Not moved: app is still open on laptop. Re-run with --yes to proceed without a prompt.")
        return _result()

    mocker.patch.object(provider, "move_project", side_effect=fake)
    return seen


def test_text_result_on_stdout(runner, asks):
    result = runner.invoke(projects, ["move", "app", "--to", "box", "--yes"])
    assert result.exit_code == 0, result.output
    assert "Moved app from laptop to box (12 files, 4.0 KB, verified)." in result.stdout
    assert "Backup on laptop: /u/.remo-backup.app." in result.stdout
    assert "remo shell box -p app" in result.stdout
    assert result.stderr == ""
    assert asks["opts"] == provider.MoveOptions(name="app", to="box")


def test_flags_reach_the_business_layer(runner, asks):
    result = runner.invoke(
        projects,
        ["move", "app", "--to", "box", "--from", "laptop", "--path", "~/code/app", "--include-ignored",
         "--delete-source", "-y"],
    )
    assert result.exit_code == 0, result.output
    assert asks["opts"] == provider.MoveOptions(
        name="app", to="box", from_="laptop", path="~/code/app", include_ignored=True, delete_source=True
    )


def test_json_is_one_document(runner, asks):
    result = runner.invoke(projects, ["move", "app", "--to", "box", "--yes", "--json"])
    assert result.exit_code == 0, result.output
    doc = json.loads(result.stdout)
    assert doc["schema"] == 1
    assert doc["move"]["outcome"] == "moved" and doc["move"]["move_id"] == MOVE_ID
    assert doc["move"]["backup"] == {"host": "laptop", "path": "/u/.remo-backup.app." + MOVE_ID}
    assert doc["move"]["verified"] == {"files": 12, "bytes": 4096, "digest": "a" * 64}
    assert doc["move"]["next"] == "remo shell box -p app"


def test_end_of_input_declines_and_names_yes(runner, asks):
    result = runner.invoke(projects, ["move", "app", "--to", "box"], input="")
    assert result.exit_code == 3
    assert "end of input" in result.stderr and "--yes" in result.stderr


def test_an_answer_of_yes_proceeds(runner, asks):
    result = runner.invoke(projects, ["move", "app", "--to", "box"], input="y\n")
    assert result.exit_code == 0, result.output
    assert "Moved app" in result.stdout


def test_a_no_declines(runner, asks):
    result = runner.invoke(projects, ["move", "app", "--to", "box"], input="n\n")
    assert result.exit_code == 3


def test_json_never_prompts_and_declines_without_yes(runner, asks):
    result = runner.invoke(projects, ["move", "app", "--to", "box", "--json"], input="y\n")
    assert result.exit_code == 3
    doc = json.loads(result.stdout)
    assert doc["error"]["kind"] == "UserAbortedError"
    assert "--yes" in doc["error"]["message"]
    assert "--json never prompts" in result.stderr


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (PreconditionError("box already has a project named app"), "PreconditionError"),
        (MoveInterruptedError("installed", "app is now on box AND still on laptop"), "MoveInterruptedError"),
    ],
)
def test_failures(runner, mocker, error, kind):
    mocker.patch.object(provider, "move_project", side_effect=error)
    text = runner.invoke(projects, ["move", "app", "--to", "box"])
    assert text.exit_code == 1
    assert str(error) in text.stderr and text.stdout == ""
    as_json = runner.invoke(projects, ["move", "app", "--to", "box", "--json"])
    assert as_json.exit_code == 1
    assert json.loads(as_json.stdout)["error"] == {"kind": kind, "message": str(error)}


def test_to_is_required(runner):
    result = runner.invoke(projects, ["move", "app"])
    assert result.exit_code == 2


def test_already_moved_text(runner, mocker):
    mocker.patch.object(
        provider, "move_project",
        return_value=_result(outcome="already-moved", verified=None, backup=None, tab_records_repointed=0),
    )
    result = runner.invoke(projects, ["move", "app", "--to", "box"])
    assert result.exit_code == 0
    assert result.stdout.splitlines()[0] == "app already moved to box from laptop."


# ---------------------------------------------------------------------------
# backups
# ---------------------------------------------------------------------------

BACKUP = provider.Backup(MOVE_ID, "app", "/u/code/.remo-backup.app." + MOVE_ID, "box", "2026-12-17T10:15:00Z", "ok")


def test_backups_list_text_and_json(runner, mocker):
    mocker.patch.object(provider, "list_backups", return_value=[BACKUP])
    text = runner.invoke(projects, ["backups", "list", "box"])
    assert text.exit_code == 0, text.output
    assert MOVE_ID in text.stdout and "MOVED TO" in text.stdout
    doc = json.loads(runner.invoke(projects, ["backups", "list", "box", "--json"]).stdout)
    assert doc == {"schema": 1, "host": "box", "backups": [BACKUP.to_dict()]}


def test_backups_list_empty(runner, mocker):
    mocker.patch.object(provider, "list_backups", return_value=[])
    assert runner.invoke(projects, ["backups", "list", "box"]).stdout.strip() == "No backups on box."


def test_backups_remove_asks_and_end_of_input_declines(runner, mocker):
    mocker.patch.object(provider, "find_backup", return_value=BACKUP)
    remove = mocker.patch.object(provider, "remove_backup")
    result = runner.invoke(projects, ["backups", "remove", "box", MOVE_ID], input="")
    assert result.exit_code == 3
    assert "--yes" in result.stderr
    remove.assert_not_called()


@pytest.mark.parametrize(("args", "stdin"), [(["--yes"], None), ([], "y\n")])
def test_backups_remove_with_consent(runner, mocker, args, stdin):
    mocker.patch.object(provider, "find_backup", return_value=BACKUP)
    remove = mocker.patch.object(provider, "remove_backup")
    result = runner.invoke(projects, ["backups", "remove", "box", MOVE_ID, *args], input=stdin)
    assert result.exit_code == 0, result.output
    remove.assert_called_once()
    assert "Deleted backup" in result.stdout


def test_backups_remove_unknown_id(runner, mocker):
    mocker.patch.object(provider, "find_backup", side_effect=PreconditionError("box has no backup x"))
    result = runner.invoke(projects, ["backups", "remove", "box", "x", "--yes"])
    assert result.exit_code == 1
    assert "box has no backup x" in result.stderr


def test_backups_on_an_unknown_host(runner):
    result = runner.invoke(projects, ["backups", "list", "nope", "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"]["kind"] == "PreconditionError"
