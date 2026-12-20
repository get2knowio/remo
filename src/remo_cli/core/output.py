"""Terminal output helpers matching the remo bash script's output style.

Stream contract (spec 039, docs/automation.md): a command's result goes to
stdout; errors, warnings and post-command hints go to stderr (#220). Color is
emitted only when the destination stream is a terminal and ``NO_COLOR`` is not
set, so a script or agent never parses ANSI sequences.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import IO, TYPE_CHECKING, Any

if TYPE_CHECKING:
    from remo_cli.models.host import KnownHost

# ANSI color constants
RED = "\033[0;31m"
GREEN = "\033[0;32m"
YELLOW = "\033[0;33m"
BLUE = "\033[0;34m"
NC = "\033[0m"  # No Color / Reset

# Affirmative responses accepted by confirm()
_AFFIRMATIVE = {"yes", "y", "ye", "yeah", "yep", "yup", "sure", "ok"}

#: Version of every JSON document a ``--json`` command prints (contracts/json-output.md).
JSON_SCHEMA_VERSION = 1


def use_color(stream: IO[str]) -> bool:
    """Color only for a terminal, and never when ``NO_COLOR`` is set (any value)."""
    if "NO_COLOR" in os.environ:
        return False
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):
        return False


def _paint(stream: IO[str], color: str, text: str) -> str:
    return f"{color}{text}{NC}" if use_color(stream) else text


def print_error(msg: str) -> None:
    """Print an error message in red to stderr, prefixed with 'Error:'."""
    sys.stderr.write(f"{_paint(sys.stderr, RED, 'Error:')} {msg}\n")


def print_success(msg: str) -> None:
    """Print a success message in green to stdout."""
    print(_paint(sys.stdout, GREEN, msg))


def print_info(msg: str) -> None:
    """Print an informational message in blue to stdout."""
    print(_paint(sys.stdout, BLUE, msg))


def print_warning(msg: str) -> None:
    """Print a warning message in yellow to stderr (#220)."""
    sys.stderr.write(_paint(sys.stderr, YELLOW, msg) + "\n")


def print_hint(msg: str) -> None:
    """Print a post-command hint (update available, stale completion) to stderr.

    Hints are not the command's result, so they never reach stdout, where a
    script or a ``--json`` consumer reads (spec 039 FR-002).
    """
    sys.stderr.write(_paint(sys.stderr, BLUE, msg) + "\n")


def emit_json(document: dict[str, Any]) -> None:
    """Write *document* as the one JSON document on stdout (spec 039 FR-004)."""
    payload = {"schema": JSON_SCHEMA_VERSION, **document}
    sys.stdout.write(json.dumps(payload, indent=2, sort_keys=False) + "\n")
    sys.stdout.flush()


def json_error_document(exc: BaseException, *, message: str | None = None) -> dict[str, Any]:
    """The error document a ``--json`` command prints on failure."""
    return {
        "error": {"kind": type(exc).__name__, "message": str(exc) if message is None else message}
    }


def confirm(prompt: str, default: bool = False, *, yes_flag: str | None = None) -> bool:
    """Ask the user for yes/no confirmation.

    Displays the prompt with ``[Y/n]`` when *default* is ``True`` or
    ``[y/N]`` when *default* is ``False``.  A submitted blank line returns
    *default*. End-of-input declines because no response was submitted, and
    says so on stderr, naming *yes_flag* when the command offers one (spec
    035 FR-002, spec 039 FR-006).
    Any affirmative word (yes, y, ye, yeah, yep, yup, sure,
    ok — case-insensitive) returns ``True``; anything else returns
    ``False``.
    """
    suffix = "[Y/n]" if default else "[y/N]"
    try:
        answer = input(f"{prompt} {suffix} ").strip().lower()
    except EOFError:
        note = "No answer received (end of input) — treated as no."
        if yes_flag:
            note += f" To proceed without a prompt, re-run with {yes_flag}."
        sys.stderr.write("\n" + note + "\n")
        return False

    if not answer:
        return default

    return answer in _AFFIRMATIVE


@dataclass(frozen=True)
class Column:
    """One `render_host_table` column: a header plus how to extract its
    value from a `KnownHost` entry."""

    header: str
    value: Callable[[KnownHost], str]
    width: int = 20


def render_host_table(
    entries: list[KnownHost],
    columns: tuple[Column, ...],
    *,
    empty_message: str = "No instances registered.",
) -> None:
    """Print *entries* as a column-aligned table (FR-016; replaces the four
    per-provider `list_hosts()` renderers). The last column is left
    unpadded (free-form width)."""
    if not entries:
        print(empty_message)
        return

    headers = [c.header for c in columns]
    rows = [[c.value(entry) for c in columns] for entry in entries]

    widths = [c.width for c in columns[:-1]]
    header_line = "  ".join(
        h.ljust(widths[i]) if i < len(widths) else h for i, h in enumerate(headers)
    )
    print(header_line)
    print(
        "  ".join(
            "-" * len(h) if i >= len(widths) else ("-" * len(h)).ljust(widths[i])
            for i, h in enumerate(headers)
        )
    )

    for row in rows:
        line = "  ".join(
            cell.ljust(widths[i]) if i < len(widths) else cell for i, cell in enumerate(row)
        )
        print(line)
