"""Package installs that every provisioning run makes retry with a fresh index.

A half-synced Ubuntu security pocket lists versions its pool does not serve
yet, so apt 404s on some downloads for as long as the sync takes (observed
for over five hours). One attempt fails provisioning outright; retries with
``update_cache`` reach other mirror backends, and apt keeps the packages
earlier attempts already fetched.

Covers remo's own playbooks and the ones the provider plugins ship: the
plugins run their own copies of the upgrade, which a scan of ``ansible/``
alone misses.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
ANSIBLE_ROOTS = [REPO_ROOT / "ansible", *sorted(REPO_ROOT.glob("plugins/*/src/*/ansible"))]

# Installs that run on every provision, named so a rename shows up here.
ALWAYS_RUN_INSTALLS = {"Install base utilities"}


def _tasks(node):
    """Yield every apt task mapping in a parsed playbook or task file."""
    if isinstance(node, list):
        for item in node:
            yield from _tasks(item)
    elif isinstance(node, dict):
        if "ansible.builtin.apt" in node or "apt" in node:
            yield node
        for key in ("pre_tasks", "tasks", "post_tasks", "handlers", "block", "rescue", "always"):
            if key in node:
                yield from _tasks(node[key])


def _retried_tasks():
    found = []
    for root in ANSIBLE_ROOTS:
        for path in sorted(root.rglob("*.yml")):
            if "tests" in path.parts:
                continue
            for task in _tasks(yaml.safe_load(path.read_text())):
                args = task.get("ansible.builtin.apt", task.get("apt"))
                if not isinstance(args, dict):
                    continue
                upgrade = args.get("upgrade") not in (None, False, "no")
                if upgrade or task.get("name") in ALWAYS_RUN_INSTALLS:
                    found.append((path.relative_to(REPO_ROOT), task))
    return found


TASKS = _retried_tasks()


def test_every_upgrade_and_always_run_install_is_found():
    # Guards the walker: nine playbooks upgrade every package (five in
    # ansible/, two per provider plugin), plus the base-utilities install.
    paths = {str(p) for p, _ in TASKS}
    assert len(TASKS) >= 10, sorted(paths)
    assert any(p.startswith("plugins/ec2/") for p in paths), sorted(paths)
    assert any(p.startswith("plugins/hetzner/") for p in paths), sorted(paths)
    assert any(t.get("name") == "Install base utilities" for _, t in TASKS)


@pytest.mark.parametrize("path,task", TASKS, ids=[f"{p}:{t.get('name')}" for p, t in TASKS])
def test_retries_with_a_fresh_index(path, task):
    args = task.get("ansible.builtin.apt", task.get("apt"))
    where = f"{path}: {task.get('name')}"
    assert args.get("update_cache") is True, f"{where} must refresh the index on each attempt"
    assert int(task.get("retries", 0)) >= 3, f"{where} must retry"
    assert int(task.get("delay", 0)) >= 10, f"{where} must wait between attempts"
    register = task.get("register")
    assert register, f"{where} must register its result for 'until'"
    assert task.get("until") == f"{register} is succeeded", f"{where} must retry until it succeeds"
