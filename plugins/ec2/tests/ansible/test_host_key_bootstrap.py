"""A new instance's first SSH connection is verified without a console step.

The role hands cloud-init a one-time host key, pins it under the instance ID
(the trust identity behind the SSM proxy) as soon as the instance exists, and
after the strictly checked connections replaces that pin with the instance's
own key (remo's ansible/tasks/cloud_host_key_*.yml; docs/ssh-host-trust.md).
The shared tasks are exercised in remo's own suite; these tests pin how this
role wires them.
"""

from __future__ import annotations

import yaml

from remo_cli.core.config import get_ansible_dir
from remo_provider_ec2.provider import PLAYBOOK_DIR

ROLE = PLAYBOOK_DIR / "roles" / "aws_server" / "tasks" / "ec2.yml"
CORE = "{{ remo_core_ansible_dir }}/tasks/"
NEW = "not (aws_instance_exists | bool)"


def _flatten(tasks: list[dict], parent: str = "") -> list[tuple[str, dict]]:
    flat = []
    for task in tasks:
        flat.append((parent, task))
        for section in ("block", "rescue", "always"):
            flat.extend(_flatten(task.get(section) or [], f"{task.get('name')}/{section}"))
    return flat


TASKS = _flatten(yaml.safe_load(ROLE.read_text()))


def _indexes(predicate) -> list[int]:
    return [i for i, (_, task) in enumerate(TASKS) if predicate(task)]


def _include(name: str) -> int:
    (index,) = _indexes(lambda t: t.get("ansible.builtin.include_tasks") == CORE + name)
    return index


def test_every_shared_task_file_exists_in_remos_tree() -> None:
    for _, task in TASKS:
        target = task.get("ansible.builtin.include_tasks", "")
        if target.startswith(CORE):
            assert (get_ansible_dir() / "tasks" / target[len(CORE) :]).is_file(), target


def test_only_an_instance_this_run_creates_gets_a_bootstrap_key() -> None:
    bootstrap = _include("cloud_host_key_bootstrap.yml")
    creates = _indexes(
        lambda t: "amazon.aws.ec2_instance" in t and "image_id" in t["amazon.aws.ec2_instance"]
    )
    instance_id = _indexes(lambda t: "aws_instance_id" in (t.get("ansible.builtin.set_fact") or {}))
    pin = _include("cloud_host_key_pin.yml")

    assert len(creates) == 2  # on-demand and spot
    assert bootstrap < min(creates) and max(creates) < instance_id[0] < pin
    for index in creates:
        assert (
            TASKS[index][1]["amazon.aws.ec2_instance"]["user_data"]
            == "{{ remo_cloud_host_user_data }}"
        )
        assert "not aws_instance_exists" in TASKS[index][1]["when"]
    assert TASKS[bootstrap][1]["when"] == NEW
    assert TASKS[pin][1]["when"] == NEW
    assert TASKS[pin][1]["vars"] == {"remo_cloud_host": "{{ aws_instance_id }}"}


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

    assert task["vars"]["remo_cloud_host"] == "{{ aws_instance_id }}"
    argv = task["vars"]["remo_cloud_host_ssh"]
    assert argv[0] == "ssh" and argv[-1] == "ubuntu@{{ aws_instance_id }}"
    assert "StrictHostKeyChecking=yes" in argv and "BatchMode=yes" in argv
    proxy = [a for a in argv if a.startswith("ProxyCommand=")]
    assert len(proxy) == 1 and "AWS-StartSSHSession" in proxy[0] and "--target %h" in proxy[0]


def test_a_failure_points_at_a_rerun_with_the_same_name() -> None:
    rescue = [t for p, t in TASKS if p.endswith("/rescue")]
    assert len(rescue) == 1
    message = rescue[0]["ansible.builtin.fail"]["msg"]
    assert "Re-run create with the same name" in message
    assert "docs/ssh-host-trust.md" in message
