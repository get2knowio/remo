"""Every Docker base image is pinned by digest (#360).

A tag (`python:3.14-slim`) can be re-pointed by the registry; a digest cannot.
Each `FROM` names `image:tag@sha256:<index digest>`: the tag stays so readers
and Dependabot (which bumps both halves together) can see the line, and the
digest is the multi-architecture index so the amd64 and arm64 builds resolve
from the same reference. `FROM scratch` and `FROM <earlier stage>` name nothing
in a registry and are exempt.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
FROM = re.compile(r"^\s*FROM\s+(?P<rest>.+?)\s*$", re.IGNORECASE)
AS = re.compile(r"\s+AS\s+(?P<alias>\S+)$", re.IGNORECASE)


def dockerfiles(root: Path = REPO_ROOT) -> list[Path]:
    """Every tracked Dockerfile / Containerfile in the repository."""
    out = subprocess.run(
        ["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True
    ).stdout
    names = [
        n
        for n in out.splitlines()
        if re.search(r"(^|/)(Dockerfile|Containerfile)([.-][^/]*)?$", n)
        or n.endswith(".Dockerfile")
    ]
    return [root / n for n in sorted(names)]


def unpinned(text: str) -> list[str]:
    """The registry images *text*'s `FROM` lines name without a digest."""
    stages: set[str] = set()
    bad: list[str] = []
    for line in text.splitlines():
        m = FROM.match(line)
        if not m:
            continue
        rest = m["rest"]
        alias = AS.search(rest)
        if alias:
            rest = rest[: alias.start()]
        words = [w for w in rest.split() if not w.startswith("--")]
        image = words[0] if words else ""
        if image.lower() != "scratch" and image.lower() not in stages and not DIGEST.search(image):
            bad.append(image)
        if alias:
            stages.add(alias["alias"].lower())
    return bad


def test_there_are_dockerfiles_to_check() -> None:
    rel = {str(p.relative_to(REPO_ROOT)) for p in dockerfiles()}
    assert {"Dockerfile", "docker/Dockerfile"} <= rel


@pytest.mark.parametrize("path", dockerfiles(), ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_every_base_image_is_digest_pinned(path: Path) -> None:
    bad = unpinned(path.read_text(encoding="utf-8"))
    assert not bad, f"{path.relative_to(REPO_ROOT)}: FROM without @sha256: digest: {bad}"


@pytest.mark.parametrize("path", dockerfiles(), ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_pins_keep_the_tag(path: Path) -> None:
    # `image@sha256:…` alone pins too, but hides which release line it is and
    # leaves Dependabot nothing to bump the digest along.
    for line in path.read_text(encoding="utf-8").splitlines():
        if (m := FROM.match(line)) and "@sha256:" in m["rest"]:
            image = next(w for w in m["rest"].split() if not w.startswith("--"))
            name = image.split("@", 1)[0]
            assert ":" in name.rsplit("/", 1)[-1], f"{path.name}: pinned without a tag: {line}"


def test_the_check_catches_tags_and_exempts_stages_and_scratch() -> None:
    digest = "sha256:" + "a" * 64
    text = f"""
FROM python:3.14-slim AS builder
FROM --platform=$BUILDPLATFORM node:24-slim@{digest} AS web
FROM python:3.14-slim@sha256:short
FROM builder
from WEB as again
FROM scratch
FROM ghcr.io/owner/image:1.2@{digest}
FROM alpine
"""
    assert unpinned(text) == ["python:3.14-slim", "python:3.14-slim@sha256:short", "alpine"]
