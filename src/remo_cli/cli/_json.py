"""The ``--json`` boundary shared by every JSON-capable command (spec 039 FR-004).

A JSON command prints exactly one document on stdout. On a failure that
document is ``{"schema": 1, "error": {"kind", "message"}}``, the human message
also goes to stderr, and the process exits nonzero: a typed error keeps its
own code — the same codes ``provider_command`` uses (docs/automation.md) — a
usage error raised by the command keeps Click's 2, and anything else (an
unreadable registry, say) exits 1. Ctrl-C that nothing below handled is an
``OperationInterruptedError`` document, exit 130.
"""

from __future__ import annotations

import functools
import sys
from collections.abc import Callable
from typing import Any

import click

from remo_cli.core.errors import OperationInterruptedError, ProviderError


def json_command(fn: Callable[..., Any]) -> Callable[..., None]:
    """Wrap a command callback whose ``as_json`` keyword selects JSON output.

    Text mode behaves exactly like ``provider_command``: a ``ProviderError``
    is printed and becomes the exit code; anything else propagates as before.
    In JSON mode every failure becomes the error document. An ``int`` return
    value is the exit code (``remo doctor`` returns 1 when a check failed).
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> None:
        from remo_cli.core.output import emit_json, json_error_document, print_error

        as_json = bool(kwargs.get("as_json"))
        try:
            result = fn(*args, **kwargs)
        except ProviderError as exc:
            print_error(str(exc))
            if as_json:
                emit_json(json_error_document(exc))
            sys.exit(exc.exit_code)
        except KeyboardInterrupt:
            # Ctrl-C outside anything that handles it: still one document,
            # with the usual interrupt status (130).
            if not as_json:
                raise
            interrupted = OperationInterruptedError("Interrupted.")
            print_error(str(interrupted))
            emit_json(json_error_document(interrupted))
            sys.exit(interrupted.exit_code)
        except click.ClickException as exc:
            # Click prints the usage message to stderr and keeps its exit code.
            if as_json:
                emit_json(json_error_document(exc, message=exc.format_message()))
            raise
        except Exception as exc:
            if not as_json:
                raise
            print_error(str(exc))
            emit_json(json_error_document(exc))
            sys.exit(1)
        if isinstance(result, int) and result != 0:
            sys.exit(result)

    return wrapper
