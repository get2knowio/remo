"""The cloud host key pin helper (docs/ssh-host-trust.md, provider provisioning).

A new EC2 or Hetzner host is pinned to a one-time bootstrap key, and that pin
is replaced by the host's own key. The trust store must hold a valid pin at
every step and keep every unrelated line, its mode and a symlink.
"""

from __future__ import annotations

import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

PINS = Path(__file__).resolve().parents[2] / "ansible/tasks/cloud_host_key_pins.py"
HOST = "203.0.113.7"


@pytest.fixture
def keys(tmp_path: Path) -> dict[str, str]:
    if shutil.which("ssh-keygen") is None:
        pytest.skip("requires OpenSSH ssh-keygen")
    found = {}
    for name, kind in (("boot", "ecdsa"), ("own", "ed25519"), ("stale", "ed25519")):
        path = tmp_path / name
        subprocess.run(["ssh-keygen", "-q", "-t", kind, "-N", "", "-f", str(path)], check=True)
        found[name] = " ".join(path.with_suffix(".pub").read_text().split()[:2])
    return found


def _pins(*args: str, ok: bool = True) -> str:
    result = subprocess.run([sys.executable, str(PINS), *args], capture_output=True, text=True)
    assert (result.returncode == 0) is ok, result.stderr
    return (result.stdout if ok else result.stderr).strip()


def _hashed(tmp_path: Path, host: str, key: str) -> str:
    plain = tmp_path / "plain"
    plain.write_text(f"{host} {key}\n")
    subprocess.run(["ssh-keygen", "-H", "-f", str(plain)], check=True, capture_output=True)
    return plain.read_text()


def test_new_host_moves_from_bootstrap_to_its_own_key(tmp_path: Path, keys: dict[str, str]) -> None:
    store = tmp_path / "known_hosts"
    assert _pins("state", HOST, str(store)) == "absent"

    assert _pins("bootstrap", "--replace", HOST, keys["boot"], str(store)) == "pinned bootstrap key"
    assert store.read_text() == f"{HOST} {keys['boot']} remo-bootstrap\n"
    assert stat.S_IMODE(store.stat().st_mode) == 0o600
    assert _pins("state", HOST, str(store)) == "bootstrap"

    assert _pins("promote", HOST, keys["own"], str(store)) == "pinned host key"
    # Both pins hold until the bootstrap key is retired on the host.
    assert store.read_text().splitlines() == [
        f"{HOST} {keys['boot']} remo-bootstrap",
        f"{HOST} {keys['own']}",
    ]
    assert _pins("state", HOST, str(store)) == "bootstrap"

    assert _pins("settle", HOST, str(store)) == "dropped bootstrap pin"
    assert store.read_text() == f"{HOST} {keys['own']}\n"
    assert _pins("state", HOST, str(store)) == "pinned"


def test_every_step_repeats_without_change(tmp_path: Path, keys: dict[str, str]) -> None:
    store = tmp_path / "known_hosts"
    _pins("bootstrap", "--replace", HOST, keys["boot"], str(store))
    _pins("promote", HOST, keys["own"], str(store))
    assert _pins("promote", HOST, keys["own"], str(store)) == "host key already pinned"
    _pins("settle", HOST, str(store))
    settled = store.read_bytes()
    assert _pins("promote", HOST, keys["own"], str(store)) == "no bootstrap pin"
    assert _pins("settle", HOST, str(store)) == "no bootstrap pin"
    assert store.read_bytes() == settled


def test_replace_drops_earlier_machines_pins_for_the_address_only(
    tmp_path: Path, keys: dict[str, str]
) -> None:
    store = tmp_path / "known_hosts"
    store.write_text(
        "# operator comment\n"
        f"other.example {keys['stale']}\n"
        f"{HOST} {keys['stale']}\n"
        f"[{HOST}]:2222 {keys['stale']}\n" + _hashed(tmp_path, HOST, keys["stale"])
    )

    assert _pins("bootstrap", "--replace", HOST, keys["boot"], str(store)) == "pinned bootstrap key"
    assert store.read_text().splitlines() == [
        "# operator comment",
        f"other.example {keys['stale']}",
        f"[{HOST}]:2222 {keys['stale']}",
        f"{HOST} {keys['boot']} remo-bootstrap",
    ]


def test_without_replace_an_existing_pin_wins(tmp_path: Path, keys: dict[str, str]) -> None:
    store = tmp_path / "known_hosts"
    store.write_text(f"{HOST} {keys['stale']}\n")
    assert _pins("bootstrap", HOST, keys["boot"], str(store)) == "retained existing pin"
    assert store.read_text() == f"{HOST} {keys['stale']}\n"
    assert _pins("state", HOST, str(store)) == "pinned"


def test_a_hashed_host_key_counts_as_already_pinned(tmp_path: Path, keys: dict[str, str]) -> None:
    store = tmp_path / "known_hosts"
    _pins("bootstrap", "--replace", HOST, keys["boot"], str(store))
    with store.open("a") as handle:
        handle.write(_hashed(tmp_path, HOST, keys["own"]))
    assert _pins("promote", HOST, keys["own"], str(store)) == "host key already pinned"
    assert _pins("settle", HOST, str(store)) == "dropped bootstrap pin"
    assert "remo-bootstrap" not in store.read_text()
    assert len(store.read_text().splitlines()) == 1


def test_the_bootstrap_pin_is_never_the_last_one_dropped(
    tmp_path: Path, keys: dict[str, str]
) -> None:
    store = tmp_path / "known_hosts"
    _pins("bootstrap", "--replace", HOST, keys["boot"], str(store))
    assert "besides the bootstrap key" in _pins("settle", HOST, str(store), ok=False)
    assert store.read_text() == f"{HOST} {keys['boot']} remo-bootstrap\n"


def test_an_operator_line_that_resembles_a_bootstrap_pin_is_not_one(
    tmp_path: Path, keys: dict[str, str]
) -> None:
    store = tmp_path / "known_hosts"
    store.write_text(f"{HOST} {keys['boot']}\n")
    assert _pins("state", HOST, str(store)) == "pinned"
    assert _pins("promote", HOST, keys["own"], str(store)) == "no bootstrap pin"


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("bootstrap", "--replace", "bad host", "KEY:boot"), "invalid SSH address"),
        (("bootstrap", "--replace", HOST, "KEY:own"), "ecdsa-sha2-nistp256"),
        (("promote", HOST, "KEY:boot"), "ssh-ed25519"),
        (("promote", HOST, "ssh-ed25519 not!base64"), "ssh-ed25519"),
    ],
)
def test_refuses_malformed_input(
    tmp_path: Path, keys: dict[str, str], args: tuple[str, ...], message: str
) -> None:
    store = tmp_path / "known_hosts"
    store.write_text(f"{HOST} {keys['boot']} remo-bootstrap\n")
    before = store.read_bytes()
    resolved = [keys[a[4:]] if a.startswith("KEY:") else a for a in args]
    assert message in _pins(*resolved, str(store), ok=False)
    assert store.read_bytes() == before


def test_preserves_a_symlinked_store_and_its_mode(tmp_path: Path, keys: dict[str, str]) -> None:
    target = tmp_path / "shared-host-keys"
    target.write_text("# keep\n")
    target.chmod(0o644)
    store = tmp_path / "known_hosts"
    store.symlink_to(target)

    _pins("bootstrap", "--replace", HOST, keys["boot"], str(store))
    _pins("promote", HOST, keys["own"], str(store))
    _pins("settle", HOST, str(store))

    assert store.is_symlink()
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    assert target.read_text() == f"# keep\n{HOST} {keys['own']}\n"
