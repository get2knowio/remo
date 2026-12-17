"""The stream contract (spec 039 US1: FR-001..FR-004, FR-006)."""

from __future__ import annotations

import io
import json

import pytest

from remo_cli.core import output
from remo_cli.core.errors import PreconditionError


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture(autouse=True)
def _no_no_color(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)


@pytest.mark.parametrize("fn", [output.print_warning, output.print_hint])
def test_warnings_and_hints_go_to_stderr_only(capsys, fn):
    fn("careful")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "careful\n"


def test_errors_go_to_stderr(capsys):
    output.print_error("broken")
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == "Error: broken\n"


@pytest.mark.parametrize("fn", [output.print_success, output.print_info])
def test_results_go_to_stdout_without_color_when_piped(capsys, fn):
    fn("done")
    assert capsys.readouterr().out == "done\n"


def test_color_only_on_a_terminal(monkeypatch):
    tty = _Tty()
    monkeypatch.setattr("sys.stderr", tty)
    output.print_warning("w")
    assert tty.getvalue() == f"{output.YELLOW}w{output.NC}\n"


def test_no_color_wins_over_a_terminal(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "")
    tty = _Tty()
    monkeypatch.setattr("sys.stderr", tty)
    output.print_warning("w")
    output.print_error("e")
    assert "\033[" not in tty.getvalue()


def test_use_color_survives_a_closed_or_odd_stream():
    assert output.use_color(object()) is False  # type: ignore[arg-type]
    closed = io.StringIO()
    closed.close()
    assert output.use_color(closed) is False


def test_emit_json_is_one_document_with_schema(capsys):
    output.emit_json({"hosts": []})
    out = capsys.readouterr().out
    assert json.loads(out) == {"schema": 1, "hosts": []}
    assert out.endswith("}\n") and out.count("\n{") == 0


def test_json_error_document():
    doc = output.json_error_document(PreconditionError("no such host"))
    assert doc == {"error": {"kind": "PreconditionError", "message": "no such host"}}


@pytest.mark.parametrize(
    ("yes_flag", "expected"),
    [(None, "treated as no.\n"), ("--yes", "re-run with --yes.\n")],
)
def test_confirm_on_end_of_input_declines_and_says_so(monkeypatch, capsys, yes_flag, expected):
    def eof(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", eof)
    assert output.confirm("Destroy it?", yes_flag=yes_flag) is False
    err = capsys.readouterr().err
    assert "No answer received (end of input)" in err
    assert err.endswith(expected)


def test_confirm_still_accepts_yes(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    assert output.confirm("Go?") is True
