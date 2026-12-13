"""The controller pin helper must preserve the OpenSSH trust store."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import stat
import subprocess
import sys

import pytest

ENROLL = Path(__file__).resolve().parents[2] / "ansible/tasks/enroll_verified_ssh_key.py"


@pytest.fixture
def keys(tmp_path: Path) -> list[str]:
    if shutil.which("ssh-keygen") is None:
        pytest.skip("requires OpenSSH ssh-keygen")
    results = []
    for name in ("first", "second"):
        path = tmp_path / name
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)],
            check=True,
        )
        results.append(path.with_suffix(".pub").read_text().strip())
    return results


def _run(host: str, key: str, store: Path) -> str:
    result = subprocess.run(
        [sys.executable, str(ENROLL), host, key, str(store)],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def test_concurrent_enrollment_preserves_the_first_pin(tmp_path: Path, keys: list[str]) -> None:
    store = tmp_path / "known_hosts"
    with ThreadPoolExecutor(max_workers=2) as executor:
        outputs = list(executor.map(lambda key: _run("host.example", key, store), keys))

    assert sorted(outputs) == ["enrolled", "retained existing pin"]
    assert len(store.read_text().splitlines()) == 1
    assert stat.S_IMODE(store.stat().st_mode) == 0o600
    original = store.read_bytes()
    assert _run("host.example", keys[0], store) == "retained existing pin"
    assert store.read_bytes() == original


def test_enrollment_preserves_symlink_mode_and_existing_text(tmp_path: Path, keys: list[str]) -> None:
    target = tmp_path / "shared-host-keys"
    target.write_text("# keep existing comment")
    target.chmod(0o644)
    store = tmp_path / "known_hosts"
    store.symlink_to(target)

    assert _run("host.example", keys[0], store) == "enrolled"
    assert store.is_symlink()
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    assert target.read_text() == "# keep existing comment\nhost.example " + " ".join(keys[0].split()[:2]) + "\n"
