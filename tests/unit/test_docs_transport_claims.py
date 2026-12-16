"""Transport docs must claim only what has been tested (spec 037, Principle VIII).

The SSM connector has been verified live for one deployment shape, before the
switch from Zellij to tmux. These checks keep it labelled a preview wherever it
is presented, keep every connector "no inbound ports" statement qualified by
its evidence, and keep the transport guide's links and commands real.
"""

from __future__ import annotations

import re
from pathlib import Path

import click
import pytest

from remo_cli.cli.main import cli

REPO_ROOT = Path(__file__).resolve().parents[2]

# Documents that present the connector to a reader. docs/feature-history.md is
# a historical log and is deliberately not checked.
CONNECTOR_SURFACES = (
    "README.md",
    "docs/ssm-connector.md",
    "docs/transports.md",
    "docs/ec2.md",
)

# Words that tie a reachability claim to its evidence or mark it as a goal.
# "preview" is not one: a preview label names no evidence (FR-017).
QUALIFIERS = ("verified", "tested", "by design", "designed", "evidence")

_UNIT_START = re.compile(r"^\s*(?:[-*] |\| |#|> )")


def _read(rel: str) -> str:
    return (REPO_ROOT / rel).read_text()


def _units(text: str) -> list[str]:
    """Split markdown into paragraphs, list items, table rows, headings and
    single code lines."""
    units: list[str] = []
    current: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
        if in_fence or not line.strip() or _UNIT_START.match(line):
            if current:
                units.append(" ".join(current))
            current = [line.strip()] if line.strip() else []
            continue
        current.append(line.strip())
    if current:
        units.append(" ".join(current))
    return units


def _unqualified_connector_claims(text: str) -> list[str]:
    bad = []
    for unit in _units(text):
        # "no-inbound-ports" and "inbound  ports" are the same claim.
        lowered = " ".join(unit.lower().replace("*", "").replace("-", " ").split())
        if "connector" not in lowered or "inbound port" not in lowered:
            continue
        if not any(word in lowered for word in QUALIFIERS):
            bad.append(unit)
    return bad


@pytest.mark.parametrize("rel", CONNECTOR_SURFACES)
def test_no_unqualified_connector_inbound_port_claim(rel: str) -> None:
    assert _unqualified_connector_claims(_read(rel)) == []


def test_the_check_catches_an_unqualified_claim() -> None:
    claim = "The connector needs **no inbound ports** and reaches any host.\n"
    assert _unqualified_connector_claims(claim) == [claim.strip()]
    assert _unqualified_connector_claims("The connector needs no inbound ports (verified for one shape).\n") == []
    # Hyphenated, emphasised or wrapped, it is the same claim.
    assert _unqualified_connector_claims("The connector needs no-inbound-ports.\n")
    assert _unqualified_connector_claims("The connector: **no inbound\nports**.\n")
    # A preview label is not evidence.
    assert _unqualified_connector_claims("The connector (preview) needs no inbound ports.\n")
    # EC2's own SSM transport is not the connector and is tested by the paid smoke.
    assert _unqualified_connector_claims("All instances use SSM Session Manager - no inbound ports.\n") == []


@pytest.mark.parametrize("rel", ("README.md", "docs/ssm-connector.md", "docs/transports.md"))
def test_connector_is_labelled_preview(rel: str) -> None:
    assert "preview" in _read(rel).lower()


def test_readme_connector_paragraph_and_command_block_say_preview() -> None:
    units = [u for u in _units(_read("README.md")) if "connector" in u.lower()]
    assert units
    paragraph = next(u for u in units if "SSM connector" in u and "enroll" in u)
    assert "preview" in paragraph.lower()
    lines = _read("README.md").splitlines()
    block_header = next(line for line in lines if line.startswith("# SSM connector"))
    assert "preview" in block_header.lower()


def test_connector_doc_opens_with_the_preview_banner() -> None:
    head = _read("docs/ssm-connector.md").split("## Architecture", 1)[0]
    assert "**Preview**" in head
    assert "#what-has-been-verified" in head


def test_connector_doc_mentions_zellij_only_as_pre_tmux_history() -> None:
    for unit in _units(_read("docs/ssm-connector.md")):
        if "zellij" in unit.lower():
            assert "tmux" in unit.lower(), unit


def test_connector_doc_separates_the_shell_transport_from_any_browser_ide() -> None:
    text = _read("docs/ssm-connector.md")
    assert "## Not a browser IDE transport" in text
    section = " ".join(text.split("## Not a browser IDE transport", 1)[1].split("\n## ", 1)[0].split())
    assert "InteractiveCommands" in section
    assert "not supported" in section and "not been tested" in section


def test_connector_doc_records_the_unrun_live_gate() -> None:
    text = _read("docs/ssm-connector.md")
    assert "## What has been verified" in text
    assert "2026-09-29" in text
    assert "NOT RUN" in text
    assert "quickstart.md" in text


def test_transport_guide_covers_every_transport_and_capability() -> None:
    text = _read("docs/transports.md")
    for transport in ("Direct SSH", "SSH over SSM", "SSM connector", "Local host"):
        assert transport in text, transport
    for capability in ("remo shell", "remo resume", "-L", "remo cp", "IDE"):
        assert capability in text, capability
    for section in ("## Reachability", "## Authentication", "## Known open issues"):
        assert section in text, section
    assert "TargetNotConnected" in text
    assert "SSM is optional" in text


def test_transport_guide_relative_links_resolve() -> None:
    doc = REPO_ROOT / "docs/transports.md"
    links = re.findall(r"\]\(([^)]+)\)", doc.read_text())
    assert links
    for link in links:
        if re.match(r"^[a-z]+://", link) or link.startswith("#"):
            continue
        target = (doc.parent / link.split("#", 1)[0]).resolve()
        assert target.exists(), link


def _resolves(words: list[str]) -> bool:
    command: click.Command = cli
    for word in words:
        if not isinstance(command, click.Group):
            return True
        sub = command.commands.get(word)
        if sub is None:
            return False
        command = sub
    return True


def test_transport_guide_names_only_real_commands() -> None:
    commands = re.findall(r"`remo ([a-z][a-z-]*(?: [a-z][a-z-]*)?)", _read("docs/transports.md"))
    assert commands
    for command in commands:
        assert _resolves(command.split()), command
