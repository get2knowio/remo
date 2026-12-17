"""The operator handbook covers every operating topic and its links resolve (spec 040 FR-020..FR-022).

The handbook is an index of rules with links to the authoritative procedures,
so a link that stops resolving silently strands an operator. This also checks
the relative links of every page spec 040 added or reconciled. Its `remo`
commands are checked against the CLI by test_docs_getting_started.py.
"""

from __future__ import annotations

import pytest

from tests.unit._docs_helpers import REPO_ROOT, broken_links, headings

HANDBOOK = REPO_ROOT / "docs" / "operator-handbook.md"

TOPICS = (
    "SSH host trust",
    "Credentials",
    "Local provisioning",
    "Remote provisioning",
    "Costs",
    "Snapshots and restore",
    "Registry backup",
    "Upgrades",
    "Teardown",
    "Container stop rule",
    "IDE network boundary",
    "Troubleshooting",
)

CHECKED_PAGES = (
    "docs/operator-handbook.md",
    "docs/support-matrix.md",
    "docs/governance.md",
    "docs/getting-started.md",
    "docs/install.md",
    "docs/transports.md",
    "docs/web-session-interface.md",
    "docs/maintaining-claude-md.md",
    "README.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
)


def _sections(text: str) -> dict[str, str]:
    parts = text.split("\n## ")
    return {
        p.split("\n", 1)[0].strip(): p.split("\n", 1)[1] if "\n" in p else "" for p in parts[1:]
    }


def test_every_topic_has_a_section() -> None:
    found = headings(HANDBOOK.read_text(encoding="utf-8"))
    missing = [t for t in TOPICS if t not in found]
    assert not missing, f"handbook is missing sections: {missing}"


@pytest.mark.parametrize("topic", TOPICS)
def test_every_topic_links_somewhere(topic: str) -> None:
    body = _sections(HANDBOOK.read_text(encoding="utf-8"))[topic]
    assert "](" in body, f"'{topic}' must link to its authoritative section"


def test_the_ide_topic_describes_the_shipped_boundary() -> None:
    body = _sections(HANDBOOK.read_text(encoding="utf-8"))["IDE network boundary"]
    assert "remo ide" in body and "No browser IDE is available yet" not in body
    # What the boundary rests on must be stated, not implied.
    for phrase in ("unix socket", "AllowStreamLocalForwarding", "single-use", "--logout"):
        assert phrase in body, f"the IDE boundary must mention {phrase!r}"


@pytest.mark.parametrize("page", CHECKED_PAGES)
def test_relative_links_resolve(page: str) -> None:
    broken = broken_links(REPO_ROOT / page)
    assert not broken, "\n".join(f"{page}: {b.target}: {b.reason}" for b in broken)


def test_a_missing_topic_is_reported(tmp_path) -> None:
    fake = tmp_path / "h.md"
    fake.write_text("# H\n## Costs\n[x](h.md)\n")
    found = headings(fake.read_text())
    assert [t for t in TOPICS if t not in found] == [t for t in TOPICS if t != "Costs"]
