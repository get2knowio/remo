"""The pull-request title check (#361) stays wired the way release-please needs.

release-please reads Conventional Commit messages, and a squash merge's message
is the pull-request title, so `.github/workflows/pr-title.yml` checks titles.
These tests pin what makes that check useful and safe: it runs on every title
change, it holds no more than read access, its action is SHA-pinned, and its
type list accepts every type this repository actually uses — a type missing
from the list would turn every such pull request red.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import yaml

from tests.unit.test_actions_pinned import unpinned

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "pr-title.yml"
ACTION = "amannn/action-semantic-pull-request"

#: Types release-please maps into CHANGELOG.md sections by default. The config
#: (`release-please-config.json`) declares no `changelog-sections`, so these are
#: the defaults that decide what reaches the release notes.
CHANGELOG_TYPES = {"feat", "fix", "perf", "revert"}

#: Non-releasing types this repository uses. A floor that holds even where the
#: checkout is shallow (CI clones one commit) and the history test sees little.
USED_TYPES = {"chore", "docs", "ci", "test", "refactor", "build"}

#: `type(scope)!: subject` — the Conventional Commits header.
HEADER = re.compile(r"^(?P<type>[A-Za-z]+)(?:\([^)]*\))?!?: \S")


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _step() -> dict:
    steps = [
        s
        for job in _workflow()["jobs"].values()
        for s in job.get("steps", [])
        if str(s.get("uses", "")).startswith(f"{ACTION}@")
    ]
    assert len(steps) == 1, f"expected one {ACTION} step, found {len(steps)}"
    return steps[0]


def allowed_types() -> set[str]:
    return {t.strip() for t in _step()["with"]["types"].split() if t.strip()}


def title_passes(title: str, types: set[str]) -> bool:
    """The check's verdict, as the action applies it with this configuration."""
    m = HEADER.match(title)
    return bool(m) and m["type"] in types


def test_runs_on_every_title_change() -> None:
    wf = _workflow()
    on = wf.get("on", wf.get(True))
    assert set(on) == {"pull_request"}
    assert set(on["pull_request"]["types"]) == {"opened", "edited", "synchronize", "reopened"}


def test_holds_read_access_to_pull_requests_only() -> None:
    wf = _workflow()
    assert wf["permissions"] == {"pull-requests": "read"}
    for job in wf["jobs"].values():
        assert "permissions" not in job, "a job must not widen the workflow's permissions"


def test_action_is_sha_pinned() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert unpinned(text) == []
    assert re.search(rf"{ACTION}@[0-9a-f]{{40}} # v\d", text), "pin needs a version comment"


def test_allows_the_changelog_types_and_the_ones_in_use() -> None:
    missing = (CHANGELOG_TYPES | USED_TYPES) - allowed_types()
    assert not missing, f"pr-title.yml does not allow: {sorted(missing)}"


def test_allows_every_type_in_recent_history() -> None:
    git = shutil.which("git")
    assert git, "git is required to read the commit history"
    out = subprocess.run(
        [git, "log", "--format=%s", "-200", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    used = {m["type"] for line in out.splitlines() if (m := HEADER.match(line))}
    missing = used - allowed_types()
    assert not missing, f"types used in the last 200 commits but not allowed: {sorted(missing)}"


def test_the_rule_rejects_free_text_and_accepts_a_conventional_title() -> None:
    types = allowed_types()
    assert not title_passes("update stuff", types)
    assert not title_passes("Update stuff: more", types)
    assert not title_passes("feature: add a thing", types)
    assert title_passes("fix(cli): keep --json errors on stdout", types)
    assert title_passes("feat!: drop Python 3.10", types)
    assert title_passes("chore(deps): Bump the actions group across 1 directory", types)
    assert title_passes("chore(main): release 2.3.0", types)


def test_contributing_states_the_rule() -> None:
    text = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert "pr-title.yml" in text
    for t in sorted(CHANGELOG_TYPES | USED_TYPES):
        assert f"`{t}`" in text, f"CONTRIBUTING.md does not list the `{t}` type"
