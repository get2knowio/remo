"""Teardown never reads "could not ask" as "already gone" (spec 036 FR-003).

The REAL Incus and Proxmox teardown roles run through ansible-playbook on
localhost against fake ``incus``/``pct`` commands (and, for Proxmox, a fixture
container-config directory). A definitive not-found is a successful no-op;
any other failure to establish existence fails the play, so ``remo <type>
destroy`` keeps the registry entry (contracts/teardown-existence.md).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests.unit.test_local_setup_playbook import ANSIBLE_DIR, ANSIBLE_PLAYBOOK

FAKE_INCUS = """\
#!/bin/sh
echo "incus $*" >> "{log}"
case "$1" in
  info)
    case "{mode}" in
      exists) echo "Name: $2"; exit 0 ;;
      missing) echo "Error: Instance not found" >&2; exit 1 ;;
      nocmd) echo "sh: 1: incus-helper: not found" >&2; echo "remote: incus: command not found" >&2; exit 127 ;;
      legacy) echo "Error: not found" >&2; exit 1 ;;
      denied) echo "Error: Get \\"http://unix.socket/1.0\\": dial unix /var/lib/incus/unix.socket: connect: permission denied" >&2; exit 1 ;;
    esac ;;
  config) exit 0 ;;
  stop|delete) exit 0 ;;
esac
exit 0
"""

FAKE_PCT = """\
#!/bin/sh
echo "pct $*" >> "{log}"
case "$1" in
  status) echo "status: stopped" ;;
  destroy)
    # Like the real pct: a VMID with no config on this node is an error.
    [ -e "{lxc}/$2.conf" ] || {{ echo "Configuration file 'nodes/pve/lxc/$2.conf' does not exist" >&2; exit 2; }} ;;
esac
exit 0
"""

PROXMOX_PLAY = """\
- hosts: localhost
  gather_facts: false
  vars:
    proxmox_container_name: "{{ container_name }}"
  roles:
    - role: proxmox_container_teardown
