"""Every full package upgrade in a playbook retries with a fresh index.

A half-synced Ubuntu security pocket lists versions its pool does not serve
yet, so ``apt-get dist-upgrade`` 404s on some downloads for as long as the
sync takes (observed for over 90 minutes). One attempt fails provisioning
outright; retries with ``update_cache`` reach other mirror backends, and apt
keeps the packages earlier attempts already fetched.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

ANSIBLE_ROOT = Path(__file__).resolve().parents[2] / "ansible"


def _tasks(node):
    """Yield every task mapping in a parsed playbook, blocks included."""
    if isinstance(node, list):
        for item in node:
            yield from _tasks(item)
    elif isinstance(node, dict):
        if "ansible.builtin.apt" in node or "apt" in node:
            yield node
        for key in ("pre_tasks", "tasks", "post_tasks", "handlers", "block", "rescue", "always"):
            if key in node:
                yield from _tasks(node[key])


def _upgrade_tasks():
    found = []
    for path in sorted(ANSIBLE_ROOT.rglob("*.yml")):
        if "tests" in path.parts:
            continue
        doc = yaml.safe_load(path.read_text())
        for task in _tasks(doc):
            args = task.get("ansible.builtin.apt", task.get("apt"))
            if isinstance(args, dict) and args.get("upgrade") not in (None, False, "no"):
                found.append((path.relative_to(ANSIBLE_ROOT), task))
    return found


UPGRADES = _upgrade_tasks()


def test_upgrade_tasks_are_found():
    # Guards the walker itself: five playbooks upgrade every package today.
    assert len(UPGRADES) >= 5, [str(p) for p, _ in UPGRADES]


@pytest.mark.parametrize("path,task", UPGRADES, ids=[str(p) for p, _ in UPGRADES])
def test_upgrade_retries_with_a_fresh_index(path, task):
    args = task.get("ansible.builtin.apt", task.get("apt"))
    assert args.get("update_cache") is True, (
        f"{path}: {task.get('name')} must refresh the index on each attempt"
    )
    assert int(task.get("retries", 0)) >= 3, f"{path}: {task.get('name')} must retry"
    assert int(task.get("delay", 0)) >= 10, f"{path}: {task.get('name')} must wait between attempts"
    register = task.get("register")
    assert register, f"{path}: {task.get('name')} must register its result for 'until'"
    assert task.get("until") == f"{register} is succeeded", (
        f"{path}: {task.get('name')} must retry until it succeeds"
    )
