"""The published trust story matches the implemented release pipeline (spec 038 FR-019..FR-022)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SECURITY = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
INSTALL = (ROOT / "docs" / "install.md").read_text(encoding="utf-8")
LEDGER = ROOT / "specs" / "038-release-supply-chain" / "qualification.md"


def _section(text: str, heading: str, level: int = 2) -> str:
    hashes = "#" * level
    match = re.search(
        rf"^{hashes} {re.escape(heading)}\n(.*?)(?=^#{{1,{level}}} |\Z)", text, re.M | re.S
    )
    assert match, f"missing section '{hashes} {heading}'"
    return match.group(1)


REPORTING_PROMISE = (
    "The maintainer, [@pofallon](https://github.com/pofallon), acknowledges every report "
    "within 7 days. Once a report is confirmed, we share a plan for the fix; we do not "
    "promise a fix date. We follow a 90-day coordinated-disclosure window."
)


class TestSecurityPolicy:
    def test_keeps_private_reporting(self) -> None:
        assert "Report a vulnerability" in _section(SECURITY, "Reporting a Vulnerability")

    def test_keeps_the_shared_reporting_promise_word_for_word(self) -> None:
        assert REPORTING_PROMISE in _section(SECURITY, "Reporting a Vulnerability")

    def test_supported_versions_uses_the_shared_template(self) -> None:
        body = _section(SECURITY, "Supported versions")
        assert "**Status: rolling.** The latest release is supported." in body
        assert (
            "Security fixes ship in a new release on the latest supported line. "
            "We do not backport them unless a table here says so."
        ) in body
        assert "docs/support-matrix.md" in body

    def test_security_model_has_the_shared_headings_in_order(self) -> None:
        body = _section(SECURITY, "Security model")
        headings = re.findall(r"^### (.+)$", body, re.M)
        assert headings == [
            "What remo trusts",
            "What it protects, and from whom",
            "What it does not protect against",
            "Where secrets and credentials live",
            "How to verify a release",
        ]

    def test_release_steps_are_in_pipeline_order(self) -> None:
        body = _section(SECURITY, "Release integrity")
        steps = [
            "**Qualify**",
            "**Check**",
            "**Upload**",
            "**Attest**",
            "**Verify**",
            "**Attach `manifest.json` last.**",
        ]
        positions = [body.index(s) for s in steps]
        assert positions == sorted(positions)

    def test_release_integrity_promises(self) -> None:
        body = _section(SECURITY, "Release integrity")
        assert "never\n   overwritten" in body or "never overwritten" in body
        assert "never through PyPI" in body
        assert "draft" in body
        assert ".github/required-checks.json" in body
        assert "sbom.cdx.json" in body

    def test_user_verification_commands(self) -> None:
        body = _section(SECURITY, "How to verify a release", level=3)
        assert "sha256sum" in body and "shasum -a 256" in body
        assert "manifest.json" in body
        assert "gh attestation verify" in body and "--repo get2knowio/remo" in body


class TestInstallDocs:
    def test_trust_model_covers_every_link(self) -> None:
        body = _section(INSTALL, "Trust model")
        for subject in (
            "`install.sh` itself",
            "uv bootstrap",
            "first-party plugin wheels",
            "Third-party dependencies",
            "Third-party plugins",
        ):
            assert subject in body, subject
        assert "within the ranges the wheels declare" in body
        assert "previous one in place" in body

    def test_third_party_plugins_are_explicitly_trusted(self) -> None:
        body = _section(INSTALL, "Third-party plugins")
        assert "explicitly trusted" in body
        assert "not\nattested" in body or "not attested" in body

    def test_verifying_links_security_policy(self) -> None:
        body = _section(INSTALL, "Verifying a download")
        assert "SECURITY.md" in body and "sbom.cdx.json" in body


class TestQualificationLedger:
    def test_ledger_exists_with_columns(self) -> None:
        text = LEDGER.read_text(encoding="utf-8")
        assert "| Gate | Platform | Result | Evidence |" in text
        assert "Candidate" in text

    def test_every_not_run_row_links_an_issue(self) -> None:
        rows = [
            line
            for line in LEDGER.read_text(encoding="utf-8").splitlines()
            if line.startswith("|") and "NOT RUN" in line
        ]
        assert rows, "the ledger records no NOT RUN rows"
        for row in rows:
            assert re.search(r"#\d+", row), f"NOT RUN row without an issue: {row}"

    def test_no_pass_from_compile_or_scan_alone(self) -> None:
        for line in LEDGER.read_text(encoding="utf-8").splitlines():
            if line.startswith("|") and "| PASS |" in line:
                gate = line.split("|")[1].lower()
                assert not any(w in gate for w in ("compile", "codeql", "smoke")), line