"""


def _shim(directory: Path, name: str, body: str) -> None:
    path = directory / name
    path.write_text(body)
    path.chmod(0o755)


def _run(tmp_path: Path, playbook: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    # ansible-core is a remo-cli dependency: its absence is a broken
    # environment, never a reason to skip these teardown checks.
    assert ANSIBLE_PLAYBOOK.exists(), ANSIBLE_PLAYBOOK
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {
        "PATH": f"{tmp_path / 'shims'}:{os.environ['PATH']}",
        "HOME": str(home),
        "ANSIBLE_NOCOLOR": "1",
        "ANSIBLE_LOCAL_TEMP": str(home / ".ansible" / "tmp"),
        "ANSIBLE_REMOTE_TEMP": str(home / ".ansible" / "module-tmp"),
        "ANSIBLE_HOME": str(home / ".ansible"),
        "ANSIBLE_ROLES_PATH": str(ANSIBLE_DIR / "roles"),
        "ANSIBLE_RETRY_FILES_ENABLED": "0",
        # ansible/ansible.cfg sets become=True; on a non-root runner sudo
        # resets PATH to secure_path and drops the shims dir, so the fakes
        # are never found. Privilege escalation means nothing against
        # fakes on localhost.
        "ANSIBLE_BECOME": "False",
    }
    return subprocess.run(
        [str(ANSIBLE_PLAYBOOK), "-i", "localhost,", "-c", "local", str(playbook), *extra],
        capture_output=True,
        text=True,
        env=env,
        cwd=ANSIBLE_DIR,
        timeout=300,
    )


@pytest.fixture
def shims(tmp_path: Path) -> Path:
    directory = tmp_path / "shims"
    directory.mkdir()
    return directory


# ---------------------------------------------------------------------------
# Incus
# ---------------------------------------------------------------------------


def _incus(tmp_path: Path, shims: Path, mode: str) -> tuple[subprocess.CompletedProcess[str], str]:
    log = tmp_path / "calls.log"
    log.touch()
    _shim(shims, "incus", FAKE_INCUS.format(log=log, mode=mode))
    result = _run(tmp_path, ANSIBLE_DIR / "incus_teardown.yml", "-e", "container_name=dev1")
    return result, log.read_text()


def test_incus_existing_container_is_deleted(tmp_path: Path, shims: Path) -> None:
    result, calls = _incus(tmp_path, shims, "exists")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "incus delete dev1" in calls


def test_incus_not_found_is_an_idempotent_no_op(tmp_path: Path, shims: Path) -> None:
    result, calls = _incus(tmp_path, shims, "missing")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "does not exist. Nothing to teardown" in result.stdout
    assert "incus delete" not in calls


def test_incus_bare_not_found_from_older_incus_is_also_absent(tmp_path: Path, shims: Path) -> None:
    result, calls = _incus(tmp_path, shims, "legacy")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "incus delete" not in calls


def test_a_shell_command_not_found_is_not_absence(tmp_path: Path, shims: Path) -> None:
    result, calls = _incus(tmp_path, shims, "nocmd")
    assert result.returncode != 0, result.stdout
    assert "Cannot determine whether container 'dev1' exists" in result.stdout
    assert "Nothing to teardown" not in result.stdout
    assert "incus delete" not in calls


def test_incus_unanswerable_info_fails_instead_of_reporting_absent(
    tmp_path: Path, shims: Path
) -> None:
    result, calls = _incus(tmp_path, shims, "denied")
    assert result.returncode != 0, result.stdout
    assert "Cannot determine whether container 'dev1' exists" in result.stdout
    assert "permission denied" in result.stdout
    assert "Nothing to teardown" not in result.stdout
    assert "incus delete" not in calls


# ---------------------------------------------------------------------------
# Proxmox
# ---------------------------------------------------------------------------


def _proxmox(
    tmp_path: Path,
    shims: Path,
    lxc_dir: Path,
    *,
    vmid: str = "",
    nodes_dir: Path | None = None,
) -> tuple[subprocess.CompletedProcess[str], str]:
    log = tmp_path / "calls.log"
    log.touch()
    _shim(shims, "pct", FAKE_PCT.format(log=log, lxc=lxc_dir))
    play = tmp_path / "proxmox_play.yml"
    play.write_text(PROXMOX_PLAY)
    nodes = nodes_dir if nodes_dir is not None else tmp_path / "nodes"
    extra = f"container_name=dev1 proxmox_pve_lxc_dir={lxc_dir} proxmox_pve_nodes_dir={nodes}"
    if vmid:
        extra += f" proxmox_container_vmid_input={vmid}"
    result = _run(tmp_path, play, "-e", extra)
    return result, log.read_text()


def test_proxmox_matching_config_is_destroyed(tmp_path: Path, shims: Path) -> None:
    lxc = tmp_path / "lxc"
    lxc.mkdir()
    (lxc / "101.conf").write_text("arch: amd64\nhostname: other\n")
    (lxc / "105.conf").write_text("arch: amd64\nhostname: dev1\n")

    result, calls = _proxmox(tmp_path, shims, lxc)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "pct destroy 105" in calls


def test_proxmox_no_matching_config_is_an_idempotent_no_op(tmp_path: Path, shims: Path) -> None:
    lxc = tmp_path / "lxc"
    lxc.mkdir()
    (lxc / "101.conf").write_text("hostname: other\n")

    result, calls = _proxmox(tmp_path, shims, lxc)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "not found. Nothing to teardown" in result.stdout
    assert "pct destroy" not in calls


def test_proxmox_empty_config_directory_is_an_idempotent_no_op(tmp_path: Path, shims: Path) -> None:
    lxc = tmp_path / "lxc"
    lxc.mkdir()

    result, calls = _proxmox(tmp_path, shims, lxc)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "pct destroy" not in calls


def test_proxmox_missing_config_directory_fails_closed(tmp_path: Path, shims: Path) -> None:
    """pve-cluster down: /etc/pve is an empty mountpoint, so no lxc dir."""
    result, calls = _proxmox(tmp_path, shims, tmp_path / "not-mounted" / "lxc")

    assert result.returncode != 0, result.stdout
    assert "Cannot read" in result.stdout
    assert "registry entry is kept" in result.stdout
    assert "Nothing to teardown" not in result.stdout
    assert "pct destroy" not in calls


def test_proxmox_unreadable_config_fails_closed(tmp_path: Path, shims: Path) -> None:
    """grep rc >= 2 (a config it cannot read) is an error, not "absent".

    A directory named like a config makes grep fail with rc 2 even for root,
    standing in for an unreadable file on the cluster filesystem.
    """
    lxc = tmp_path / "lxc"
    lxc.mkdir()
    (lxc / "101.conf").mkdir()

    result, calls = _proxmox(tmp_path, shims, lxc)

    assert result.returncode != 0, result.stdout
    assert "Nothing to teardown" not in result.stdout
    assert "pct destroy" not in calls


# A registered Proxmox entry records its VMID, so `remo proxmox destroy` passes
# it explicitly and skips the hostname lookup: this is the path every real
# destroy takes, and it must meet the same contract (FR-003, FR-005).


def test_proxmox_supplied_vmid_with_matching_config_is_destroyed(
    tmp_path: Path, shims: Path
) -> None:
    lxc = tmp_path / "lxc"
    lxc.mkdir()
    (lxc / "105.conf").write_text("arch: amd64\nhostname: dev1\n")

    result, calls = _proxmox(tmp_path, shims, lxc, vmid="105")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "pct destroy 105" in calls


def test_proxmox_supplied_vmid_already_gone_is_an_idempotent_no_op(
    tmp_path: Path, shims: Path
) -> None:
    """A re-run after a destroy that completed but was interrupted (or a
    container deleted in the Proxmox UI) must succeed, so the entry goes."""
    lxc = tmp_path / "lxc"
    lxc.mkdir()
    (lxc / "101.conf").write_text("hostname: other\n")

    result, calls = _proxmox(tmp_path, shims, lxc, vmid="105")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "not found. Nothing to teardown" in result.stdout
    assert "pct destroy" not in calls


def test_proxmox_supplied_vmid_reused_by_another_container_is_never_destroyed(
    tmp_path: Path, shims: Path
) -> None:
    """FR-005: the recorded VMID now names someone else's container."""
    lxc = tmp_path / "lxc"
    lxc.mkdir()
    (lxc / "105.conf").write_text("arch: amd64\nhostname: someone-else\n")

    result, calls = _proxmox(tmp_path, shims, lxc, vmid="105")

    assert result.returncode != 0, result.stdout
    assert "someone-else" in result.stdout
    assert "Nothing to teardown" not in result.stdout
    assert "pct destroy" not in calls


