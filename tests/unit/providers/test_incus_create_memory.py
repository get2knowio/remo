"""Incus container memory limit (spec 036, #19).

`remo incus create --memory N` applies ``limits.memory`` through the resize
playbook once the container exists, and `remo incus resize --memory N`
changes it later. These tests pin the create wiring and run the real
``incus_resize.yml`` against a fake ``incus`` to prove the limit it sets.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from remo_cli.core.errors import OperationFailedError
from remo_cli.providers import incus as providers_incus
from tests.unit.test_local_setup_playbook import ANSIBLE_DIR, ANSIBLE_PLAYBOOK


@pytest.fixture
def created(mocker):
    """create() with the site playbook succeeding and every side effect stubbed."""
    order: list[str] = []
    mocker.patch(
        "remo_cli.providers.incus.run_playbook",
        side_effect=lambda *a, **k: order.append("site") or 0,
    )
    mocker.patch("remo_cli.providers.incus.remove_known_host")
    mocker.patch("remo_cli.providers.incus.save_known_host")
    mocker.patch("remo_cli.providers.incus._apply_managed_marker", return_value=(True, ""))
    mocker.patch("remo_cli.core.ssh.detect_timezone", return_value="")
    mocker.patch("remo_cli.core.version.get_current_version", return_value="unknown")
    resize = mocker.patch(
        "remo_cli.providers.incus._run_resize_playbook",
        side_effect=lambda **k: order.append("resize"),
    )
    return resize, order


def test_create_with_memory_applies_the_limit_after_the_site_playbook(created):
    resize, order = created
    providers_incus.create(name="dev1", host="h", host_user="u", memory=6144)
    resize.assert_called_once()
    assert resize.call_args.kwargs["memory"] == 6144
    assert resize.call_args.kwargs["name"] == "dev1"
    assert order == ["site", "resize"]


def test_create_without_a_resource_axis_never_resizes(created):
    resize, _ = created
    providers_incus.create(name="dev1", host="h", host_user="u", memory=0)
    resize.assert_not_called()


def test_resize_failure_after_create_says_the_container_exists(created):
    resize, _ = created
    resize.side_effect = OperationFailedError("playbook rc=2")
    with pytest.raises(OperationFailedError, match="was created but resizing failed"):
        providers_incus.create(name="dev1", host="h", host_user="u", memory=6144)


FAKE_INCUS = """\
#!/bin/sh
echo "incus $*" >> "{log}"
exit 0
"""


def test_resize_playbook_sets_limits_memory_in_mib(tmp_path: Path):
    assert ANSIBLE_PLAYBOOK.exists(), ANSIBLE_PLAYBOOK
    shims = tmp_path / "shims"
    shims.mkdir()
    log = tmp_path / "incus.log"
    shim = shims / "incus"
    shim.write_text(FAKE_INCUS.format(log=log))
    shim.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "PATH": f"{shims}:{os.environ['PATH']}",
        "HOME": str(home),
        "ANSIBLE_NOCOLOR": "1",
        "ANSIBLE_LOCAL_TEMP": str(home / ".ansible" / "tmp"),
        "ANSIBLE_HOME": str(home / ".ansible"),
        "ANSIBLE_RETRY_FILES_ENABLED": "0",
        # ansible/ansible.cfg sets become=True; on a non-root runner sudo
        # resets PATH to secure_path and drops the shims dir, so the fakes
        # are never found. Privilege escalation means nothing against
        # fakes on localhost.
        "ANSIBLE_BECOME": "False",
    }
    proc = subprocess.run(
        [
            str(ANSIBLE_PLAYBOOK),
            str(ANSIBLE_DIR / "incus_resize.yml"),
            "-e",
            "container_name=dev1",
            "-e",
            "memory=6144",
        ],
        cwd=ANSIBLE_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    calls = log.read_text().splitlines()
    assert "incus config set dev1 limits.memory 6144MiB" in calls
    # Only the memory axis was requested: no disk or CPU change.
    assert not any("limits.cpu" in c or "device" in c for c in calls)
