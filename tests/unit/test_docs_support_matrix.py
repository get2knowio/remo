"""The support matrix claims only what its evidence shows (spec 040, FR-001..FR-006, FR-010).

Format contract: specs/040-docs-governance/contracts/support-matrix.md. Every
row carries one status from a fixed vocabulary and evidence that can be checked
offline: repository links (path and anchor), `lane:<workflow>#<job>` tokens
naming a job id that exists, and issue numbers. A Supported row must cite a CI
lane or a committed qualification record; an Unverified row must say NOT RUN
and name its tracking issue.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import click
import pytest
import yaml

from remo_cli.cli.main import cli
from remo_cli.core.remo_host_client import SUPPORTED_PROTOCOL_RANGE
from tests.unit._docs_helpers import REPO_ROOT, check_link, links

MATRIX = REPO_ROOT / "docs" / "support-matrix.md"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"

AREAS = (
    "Workstation",
    "Hosts",
    "Container engine and devcontainer runtime",
    "Providers",
    "Transports",
    "Python",
    "Optional components",
)
STATUSES = {"Supported", "Preview", "Unverified", "Unsupported", "Planned", "Deprecated"}
HEADER = "| Combination | Status | Evidence | Notes |"
LANE_RE = re.compile(r"`lane:([A-Za-z0-9_.-]+)#([A-Za-z0-9_-]+)`")
ISSUE_RE = re.compile(r"(?<![\w/&])#(\d+)\b")
EVIDENCE_FILE_RE = re.compile(r"specs/[^/]+/(evidence|qualification|baseline)\.md")


@dataclass(frozen=True)
class Row:
    area: str
    combination: str
    status: str
    evidence: str


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def sections(text: str) -> dict[str, str]:
    """Level-2 section bodies keyed by heading text."""
    parts = re.split(r"^## (.+)$", text, flags=re.M)
    return {parts[i].strip(): parts[i + 1] for i in range(1, len(parts), 2)}


def parse_rows(area: str, body: str) -> list[Row]:
    lines = [ln for ln in body.splitlines() if ln.startswith("|")]
    assert lines, f"{area}: no table"
    assert lines[0].strip() == HEADER, f"{area}: header must be {HEADER!r}"
    rows = []
    for line in lines[2:]:
        cells = _cells(line)
        assert len(cells) == 4, f"{area}: row needs 4 cells: {line}"
        rows.append(Row(area, cells[0], cells[1].replace("*", "").strip(), cells[2]))
    return rows


def _job_ids(stem: str) -> set[str]:
    path = WORKFLOWS / f"{stem}.yml"
    if not path.is_file():
        return set()
    return set((yaml.safe_load(path.read_text()) or {}).get("jobs", {}))


def row_problems(row: Row, source: Path = MATRIX) -> list[str]:
    """Every rule the row breaks (empty when it is valid)."""
    where = f"{row.area} / {row.combination}"
    problems = []
    if not row.combination:
        problems.append(f"{where}: empty combination")
    if row.status not in STATUSES:
        problems.append(f"{where}: unknown status {row.status!r}")
    lanes = LANE_RE.findall(row.evidence)
    targets = links(row.evidence)
    issues = ISSUE_RE.findall(row.evidence)
    if not (lanes or targets or issues):
        problems.append(f"{where}: no evidence token")
    for stem, job in lanes:
        if job not in _job_ids(stem):
            problems.append(
                f"{where}: lane:{stem}#{job} names no job in .github/workflows/{stem}.yml"
            )
    for target in targets:
        broken = check_link(source, target)
        if broken:
            problems.append(f"{where}: {broken.target}: {broken.reason}")
    if row.status == "Supported" and not (
        lanes or any(EVIDENCE_FILE_RE.search(t) for t in targets)
    ):
        problems.append(f"{where}: Supported needs a lane: token or a qualification record")
    if row.status == "Unverified" and not ("NOT RUN" in row.evidence and issues):
        problems.append(f"{where}: Unverified needs 'NOT RUN' and a tracking issue")
    return problems


def all_rows() -> list[Row]:
    found = sections(MATRIX.read_text(encoding="utf-8"))
    rows: list[Row] = []
    for area in AREAS:
        assert area in found, f"missing section '## {area}'"
        rows.extend(parse_rows(area, found[area]))
    return rows


def test_areas_in_order_then_compatibility() -> None:
    headings = list(sections(MATRIX.read_text(encoding="utf-8")))
    expected = [*AREAS, "Versions and compatibility"]
    assert [h for h in headings if h in expected] == expected


@pytest.mark.parametrize("row", all_rows(), ids=lambda r: f"{r.area}/{r.combination[:40]}")
def test_row_is_valid(row: Row) -> None:
    assert row_problems(row) == []


def test_combinations_unique_per_area() -> None:
    seen: set[tuple[str, str]] = set()
    for row in all_rows():
        key = (row.area, row.combination)
        assert key not in seen, f"duplicate row {key}"
        seen.add(key)


def test_windows_native_and_wsl2_are_separate_rows() -> None:
    work = [r for r in all_rows() if r.area == "Workstation"]
    native = [r for r in work if r.combination.startswith("Windows (native)")]
    wsl = [r for r in work if r.combination.startswith("Windows (WSL2)")]
    assert len(native) == 1 and len(wsl) == 1
    assert native[0].status == "Unsupported"


def _has_ide_command() -> bool:
    return cli.get_command(click.Context(cli), "ide") is not None


def test_no_ide_row_claims_more_than_the_cli_has() -> None:
    ide_rows = [r for r in all_rows() if re.search(r"\bIDE\b", r.combination)]
    assert ide_rows, "the matrix must state the browser IDE's status"
    if not _has_ide_command():
        for row in ide_rows:
            assert row.status in {"Planned", "Unsupported"}, (
                f"{row.combination}: {row.status} without `remo ide`"
            )


def test_protocol_statement_matches_the_client() -> None:
    body = sections(MATRIX.read_text(encoding="utf-8"))["Versions and compatibility"]
    low, high = SUPPORTED_PROTOCOL_RANGE
    phrase = (
        f"host protocol version `{low}`"
        if low == high
        else f"host protocol versions `{low}` to `{high}`"
    )
    assert phrase in body, f"the compatibility section must say {phrase!r}"


@pytest.mark.parametrize(
    "target",
    [
        "install.md#switching-from-a-pypi-install",
        "upgrading-to-tmux.md",
        "web-session-interface.md",
        "ec2.md#upgrading-from-the-built-in-aws-provider",
        "providers.md#registry-backup-and-recovery",
    ],
)
def test_every_migration_guide_is_linked(target: str) -> None:
    body = sections(MATRIX.read_text(encoding="utf-8"))["Versions and compatibility"]
    assert target in links(body)


@pytest.mark.parametrize(
    "doc",
    ["README.md", "docs/install.md", "docs/getting-started.md", "docs/transports.md"],
)
def test_entry_points_link_to_the_matrix(doc: str) -> None:
    source = REPO_ROOT / doc
    hits = [
        t
        for t in links(source.read_text(encoding="utf-8"))
        if t.split("#")[0].endswith("support-matrix.md")
    ]
    assert hits, f"{doc} must link to docs/support-matrix.md"
    assert all(check_link(source, t) is None for t in hits)


# --- the rules themselves can fail ------------------------------------------------


def _row(status: str, evidence: str) -> Row:
    return Row("Test", "Something", status, evidence)


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (_row("Workable", "`lane:ci#test`"), "unknown status"),
        (_row("Preview", "nothing here"), "no evidence token"),
        (_row("Supported", "`lane:ci#no-such-job`"), "names no job"),
        (_row("Supported", "`lane:no-such-workflow#test`"), "names no job"),
        (_row("Preview", "[x](no-such-file.md)"), "does not exist"),
        (_row("Preview", "[x](install.md#no-such-heading)"), "no heading with anchor"),
        (_row("Supported", "#342"), "Supported needs"),
        (_row("Supported", "[guide](local.md)"), "Supported needs"),
        (_row("Unverified", "#342"), "Unverified needs"),
        (_row("Unverified", "NOT RUN"), "Unverified needs"),
    ],
)
def test_a_bad_row_is_reported(row: Row, expected: str) -> None:
    problems = row_problems(row)
    assert any(expected in p for p in problems), problems


@pytest.mark.parametrize(
    "row",
    [
        _row("Supported", "`lane:ci#test`"),
        _row("Supported", "[evidence](../specs/037-transport-qualification/evidence.md)"),
        _row("Unverified", "NOT RUN — #342"),
        _row("Planned", "#335"),
    ],
)
def test_a_good_row_passes(row: Row) -> None:
    assert row_problems(row) == []


def test_a_table_with_the_wrong_header_is_refused() -> None:
    with pytest.raises(AssertionError, match="header"):
        parse_rows("Test", "| Thing | Status |\n|---|---|\n| a | Supported |\n")
