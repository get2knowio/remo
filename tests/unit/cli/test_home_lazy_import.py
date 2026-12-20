"""spec 042 FR-040: Home works without the `web` extra and never loads the web console.

Modeled on `test_connector_lazy_import.py`.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
_SRC_DIR = REPO_ROOT / "src"

_BLOCK_AND_RUN = """
import builtins, sys

_BLOCKED = ("fastapi", "uvicorn", "starlette")
_real_import = builtins.__import__


def _fake_import(name, globals=None, locals=None, fromlist=(), level=0):
    for blocked in _BLOCKED:
        if name == blocked or name.startswith(blocked + "."):
            raise ImportError(f"blocked for test: {name}")
    return _real_import(name, globals, locals, fromlist, level)


builtins.__import__ = _fake_import
sys.modules["remo_cli.web"] = None

import remo_cli.core.home_security  # noqa: F401
import remo_cli.core.home_server  # noqa: F401
import remo_cli.core.home_forwards  # noqa: F401
import remo_cli.providers.home  # noqa: F401
import remo_cli.cli.home  # noqa: F401

from click.testing import CliRunner
from remo_cli.cli.main import cli

result = CliRunner().invoke(cli, ["home", "--help"])
assert result.exit_code == 0, result.output
assert "--no-open" in result.output, result.output

leaked = [m for m in sys.modules if m.startswith("remo_cli.web") and m != "remo_cli.web"]
assert not leaked, leaked
for blocked in ("fastapi", "uvicorn", "starlette"):
    assert blocked not in sys.modules, blocked
print("IMPORT_OK")
"""


def test_home_works_without_the_web_extra_and_never_loads_the_console() -> None:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(_SRC_DIR)
    result = subprocess.run(
        [sys.executable, "-c", _BLOCK_AND_RUN],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    assert "IMPORT_OK" in result.stdout


def test_home_modules_do_not_mention_the_web_console_package() -> None:
    for rel in (
        "core/home_security.py",
        "core/home_server.py",
        "core/home_forwards.py",
        "providers/home.py",
        "cli/home.py",
    ):
        text = (_SRC_DIR / "remo_cli" / rel).read_text(encoding="utf-8")
        assert "remo_cli.web" not in text, rel
        assert "fastapi" not in text and "uvicorn" not in text, rel
