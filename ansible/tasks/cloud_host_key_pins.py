"""Pin a new cloud host's bootstrap key, then promote the host's own key.

A new EC2 instance or Hetzner server offers no authenticated channel for its
host key before the first SSH connection. remo generates a one-time ECDSA key
on the workstation, gives it to cloud-init in the server's user data, and pins
it here with a marker comment. Over the first connection that pin verifies,
remo reads the host's own Ed25519 key and pins it beside the bootstrap pin,
retires the bootstrap key on the host, and only then drops the bootstrap pin.
The trust store holds a valid pin at every step, so an interrupted run can
resume with the same name. See docs/ssh-host-trust.md.

The trust store is edited in place under an exclusive lock, like
enroll_verified_ssh_key.py: an existing symlink, mode and unrelated lines
(plain, hashed or marked) are preserved.
"""

from __future__ import annotations

import argparse
import fcntl
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

MARKER = "remo-bootstrap"
BOOTSTRAP_TYPE = "ecdsa-sha2-nistp256"
HOST_TYPE = "ssh-ed25519"
_HOST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:-]*")
_KEY_RE = re.compile(r"[A-Za-z0-9+/]+={0,2}")
_FOUND_RE = re.compile(r"^# Host .* found: line (\d+)")


def _host(host: str) -> str:
    if not _HOST_RE.fullmatch(host):
        raise ValueError("Provider returned an invalid SSH address")
    return host


def _key(public_key: str, key_type: str) -> tuple[str, str]:
    fields = public_key.split()
    if (
        len(public_key.splitlines()) != 1
        or len(fields) < 2
        or fields[0] != key_type
        or not _KEY_RE.fullmatch(fields[1])
    ):
        raise ValueError(f"Expected one {key_type} public key")
    return fields[0], fields[1]


@contextmanager
def _locked(store: Path) -> Iterator[int]:
    store.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(store, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield fd
    finally:
        os.close(fd)


def _entries(host: str, store: Path) -> dict[int, str]:
    """Line number -> line of every entry ``ssh-keygen -F`` finds for HOST."""
    lookup = subprocess.run(
        ["ssh-keygen", "-F", host, "-f", str(store)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if lookup.returncode == 1 and not lookup.stderr:
        return {}
    if lookup.returncode != 0 or lookup.stderr:
        raise ValueError(f"Could not read OpenSSH host keys from {store}")
    found: dict[int, str] = {}
    number = None
    for line in lookup.stdout.splitlines():
        match = _FOUND_RE.match(line)
        if match:
            number = int(match.group(1))
        elif number is not None:
            found[number] = line
            number = None
    return found


def _is_bootstrap(host: str, line: str) -> bool:
    fields = line.split()
    return (
        len(fields) == 4
        and fields[0] == host
        and fields[1] == BOOTSTRAP_TYPE
        and fields[3] == MARKER
    )


def _read(fd: int) -> bytes:
    return os.pread(fd, os.fstat(fd).st_size, 0)


def _write(fd: int, data: bytes) -> None:
    os.ftruncate(fd, 0)
    os.pwrite(fd, data, 0)
    os.fsync(fd)


def _append(fd: int, record: str) -> None:
    data = _read(fd)
    prefix = b"\n" if data and not data.endswith(b"\n") else b""
    os.pwrite(fd, prefix + record.encode("ascii"), len(data))
    os.fsync(fd)


def _drop(fd: int, numbers: set[int]) -> None:
    lines = _read(fd).splitlines(keepends=True)
    _write(fd, b"".join(line for index, line in enumerate(lines, 1) if index not in numbers))


def pin_bootstrap(host: str, public_key: str, store: Path, *, replace: bool) -> str:
    """Pin the bootstrap key for a host remo has just created.

    With ``replace`` the caller created the server in this run, so any entry
    already stored for its address belongs to an earlier machine (Hetzner
    reuses addresses) and is removed. Without it, an existing entry wins.
    """
    _host(host)
    key_type, key = _key(public_key, BOOTSTRAP_TYPE)
    with _locked(store) as fd:
        existing = _entries(host, store)
        if existing and not replace:
            return "retained existing pin"
        if existing:
            _drop(fd, set(existing))
        _append(fd, f"{host} {key_type} {key} {MARKER}\n")
    return "pinned bootstrap key"


def state(host: str, store: Path) -> str:
    _host(host)
    if not store.exists():
        return "absent"
    with _locked(store):
        entries = _entries(host, store)
    if any(_is_bootstrap(host, line) for line in entries.values()):
        return "bootstrap"
    return "pinned" if entries else "absent"


def promote(host: str, public_key: str, store: Path) -> str:
    """Pin the host's own Ed25519 key beside its bootstrap pin.

    The caller read PUBLIC_KEY over a connection the bootstrap pin verified.
    The bootstrap pin stays until settle(), so a run interrupted before the
    bootstrap key is retired on the host repeats the whole promotion.
    """
    _host(host)
    key_type, key = _key(public_key, HOST_TYPE)
    with _locked(store) as fd:
        entries = _entries(host, store)
        if not any(_is_bootstrap(host, line) for line in entries.values()):
            return "no bootstrap pin"
        if any(tuple(line.split()[1:3]) == (key_type, key) for line in entries.values()):
            return "host key already pinned"
        _append(fd, f"{host} {key_type} {key}\n")
    return "pinned host key"


def settle(host: str, store: Path) -> str:
    """Drop the bootstrap pin once the host's own key is pinned beside it."""
    _host(host)
    with _locked(store) as fd:
        entries = _entries(host, store)
        bootstrap = {n for n, line in entries.items() if _is_bootstrap(host, line)}
        if not bootstrap:
            return "no bootstrap pin"
        if len(bootstrap) == len(entries):
            raise ValueError(f"No host key is pinned for {host} besides the bootstrap key")
        _drop(fd, bootstrap)
    return "dropped bootstrap pin"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    pin = commands.add_parser("bootstrap")
    pin.add_argument("--replace", action="store_true")
    for command in (pin, commands.add_parser("promote")):
        command.add_argument("host")
        command.add_argument("public_key")
        command.add_argument("store", type=Path)
    for command in (commands.add_parser("state"), commands.add_parser("settle")):
        command.add_argument("host")
        command.add_argument("store", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "bootstrap":
            print(pin_bootstrap(args.host, args.public_key, args.store, replace=args.replace))
        elif args.command == "promote":
            print(promote(args.host, args.public_key, args.store))
        elif args.command == "settle":
            print(settle(args.host, args.store))
        else:
            print(state(args.host, args.store))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
