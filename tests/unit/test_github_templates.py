"""Issue forms, the PR template and the contributor guide ask for what a maintainer needs (spec 040 FR-030, FR-031)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.unit._docs_helpers import REPO_ROOT, headings

TEMPLATES = REPO_ROOT / ".github" / "ISSUE_TEMPLATE"


def _form(name: str) -> dict:
    data = yaml.safe_load((TEMPLATES / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict) and data.get("name") and data.get("description"), name
    return data


def required_ids(form: dict) -> set[str]:
    return {
        item["id"]
        for item in form.get("body", [])
        if item.get("type") != "markdown" and (item.get("validations") or {}).get("required")
    }


def test_bug_report_requires_the_reproduction_details() -> None:
    assert {
        "version",
        "workstation",
        "host",
        "transport",
        "steps",
        "expected",
        "actual",
    } <= required_ids(_form("bug_report.yml"))


def test_bug_report_offers_wsl2_not_native_windows() -> None:
    form = _form("bug_report.yml")
    workstation = next(i for i in form["body"] if i.get("id") == "workstation")
    options = workstation["attributes"]["options"]
    assert "Windows (WSL2)" in options
    assert not any(o.startswith("Windows") and "WSL2" not in o for o in options)


def test_feature_request_parses_and_requires_a_problem() -> None:
    assert {"problem", "proposal"} <= required_ids(_form("feature_request.yml"))


def test_every_form_item_has_a_unique_id() -> None:
    for name in ("bug_report.yml", "feature_request.yml"):
        ids = [i["id"] for i in _form(name)["body"] if i.get("type") != "markdown"]
        assert len(ids) == len(set(ids)), name


def test_config_disables_blank_issues_and_routes_security_privately() -> None:
    config = yaml.safe_load((TEMPLATES / "config.yml").read_text(encoding="utf-8"))
    assert config["blank_issues_enabled"] is False
    urls = [link["url"] for link in config["contact_links"]]
    assert any(u.endswith("/security/advisories/new") for u in urls)


def test_pr_template_names_the_gates() -> None:
    text = (REPO_ROOT / ".github" / "pull_request_template.md").read_text(encoding="utf-8")
    for needle in (
        "ruff check",
        "mypy",
        "--no-extra hetzner --no-extra ec2",
        "required-checks.json",
        "Conventional Commits",
    ):
        assert needle in text, needle


@pytest.mark.parametrize(
    "section",
    [
        "Provider contract and entry point",
        "Generated types",
        "Running the tests as CI does",
        "Reproducing an issue",
    ],
)
def test_contributing_has_the_section(section: str) -> None:
    assert section in headings((REPO_ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8"))


def test_required_ids_ignores_optional_fields(tmp_path: Path) -> None:
    form = {
        "body": [
            {"type": "markdown", "attributes": {"value": "x"}},
            {"type": "input", "id": "a", "validations": {"required": True}},
            {"type": "input", "id": "b"},
        ]
    }
    assert required_ids(form) == {"a"}
