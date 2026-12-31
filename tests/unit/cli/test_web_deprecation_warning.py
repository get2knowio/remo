"""Every `remo web` command says the console is deprecated (stderr only)."""

from __future__ import annotations

from click.testing import CliRunner

from remo_cli.cli.web import WEB_DEPRECATION_WARNING, web


def test_a_web_command_warns_on_stderr() -> None:
    result = CliRunner().invoke(web, ["status", "--help"])
    assert result.exit_code == 0, result.output
    assert "deprecated" in result.stderr
    assert "remo ide" in result.stderr
    # stdout stays the command's own output.
    assert WEB_DEPRECATION_WARNING not in result.stdout


def test_the_group_help_alone_does_not_warn() -> None:
    result = CliRunner().invoke(web, ["--help"])
    assert result.exit_code == 0, result.output
    assert "deprecated" not in result.stderr
