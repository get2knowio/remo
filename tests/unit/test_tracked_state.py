"""No machine-local state or credential-shaped file is tracked (spec 040 FR-042).

Tool run state (resume checkpoints), local environment files and private keys
belong to one machine. `.gitignore` keeps new ones out; this test catches one
that is force-added or that predates the ignore rule. A tracked file deleted
in the working tree (a pending removal) does not count.
"""

from __future__ import annotations

import fnmatch
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# (pattern, why) — patterns are fnmatch globs against the repo-relative path.
FORBIDDEN = (
    (".maverick/checkpoints/*", "workflow-tool run state"),
    ("*.env", "local environment file"),
    (".env", "local environment file"),
    ("*/.env", "local environment file"),
    ("*.pem", "private key or certificate bundle"),
    ("id_rsa", "SSH private key"),
    ("*/id_rsa", "SSH private key"),
    ("id_ed25519", "SSH private key"),
    ("*/id_ed25519", "SSH private key"),
    ("*.vault", "Ansible vault"),
    ("secrets.yml", "secrets file"),
)


def tracked_files(root: Path = REPO_ROOT) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True
    ).stdout.decode()
    return [p for p in out.split("\0") if p and (root / p).exists()]


def violations(paths: list[str]) -> list[tuple[str, str]]:
    found = []
    for path in paths:
        for pattern, why in FORBIDDEN:
            if fnmatch.fnmatch(path, pattern):
                found.append((path, why))
                break
    return found


def test_the_listing_sees_the_repository() -> None:
    files = tracked_files()
    assert "pyproject.toml" in files and "README.md" in files


def test_no_local_state_or_credentials_are_tracked() -> None:
    bad = violations(tracked_files())
    assert not bad, "tracked files that must not be: " + ", ".join(f"{p} ({w})" for p, w in bad)


def test_the_patterns_catch_what_they_name() -> None:
    sample = [
        ".maverick/checkpoints/feature/x.json",
        "deploy/.env",
        "keys/id_ed25519",
        "certs/server.pem",
        ".env.example",
        "ansible/roles/nodejs/files/nodesource-repo.gpg.key",
        "docs/env.md",
    ]
    assert [p for p, _ in violations(sample)] == sample[:4]
