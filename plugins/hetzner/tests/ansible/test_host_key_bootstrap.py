"""A new server's first SSH connection is verified without a console step.

The role hands cloud-init a one-time host key, pins it as soon as the server
has an address, and after the strictly checked connections replaces that pin
with the server's own key (remo's ansible/tasks/cloud_host_key_*.yml;
docs/ssh-host-trust.md). The shared tasks are exercised in remo's own suite;
these tests pin how this role wires them.
"""

from __future__ import annotations

import yaml

from remo_cli.core.config import get_ansible_dir
from remo_provider_hetzner.provider import PLAYBOOK_DIR

ROLE = PLAYBOOK_DIR / "roles" / "hetzner_server" / "tasks" / "main.yml"
CORE = "{{ remo_core_ansible_dir }}/tasks/"


def _flatten(tasks: list[dict], parent: str = "") -> list[tuple[str, dict]]:
    flat = []
    for task in tasks:
        flat.append((parent, task))
        for section in ("block", "rescue", "always"):
            flat.extend(_flatten(task.get(section) or [], f"{task.get('name')}/{section}"))
    return flat


TASKS = _flatten(yaml.safe_load(ROLE.read_text()))


def _index(predicate) -> int:
    matches = [i for i, (_, task) in enumerate(TASKS) if predicate(task)]
    assert len(matches) == 1, matches
    return matches[0]


def _include(name: str) -> int:
    return _index(lambda t: t.get("ansible.builtin.include_tasks") == CORE + name)


def test_every_shared_task_file_exists_in_remos_tree() -> None:
    for _, task in TASKS:
        target = task.get("ansible.builtin.include_tasks", "")
        if target.startswith(CORE):
            assert (get_ansible_dir() / "tasks" / target[len(CORE) :]).is_file(), target


def test_only_a_server_this_run_creates_gets_a_bootstrap_key() -> None:
    exists = _index(lambda t: "hetzner.hcloud.server_info" in t)
    bootstrap = _include("cloud_host_key_bootstrap.yml")
    create = _index(lambda t: "hetzner.hcloud.server" in t)
    pin = _include("cloud_host_key_pin.yml")
    address = _index(lambda t: "hetzner_server_ip" in (t.get("ansible.builtin.set_fact") or {}))

    assert exists < bootstrap < create < address < pin
    assert TASKS[bootstrap][1]["when"] == "hetzner_server_is_new | bool"
    assert TASKS[pin][1]["when"] == "hetzner_server_is_new | bool"
    assert TASKS[pin][1]["vars"] == {"remo_cloud_host": "{{ hetzner_server_ip }}"}
    user_data = TASKS[create][1]["hetzner.hcloud.server"]["user_data"]
    assert "remo_cloud_host_user_data" in user_data and "hetzner_server_is_new" in user_data


def test_the_pin_is_promoted_only_after_strictly_verified_connections() -> None:
    promote = _include("cloud_host_key_promote.yml")
    parent, task = TASKS[promote]
    assert parent == "Verify SSH identity before configuring the server/block"
    checks = [
        i
        for i, (p, t) in enumerate(TASKS)
        if p == parent and "StrictHostKeyChecking=yes" in str(t.get("ansible.builtin.command", ""))
    ]
    assert len(checks) == 2 and max(checks) < promote

    assert task["vars"]["remo_cloud_host"] == "{{ hetzner_server_ip }}"
    argv = task["vars"]["remo_cloud_host_ssh"]
    assert argv[0] == "ssh" and argv[-1] == "root@{{ hetzner_server_ip }}"
    assert "StrictHostKeyChecking=yes" in argv and "BatchMode=yes" in argv


def test_a_failure_points_at_a_rerun_with_the_same_name() -> None:
    rescue = [t for p, t in TASKS if p.endswith("/rescue")]
    assert len(rescue) == 1
    message = rescue[0]["ansible.builtin.fail"]["msg"]
    assert "Re-run create with the same server name" in message
    assert "docs/ssh-host-trust.md" in message
