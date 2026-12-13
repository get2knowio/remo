"""Append a host key learned over an authenticated management connection."""

from __future__ import annotations

import fcntl
import os
import re
import subprocess
import sys
from pathlib import Path


def enroll(host: str, public_key: str, store: Path) -> bool:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:-]*", host):
        raise ValueError("Provider returned an invalid SSH address")
    fields = public_key.split()
    if (
        len(public_key.splitlines()) != 1
        or len(fields) < 2
        or fields[0] != "ssh-ed25519"
        or not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", fields[1])
    ):
        raise ValueError("Provider did not return a usable Ed25519 public key")

    store.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Open the target in place, including an existing symlink, and serialize
    # the lookup and append across separate provisioning processes. Never
    # replace the operator's known_hosts file or alter its existing mode.
    fd = os.open(store, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        lookup = subprocess.run(
            ["ssh-keygen", "-F", host, "-f", str(store)],
            capture_output=True,
            timeout=10,
        )
        if lookup.returncode == 0:
            return False
        if lookup.returncode != 1 or lookup.stderr:
            raise ValueError(f"Could not read OpenSSH host keys from {store}")
        size = os.fstat(fd).st_size
        prefix = "\n" if size and os.pread(fd, 1, size - 1) != b"\n" else ""
        record = f"{prefix}{host} {fields[0]} {fields[1]}\n".encode("ascii")
        with os.fdopen(os.dup(fd), "ab") as output:
            output.write(record)
            output.flush()
            os.fsync(output.fileno())
        return True
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        changed = enroll(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
    print("enrolled" if changed else "retained existing pin")
