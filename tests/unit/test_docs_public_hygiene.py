"""Public docs stay honest about the web console and free of private material (spec 040 FR-011, FR-012, FR-040, FR-045).

- The browser terminal console is frozen. Every public page that mentions it
  must say so, the README section about it is a short notice rather than a
  pitch, and the removal policy reads the same in every place that states it.
- The pages added for launch readiness link to no private workspace and name
  no account identifier.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.unit._docs_helpers import REPO_ROOT, strip_code

POLICY = (
    "**Web console removal policy.** The web console will not be removed before the release "
    "after the one that ships a working browser IDE for every kind of host remo supports, and "
    "only after a check that nothing else depends on it; at least one release announces the "
    "removal in the changelog first."
)
POLICY_PAGES = (
    "README.md",
    "CONTRIBUTING.md",
    "docs/web-session-interface.md",
    "docs/support-matrix.md",
)

MENTION = re.compile(r"remo web\b|web console|remo-web", re.I)
LABEL = re.compile(r"deprecated|frozen|legacy", re.I)
# Historical records may describe the console as it was when it shipped.
HISTORICAL = {"docs/feature-history.md"}

NEW_PAGES = (
    "docs/support-matrix.md",
    "docs/operator-handbook.md",
    "docs/governance.md",
    ".github/ISSUE_TEMPLATE/bug_report.yml",
    ".github/ISSUE_TEMPLATE/feature_request.yml",
    ".github/ISSUE_TEMPLATE/config.yml",
    ".github/pull_request_template.md",
)
PRIVATE = re.compile(
    r"notion\.(so|site)|app\.notion\.com|docs\.google\.com|"  # private workspaces
    r"\b\d{12}\b|"  # a cloud account number
    r"arn:aws:[a-z0-9-]+:[a-z0-9-]*:\d{12}",
    re.I,
)
PITCH = ("streams a real interactive terminal", "no local CLI", "no SSH keys on the client")


def _flat(text: str) -> str:
    return " ".join(text.split())


def public_pages() -> list[str]:
    pages = ["README.md", "CONTRIBUTING.md", "SECURITY.md"]
    pages += sorted(str(p.relative_to(REPO_ROOT)) for p in (REPO_ROOT / "docs").glob("*.md"))
    return pages


@pytest.mark.parametrize("page", POLICY_PAGES)
def test_the_removal_policy_reads_the_same_everywhere(page: str) -> None:
    assert POLICY in _flat((REPO_ROOT / page).read_text(encoding="utf-8")), (
        f"{page} lacks the removal policy"
    )


def unlabelled_mention(text: str) -> bool:
    # The label must be prose: `@dataclass(frozen=True)` in a code sample says
    # nothing about the console.
    return bool(MENTION.search(text)) and not LABEL.search(strip_code(text))


@pytest.mark.parametrize("page", [p for p in public_pages() if p not in HISTORICAL])
def test_every_page_that_mentions_the_console_says_it_is_frozen(page: str) -> None:
    assert not unlabelled_mention((REPO_ROOT / page).read_text(encoding="utf-8")), (
        f"{page} mentions the web console without saying it is deprecated/frozen"
    )


def readme_web_section() -> str:
    text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    match = re.search(r"^## Web Session Interface\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, "README has no Web Session Interface section"
    return match.group(1)


def test_readme_web_section_is_a_short_notice() -> None:
    body = readme_web_section()
    assert "Deprecated and frozen" in body
    prose = [ln for ln in body.splitlines() if ln.strip() and ln.strip() != "---"]
    assert len(prose) <= 15, f"README web section has {len(prose)} lines; keep it a short notice"
    for phrase in PITCH:
        assert phrase not in body, f"README web section still pitches the console: {phrase!r}"


def test_readme_intro_names_the_browser_editor_command() -> None:
    intro = (REPO_ROOT / "README.md").read_text(encoding="utf-8").split("## Installation", 1)[0]
    assert "`remo ide`" in intro and "planned" not in intro and "not available" not in intro


@pytest.mark.parametrize("page", NEW_PAGES)
def test_new_pages_carry_no_private_material(page: str) -> None:
    hits = PRIVATE.findall((REPO_ROOT / page).read_text(encoding="utf-8"))
    assert not hits, f"{page}: private-looking material {hits}"


def test_governance_names_its_sources_of_truth() -> None:
    text = _flat((REPO_ROOT / "docs" / "governance.md").read_text(encoding="utf-8"))
    assert ".github/required-checks.json" in text
    assert "private vulnerability reporting" in text
    assert "never rewritten" in text


# --- the checks themselves can fail ------------------------------------------------


def test_detectors_fire_on_bad_input(tmp_path: Path) -> None:
    assert unlabelled_mention("Run `remo web serve` to get a terminal.")
    assert not unlabelled_mention("The deprecated web console.")
    assert not unlabelled_mention("Nothing about it here.")
    assert unlabelled_mention("Run `remo web serve`.\n```python\n@dataclass(frozen=True)\n```\n")
    assert unlabelled_mention("Run `remo web serve` (`legacy_names`).")
    assert PRIVATE.search("see https://app.notion.com/p/abc")
    assert PRIVATE.search("account 123456789012")
    assert not PRIVATE.search("issue #356 and sha 3d3c42e")
    assert POLICY not in _flat("The web console will be removed some day.")
