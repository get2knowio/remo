"""No variable is defined in terms of itself where Ansible resolves it lazily.

``x: "{{ x | default(...) }}"`` in a play's ``vars:``, a role's defaults or
vars, or a group_vars file is a recursive template: Ansible stops with
"Recursive loop detected" the first time anything reads ``x``. It parses and
syntax-checks cleanly, so it hides until a live run reaches the task, which
is how the Hetzner resize playbook carried one from its first version until a
paid smoke run first exercised it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
ANSIBLE_ROOTS = [REPO_ROOT / "ansible", *sorted(REPO_ROOT.glob("plugins/*/src/*/ansible"))]
VAR_FILE_DIRS = {"defaults", "vars", "group_vars", "host_vars"}


def _self_references(mapping):
    for name, value in (mapping or {}).items():
        if isinstance(value, str) and re.search(
            r"\{\{[^}]*\b" + re.escape(str(name)) + r"\b", value
        ):
            yield name, value


def _findings():
    found = []
    for root in ANSIBLE_ROOTS:
        for path in sorted(root.rglob("*.yml")):
            if "tests" in path.parts:
                continue
            doc = yaml.safe_load(path.read_text())
            rel = path.relative_to(REPO_ROOT)
            if VAR_FILE_DIRS & set(path.parts) and isinstance(doc, dict):
                found += [(rel, n, v) for n, v in _self_references(doc)]
            elif isinstance(doc, list):
                for play in doc:
                    if (
                        isinstance(play, dict)
                        and "hosts" in play
                        and isinstance(play.get("vars"), dict)
                    ):
                        found += [(rel, n, v) for n, v in _self_references(play["vars"])]
    return found


def test_scan_covers_plugin_playbooks():
    roots = [str(r.relative_to(REPO_ROOT)) for r in ANSIBLE_ROOTS]
    assert any(r.startswith("plugins/hetzner/") for r in roots), roots
    assert any(r.startswith("plugins/ec2/") for r in roots), roots


def test_detector_flags_a_self_reference():
    sample = {"hetzner_volume_name": "{{ hetzner_volume_name | default(name + '-home') }}"}
    assert list(_self_references(sample)) == [
        ("hetzner_volume_name", sample["hetzner_volume_name"])
    ]
    assert list(_self_references({"a": "{{ b | default(a_b) }}"})) == []


@pytest.mark.parametrize("finding", _findings() or [None])
def test_no_variable_is_defined_in_terms_of_itself(finding):
    assert finding is None, (
        f"{finding[0]}: '{finding[1]}' is defined in terms of itself: {finding[2]}"
    )
