"""The prerequisites table in docs/local.md is rendered from the code (spec 043 FR-004).

``providers/local_packages.CATALOG`` is the single source of truth for the
per-platform install commands; this test fails when the docs table and the
code disagree, and prints the table to paste between the markers.
"""

from __future__ import annotations

from tests.unit._docs_helpers import REPO_ROOT

from remo_cli.providers.local_packages import render_docs_table

START = "<!-- local-prereqs:start (generated from providers/local_packages.py; test_docs_local_prereqs.py) -->"
END = "<!-- local-prereqs:end -->"


def _block() -> str:
    text = (REPO_ROOT / "docs" / "local.md").read_text(encoding="utf-8")
    assert START in text and END in text, f"docs/local.md must keep the markers {START} / {END}"
    return text.split(START, 1)[1].split(END, 1)[0].strip("\n") + "\n"


def test_docs_table_matches_the_catalog() -> None:
    expected = render_docs_table()
    assert _block() == expected, (
        "docs/local.md's prerequisites table differs from providers/local_packages.CATALOG. "
        "Paste this between the markers:\n\n" + expected
    )


def test_table_has_one_row_per_catalog_entry() -> None:
    """A hand-added row is caught even if the renderer changed."""
    from remo_cli.providers.local_packages import CATALOG

    rows = [line for line in _block().splitlines() if line.startswith("| ") and "---" not in line]
    assert len(rows) == len(CATALOG) + 1  # header + one row per entry
