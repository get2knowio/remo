"""Every third-party action is pinned to a full commit SHA (spec 040 FR-041).

A tag (`@v3`) can be moved by whoever controls the action's repository; a
40-hex commit SHA cannot. The release workflows already had their own checks;
this one covers every workflow and every composite action, so a new file or a
new step cannot slip through. Local actions (`./…`) and `docker://` images are
exempt (a docker reference is pinned by digest elsewhere, not by this rule).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SHA = re.compile(r"^[0-9a-f]{40}$")
USES = re.compile(r"^\s*(?:-\s+)?uses:\s*['\"]?([^'\"\s#]+)")


def action_files(root: Path = REPO_ROOT) -> list[Path]:
    gh = root / ".github"
    files = sorted((gh / "workflows").glob("*.y*ml"))
    files += sorted((gh / "actions").glob("*/action.y*ml"))
    return files


def unpinned(text: str) -> list[str]:
    """The external `uses:` references in *text* that are not SHA-pinned."""
    bad = []
    for line in text.splitlines():
        m = USES.match(line)
        if not m:
            continue
        ref = m.group(1)
        if ref.startswith("./") or ref.startswith("docker://"):
            continue
        _, _, pin = ref.partition("@")
        if not SHA.match(pin):
            bad.append(ref)
    return bad


def test_there_are_files_to_check() -> None:
    names = {p.name for p in action_files()}
    assert "ci.yml" in names and "release-please.yml" in names
    assert any(p.name == "action.yml" for p in action_files())


@pytest.mark.parametrize("path", action_files(), ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_every_external_action_is_sha_pinned(path: Path) -> None:
    bad = unpinned(path.read_text(encoding="utf-8"))
    assert not bad, f"{path.relative_to(REPO_ROOT)}: not pinned to a commit SHA: {bad}"


def test_the_check_catches_tags_branches_and_short_shas() -> None:
    text = """
jobs:
  a:
    steps:
      - uses: actions/checkout@v4
      - uses: owner/repo@main
      - uses: owner/repo@3d3c42e
      - uses: owner/repo/sub@3d3c42e5aac5ba805825da76410c181273ba90b1 # v1
      - uses: ./.github/actions/local
      - uses: docker://alpine:3
  b:
    uses: owner/repo/.github/workflows/reuse.yml@v1
"""
    assert unpinned(text) == [
        "actions/checkout@v4",
        "owner/repo@main",
        "owner/repo@3d3c42e",
        "owner/repo/.github/workflows/reuse.yml@v1",
    ]
