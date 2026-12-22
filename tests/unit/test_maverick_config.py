"""`maverick.yaml` describes this repository as CI checks it (#362).

The file configures a local spec-workflow tool. It once described an Ansible
playbook project (validating a `site.yml` that does not exist, with yamllint
and ansible-lint) and named a pinned model identifier. Its validation commands
are the gates CI runs, and it names no model, so the tool's default applies.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "maverick.yaml"
#: A versioned model identifier from any of the usual families.
#: Case-sensitive on purpose: case-folded, the short forms also match inside
#: base64 blobs (docs/remo-web.html embeds some).
MODEL_ID = re.compile(
    r"\bclaude-(?:[a-z]+-)*\d"
    r"|\b(?:opus|sonnet|haiku|gpt|gemini)-\d"
    r"|\b(?:Claude )?(?:Opus|Sonnet|Haiku) \d"
    r"|\bGPT-\d"
)


def _config() -> dict:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


def _gates() -> dict[str, list[str]]:
    v = _config()["validation"]
    return {k: v[k] for k in ("format_cmd", "lint_cmd", "typecheck_cmd", "test_cmd")}


def test_is_a_python_project() -> None:
    assert _config()["project_type"] == "python"


def test_names_no_model() -> None:
    assert "model" not in _config()
    assert not MODEL_ID.search(CONFIG.read_text(encoding="utf-8"))


def test_gates_are_the_ones_ci_runs() -> None:
    gates = _gates()
    for cmd in gates.values():
        assert cmd[:3] == ["uv", "run", "--no-sync"], cmd
    assert gates["test_cmd"][3] == "pytest"
    assert gates["lint_cmd"][3:5] == ["ruff", "check"]
    assert gates["format_cmd"][3:6] == ["ruff", "format", "--check"]
    assert gates["typecheck_cmd"][3] == "mypy"
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for tool in ("pytest", "ruff check", "ruff format --check", "mypy"):
        assert tool in ci, f"CI no longer runs {tool}; update maverick.yaml with it"


def test_every_path_a_gate_names_exists() -> None:
    for name, cmd in _gates().items():
        for arg in cmd[4:]:
            if not arg.startswith("-") and ("/" in arg or arg in {"src", "plugins"}):
                assert (ROOT / arg).exists(), f"{name} names a missing path: {arg}"


def test_no_tracked_file_names_a_model_identifier() -> None:
    names = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
    ).stdout.decode()
    hits = []
    for name in filter(None, names.split("\0")):
        if name == "tests/unit/test_maverick_config.py":
            continue
        path = ROOT / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if MODEL_ID.search(text):
            hits.append(name)
    assert not hits, f"model identifiers in tracked files: {hits}"
