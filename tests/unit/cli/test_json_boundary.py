"""The shared `--json` boundary and post-command hints (spec 039 FR-002, FR-004)."""

from __future__ import annotations

import json

import click
import pytest
from click.testing import CliRunner

from remo_cli.cli._json import json_command
from remo_cli.core.errors import (
    OperationFailedError,
    OperationInterruptedError,
    PreconditionError,
    UnknownHostError,
    UserAbortedError,
)


def _command(behaviour):
    @click.command()
    @click.option("--json", "as_json", is_flag=True)
    @json_command
    def cmd(as_json: bool):
        return behaviour()

    return cmd


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (PreconditionError("p"), 1),
        (OperationFailedError("o"), 1),
        (UserAbortedError("u"), 3),
        (OperationInterruptedError("i"), 130),
        (UnknownHostError("no environment named 'x'"), 1),
    ],
)
def test_json_failure_is_an_error_document_and_keeps_the_exit_code(exc, code):
    def fail():
        raise exc

    result = CliRunner().invoke(_command(fail), ["--json"])
    assert result.exit_code == code
    doc = json.loads(result.stdout)
    assert doc == {"schema": 1, "error": {"kind": type(exc).__name__, "message": str(exc)}}
    assert str(exc) in result.stderr


def test_text_failure_prints_no_json():
    def fail():
        raise PreconditionError("nope")

    result = CliRunner().invoke(_command(fail), [])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "Error: nope" in result.stderr


def test_json_untyped_failure_is_still_one_error_document():
    from remo_cli.core.registry import RegistryReadError

    def fail():
        raise RegistryReadError("registry.json is not valid JSON")

    result = CliRunner().invoke(_command(fail), ["--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout) == {
        "schema": 1,
        "error": {"kind": "RegistryReadError", "message": "registry.json is not valid JSON"},
    }
    assert "registry.json is not valid JSON" in result.stderr


def test_text_untyped_failure_propagates_unchanged():
    def fail():
        raise RuntimeError("boom")

    result = CliRunner().invoke(_command(fail), [])
    assert isinstance(result.exception, RuntimeError)
    assert result.stdout == ""


def test_json_usage_error_from_the_command_is_a_document_with_exit_2():
    def fail():
        raise click.UsageError("--json is only available with --dry-run")

    result = CliRunner().invoke(_command(fail), ["--json"])
    assert result.exit_code == 2
    doc = json.loads(result.stdout)
    assert doc["error"] == {
        "kind": "UsageError",
        "message": "--json is only available with --dry-run",
    }
    assert "only available with --dry-run" in result.stderr


@pytest.mark.parametrize("argv", [["list", "--json"], ["jobs", "list", "box", "--json"]])
def test_unreadable_registry_gives_an_error_document(tmp_config_dir, argv):
    from remo_cli.cli.main import cli

    (tmp_config_dir / "registry.json").write_text("{broken")
    result = CliRunner().invoke(cli, argv)
    assert result.exit_code == 1
    doc = json.loads(result.stdout)
    assert doc["schema"] == 1 and doc["error"]["kind"] == "RegistryReadError"
    assert "not valid JSON" in result.stderr


@pytest.mark.parametrize(("ret", "code"), [(None, 0), (0, 0), (1, 1), (3, 3)])
def test_int_return_is_the_exit_code(ret, code):
    assert CliRunner().invoke(_command(lambda: ret), []).exit_code == code


def test_post_command_hints_go_to_stderr(mocker):
    from remo_cli.cli.main import cli

    mocker.patch(
        "remo_cli.core.version.check_for_updates_passive", return_value="A new remo is available."
    )
    mocker.patch("remo_cli.cli.main._stale_completion_hint", return_value="Completion is stale.")
    result = CliRunner().invoke(cli, ["providers"])
    assert result.exit_code == 0, result.output
    assert "A new remo is available." in result.stderr
    assert "Completion is stale." in result.stderr
    assert "A new remo is available." not in result.stdout


def test_json_ctrl_c_is_an_error_document_with_exit_130():
    def interrupted():
        raise KeyboardInterrupt

    result = CliRunner().invoke(_command(interrupted), ["--json"])
    assert result.exit_code == 130
    assert json.loads(result.stdout) == {
        "schema": 1,
        "error": {"kind": "OperationInterruptedError", "message": "Interrupted."},
    }


def test_text_ctrl_c_propagates_unchanged():
    def interrupted():
        raise KeyboardInterrupt

    result = CliRunner().invoke(_command(interrupted), [])
    assert result.stdout == ""
    assert result.exit_code != 0 and result.exit_code != 130
