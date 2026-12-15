"""Registered results in the hetzner_server role are read defensively
(spec 036, FR-019, #12; constitution Principle V).

A registered variable can be skipped or shaped unexpectedly; a bare deep
access then aborts the play with an undefined-attribute error instead of a
clear message. Every nested access must pass through ``| default(``, and the
values the play cannot continue without are asserted with a precise message.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import yaml

from remo_provider_hetzner.provider import PLAYBOOK_DIR

ROLE_TASKS = PLAYBOOK_DIR / "roles" / "hetzner_server" / "tasks" / "main.yml"
ANSIBLE_PLAYBOOK = Path(sys.executable).parent / "ansible-playbook"

#: Every variable the role registers.
REGISTERED = sorted(
    {
        m.group(1)
        for m in re.finditer(r"^\s*register:\s*(\w+)\s*$", ROLE_TASKS.read_text(), re.MULTILINE)
    }
)


def _nested_accesses(text: str) -> list[tuple[str, str]]:
    """(variable, rest-of-expression) for each ``<registered>.<attr>`` use."""
    found = []
    for name in REGISTERED:
        for m in re.finditer(rf"\b{name}\.[\w.]+(?P<rest>[^\n]*)", text):
            found.append((name, m.group(0)))
    return found


def test_role_registers_the_volume_and_server_results() -> None:
    assert "hetzner_volume_result" in REGISTERED
    assert "hetzner_server_result" in REGISTERED


def test_every_nested_access_to_a_registered_result_has_a_default() -> None:
    accesses = _nested_accesses(ROLE_TASKS.read_text())
    assert any(name == "hetzner_volume_result" for name, _ in accesses)
    for name, expression in accesses:
        attribute_chain = re.match(rf"{name}(\.\w+)+", expression).group(0)
        tail = expression[len(attribute_chain) :]
        assert re.match(r"\s*\|\s*default\(", tail), f"{name}: {expression.strip()}"


def _role_expressions() -> dict[str, str]:
    tasks = yaml.safe_load(ROLE_TASKS.read_text())
    by_name = {t["name"]: t for t in tasks}
    return {
        "resize_when": by_name["Resize volume if needed"]["when"],
        "server_ip": by_name["Set server IP fact"]["ansible.builtin.set_fact"]["hetzner_server_ip"],
        "volume_device": by_name["Set volume device fact"]["ansible.builtin.set_fact"][
            "hetzner_volume_device"
        ],
    }


def _run_play(
    tmp_path: Path, volume_result: object, server_result: object
) -> subprocess.CompletedProcess:
    exprs = _role_expressions()
    play = [
        {
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": {
                "hetzner_volume_size": "20",
                "hetzner_volume_result": volume_result,
                "hetzner_server_result": server_result,
            },
            "tasks": [
                {
                    "name": "Evaluate the role's resize condition",
                    "ansible.builtin.debug": {"msg": "resize"},
                    "when": exprs["resize_when"],
                },
                {
                    "name": "Render the role's facts",
                    "ansible.builtin.set_fact": {
                        "probe_ip": exprs["server_ip"],
                        "probe_device": exprs["volume_device"],
                    },
                },
                {
                    "name": "Report",
                    "ansible.builtin.debug": {
                        "msg": "ip=[{{ probe_ip }}] device=[{{ probe_device }}]"
                    },
                },
            ],
        }
    ]
    playbook = tmp_path / "probe.yml"
    playbook.write_text(yaml.safe_dump(play, sort_keys=False))
    assert ANSIBLE_PLAYBOOK.exists(), ANSIBLE_PLAYBOOK
    return subprocess.run(
        [str(ANSIBLE_PLAYBOOK), "-i", "localhost,", str(playbook)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_skipped_results_render_without_an_undefined_error(tmp_path: Path) -> None:
    skipped = {"changed": False, "skipped": True, "skip_reason": "Conditional result was False"}
    proc = _run_play(tmp_path, skipped, skipped)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "ip=[]" in proc.stdout
    assert "device=[/dev/disk/by-id/scsi-0HC_Volume_]" in proc.stdout


def test_real_results_render_unchanged(tmp_path: Path) -> None:
    proc = _run_play(
        tmp_path,
        {"hcloud_volume": {"id": 4242, "size": 30}},
        {"hcloud_server": {"ipv4_address": "203.0.113.5"}},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "ip=[203.0.113.5]" in proc.stdout
    assert "device=[/dev/disk/by-id/scsi-0HC_Volume_4242]" in proc.stdout
    # A 30 GB volume is not smaller than the requested 20 GB: no resize.
    assert '"msg": "resize"' not in proc.stdout


def test_missing_ip_and_volume_id_fail_with_a_clear_message() -> None:
    tasks = {t["name"]: t for t in yaml.safe_load(ROLE_TASKS.read_text())}
    ip_check = tasks["Require the server's public IP"]["ansible.builtin.assert"]
    assert "hetzner_server_ip | length > 0" in ip_check["that"]
    assert "public IPv4" in ip_check["fail_msg"]
    vol_check = tasks["Require the volume id"]["ansible.builtin.assert"]
    assert any("hcloud_volume.id | default(" in c for c in vol_check["that"])
    names = list(tasks)
    assert names.index("Require the server's public IP") < names.index(
        "Pin the bootstrap host key for the new server"
    )
    assert names.index("Require the volume id") < names.index("Display server information")
