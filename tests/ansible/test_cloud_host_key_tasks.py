"""The shared cloud host key tasks, run for real against a fake host.

``cloud_host_key_bootstrap.yml``, ``cloud_host_key_pin.yml`` and
``cloud_host_key_promote.yml`` run through ansible-playbook on localhost. A
fake ``ssh`` plays the new server: it returns the host's own Ed25519 key and
records the workstation's pins at the moment it is asked to retire the
bootstrap key. The live OpenSSH run of the same files is recorded in
docs/ssh-host-trust.md's evidence.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from tests.unit.test_local_setup_playbook import ANSIBLE_DIR, ANSIBLE_PLAYBOOK, _recap

HOST = "198.51.100.9"

PLAYBOOK = """\
- hosts: localhost
  gather_facts: false
  tasks:
    - ansible.builtin.include_tasks: "{{ remo_core_ansible_dir }}/tasks/cloud_host_key_bootstrap.yml"
      when: bootstrap | bool
    - ansible.builtin.copy:
        dest: "{{ out }}/{{ item.name }}"
        content: "{{ item.value }}"
        mode: "0600"
      loop:
        - {name: user-data, value: "{{ remo_cloud_host_user_data }}"}
        - {name: public, value: "{{ remo_cloud_host_key_public }}"}
      loop_control: {label: "{{ item.name }}"}
      no_log: true
      when: bootstrap | bool
    - ansible.builtin.include_tasks: "{{ remo_core_ansible_dir }}/tasks/cloud_host_key_pin.yml"
      vars: {remo_cloud_host: "%(host)s"}
      when: bootstrap | bool
    - ansible.builtin.include_tasks: "{{ remo_core_ansible_dir }}/tasks/cloud_host_key_promote.yml"
      vars:
        remo_cloud_host: "%(host)s"
        remo_cloud_host_ssh: ["{{ fake_ssh }}", "root@%(host)s"]
""" % {"host": HOST}

FAKE_SSH = """\
#!/bin/sh
for last; do :; done
case "$last" in
  *ssh_host_ed25519_key.pub*) echo read >> "{log}"; echo "{own} root@host" ;;
  *ssh_host_ecdsa_key*) echo retire >> "{log}"; cp "{store}" "{snapshot}" ;;
  *) echo "unexpected: $last" >&2; exit 2 ;;
esac
"""


@pytest.fixture
def box(tmp_path: Path) -> dict[str, Path | str]:
    if shutil.which("ssh-keygen") is None:
        pytest.skip("requires OpenSSH ssh-keygen")
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    own = tmp_path / "own"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(own)], check=True)
    paths: dict[str, Path | str] = {
        "home": home,
        "out": tmp_path / "out",
        "tmp": tmp_path / "tmp",
        "store": home / ".ssh" / "known_hosts",
        "log": tmp_path / "ssh.log",
        "snapshot": tmp_path / "store-at-retire",
        "own": " ".join(own.with_suffix(".pub").read_text().split()[:2]),
        "playbook": tmp_path / "play.yml",
        "ssh": tmp_path / "fake-ssh",
    }
    for key in ("out", "tmp"):
        Path(paths[key]).mkdir()
    Path(paths["playbook"]).write_text(PLAYBOOK)
    fake = Path(paths["ssh"])
    fake.write_text(FAKE_SSH.format(**{k: v for k, v in paths.items()}))
    fake.chmod(0o755)
    return paths


def _play(box: dict[str, Path | str], *, bootstrap: bool) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(box["home"]),
        "TMPDIR": str(box["tmp"]),
        "ANSIBLE_NOCOLOR": "1",
        "ANSIBLE_LOCAL_TEMP": str(Path(box["home"]) / ".ansible" / "tmp"),
    }
    result = subprocess.run(
        [
            str(ANSIBLE_PLAYBOOK),
            "-i",
            "localhost,",
            "-c",
            "local",
            str(box["playbook"]),
            "-e",
            f"remo_core_ansible_dir={ANSIBLE_DIR}",
            "-e",
            f"out={box['out']} fake_ssh={box['ssh']} bootstrap={bootstrap}",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def test_new_host_is_trusted_through_its_bootstrap_key(box: dict[str, Path | str]) -> None:
    result = _play(box, bootstrap=True)

    user_data = Path(box["out"], "user-data").read_text()
    public = Path(box["out"], "public").read_text()
    assert user_data.startswith("#cloud-config\n")
    config = yaml.safe_load(user_data)
    assert list(config) == ["ssh_keys"]
    assert sorted(config["ssh_keys"]) == ["ecdsa_private", "ecdsa_public"]
    assert public.startswith("ecdsa-sha2-nistp256 ")
    assert config["ssh_keys"]["ecdsa_public"].split()[:2] == public.split()

    # The private half that cloud-init receives is the pinned key's.
    private = Path(box["out"], "private")
    private.write_text(config["ssh_keys"]["ecdsa_private"])
    private.chmod(0o600)
    derived = subprocess.run(
        ["ssh-keygen", "-y", "-f", str(private)], check=True, capture_output=True, text=True
    )
    assert derived.stdout.split()[:2] == public.split()

    # The workstation keeps no copy, and the run never prints it.
    assert not list(Path(box["tmp"]).iterdir())
    assert "PRIVATE KEY" not in result.stdout + result.stderr

    # Read the host's own key, then retire the bootstrap key while both pins
    # are held, then drop the bootstrap pin.
    assert Path(box["log"]).read_text().split() == ["read", "retire"]
    assert Path(box["snapshot"]).read_text().splitlines() == [
        f"{HOST} {public} remo-bootstrap",
        f"{HOST} {box['own']}",
    ]
    assert Path(box["store"]).read_text() == f"{HOST} {box['own']}\n"


def test_a_settled_host_is_left_alone(box: dict[str, Path | str]) -> None:
    _play(box, bootstrap=True)
    settled = Path(box["store"]).read_bytes()
    Path(box["log"]).unlink()

    recap = _recap(_play(box, bootstrap=False).stdout)

    assert recap["changed"] == 0
    assert not Path(box["log"]).exists()
    assert Path(box["store"]).read_bytes() == settled


def test_an_interrupted_promotion_resumes(box: dict[str, Path | str]) -> None:
    """A run that stopped after pinning the host's key repeats every step."""
    Path(box["store"]).write_text(
        f"{HOST} ecdsa-sha2-nistp256 AAAAE2VjZHNh remo-bootstrap\n{HOST} {box['own']}\n"
    )

    _play(box, bootstrap=False)

    assert Path(box["log"]).read_text().split() == ["read", "retire"]
    assert Path(box["store"]).read_text() == f"{HOST} {box['own']}\n"
