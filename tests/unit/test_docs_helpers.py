"""The documentation-gate helpers find what they claim to find (spec 040)."""

from __future__ import annotations

from pathlib import Path

from tests.unit._docs_helpers import (
    anchors,
    broken_links,
    check_link,
    github_slug,
    links,
    remo_commands,
)


def test_slug_matches_github() -> None:
    assert (
        github_slug("Upgrading from the built-in `aws` provider")
        == "upgrading-from-the-built-in-aws-provider"
    )
    assert github_slug("`--with`: web and plugins") == "--with-web-and-plugins"
    assert github_slug("SSH host trust — keys") == "ssh-host-trust--keys"
    assert (
        github_slug("Additive, remembered installs (`install.json`)")
        == "additive-remembered-installs-installjson"
    )


def test_duplicate_headings_are_numbered() -> None:
    assert anchors("# A\n## Notes\n## Notes\n```\n# not a heading\n```\n") == {
        "a",
        "notes",
        "notes-1",
    }


def test_links_skip_images_and_code() -> None:
    text = "[a](x.md) ![img](y.png) `[b](z.md)`\n```\n[c](w.md)\n```\n"
    assert links(text) == ["x.md"]


def test_check_link(tmp_path: Path) -> None:
    (tmp_path / "other.md").write_text("# Title\n## Part two\n")
    src = tmp_path / "src.md"
    src.write_text("# Here\n")
    assert check_link(src, "other.md#part-two") is None
    assert check_link(src, "#here") is None
    assert check_link(src, "https://example.invalid/x") is None
    missing = check_link(src, "nope.md")
    assert missing is not None and "does not exist" in missing.reason
    bad_anchor = check_link(src, "other.md#part-three")
    assert bad_anchor is not None and "no heading" in bad_anchor.reason


def test_broken_links_lists_each(tmp_path: Path) -> None:
    src = tmp_path / "s.md"
    src.write_text("[ok](s.md) [bad](gone.md) [bad2](#missing)\n")
    assert [b.target for b in broken_links(src)] == ["gone.md", "#missing"]


def test_remo_commands_from_bash_blocks() -> None:
    text = "```bash\nremo list --json   # inventory\n$ remo doctor web1\nls -la\n```\n```text\nremo shell\n```\n"
    assert remo_commands(text) == [["list", "--json"], ["doctor", "web1"]]
