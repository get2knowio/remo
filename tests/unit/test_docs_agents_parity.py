"""CLAUDE.md and AGENTS.md say the same thing (spec 040 FR-014).

They are the same orientation document for two kinds of agent and drifted
apart when only one was edited. They must be identical outside the
speckit-managed block, which each agent's context script writes in its own
wording.
"""

from __future__ import annotations

import re

from tests.unit._docs_helpers import REPO_ROOT

_BLOCK = re.compile(r"<!-- SPECKIT START -->.*?<!-- SPECKIT END -->", re.S)


def outside_speckit_block(text: str) -> str:
    return _BLOCK.sub("<!-- SPECKIT -->", text)


def first_difference(a: str, b: str) -> str:
    for n, (x, y) in enumerate(zip(a.splitlines(), b.splitlines(), strict=False), start=1):
        if x != y:
            return f"line {n}:\n  CLAUDE.md: {x}\n  AGENTS.md: {y}"
    return "one file is longer than the other"


def test_identical_outside_the_speckit_block() -> None:
    claude = outside_speckit_block((REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8"))
    agents = outside_speckit_block((REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8"))
    assert claude == agents, "CLAUDE.md and AGENTS.md differ; " + first_difference(claude, agents)


def test_only_the_block_may_differ() -> None:
    a = "x\n<!-- SPECKIT START -->\nplan A\n<!-- SPECKIT END -->\ny\n"
    b = "x\n<!-- SPECKIT START -->\nother words\n<!-- SPECKIT END -->\ny\n"
    assert outside_speckit_block(a) == outside_speckit_block(b)
    assert outside_speckit_block(a) != outside_speckit_block(a.replace("y", "z"))