def test_proxmox_supplied_vmid_on_another_cluster_node_is_not_absent(
    tmp_path: Path, shims: Path
) -> None:
    lxc = tmp_path / "lxc"
    lxc.mkdir()
    other = tmp_path / "nodes" / "pve2" / "lxc"
    other.mkdir(parents=True)
    (other / "105.conf").write_text("hostname: dev1\n")

    result, calls = _proxmox(tmp_path, shims, lxc, vmid="105")

    assert result.returncode != 0, result.stdout
    assert "pve2" in result.stdout
    assert "Nothing to teardown" not in result.stdout
    assert "pct destroy" not in calls


def test_proxmox_hostname_on_another_cluster_node_is_not_absent(
    tmp_path: Path, shims: Path
) -> None:
    lxc = tmp_path / "lxc"
    lxc.mkdir()
    other = tmp_path / "nodes" / "pve2" / "lxc"
    other.mkdir(parents=True)
    (other / "107.conf").write_text("hostname: dev1\n")

    result, calls = _proxmox(tmp_path, shims, lxc)

    assert result.returncode != 0, result.stdout
    assert "pve2" in result.stdout
    assert "Nothing to teardown" not in result.stdout
    assert "pct destroy" not in calls


def test_proxmox_supplied_vmid_with_unreadable_config_dir_fails_closed(
    tmp_path: Path, shims: Path
) -> None:
    result, calls = _proxmox(tmp_path, shims, tmp_path / "not-mounted" / "lxc", vmid="105")

    assert result.returncode != 0, result.stdout
    assert "Cannot read" in result.stdout
    assert "Nothing to teardown" not in result.stdout
    assert "pct destroy" not in calls


def test_proxmox_non_numeric_supplied_vmid_is_refused(tmp_path: Path, shims: Path) -> None:
    lxc = tmp_path / "lxc"
    lxc.mkdir()

    result, calls = _proxmox(tmp_path, shims, lxc, vmid="105;touch")

    assert result.returncode != 0, result.stdout
    assert "pct destroy" not in calls
