"""Shared helpers for the Markdown documentation gates (spec 040).

Offline only: links to other sites are never fetched. A repository-relative
link is checked for its target path and, for a Markdown target with an anchor,
for a heading that GitHub would give that anchor.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

_LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")


def github_slug(heading: str) -> str:
    """The anchor GitHub generates for a heading's text."""
    text = re.sub(r"<[^>]+>", "", heading)  # inline HTML
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links keep their text
    text = text.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)  # drop punctuation, keep word chars, hyphen, space
    return text.replace(" ", "-")


def headings(text: str) -> list[str]:
    """Heading texts outside fenced code blocks."""
    found: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _HEADING_RE.match(line)
        if m:
            found.append(m.group(2))
    return found


def anchors(text: str) -> set[str]:
    """Every anchor GitHub generates for *text*, duplicates numbered as it does."""
    seen: dict[str, int] = {}
    result: set[str] = set()
    for heading in headings(text):
        slug = github_slug(heading)
        n = seen.get(slug, 0)
        result.add(slug if n == 0 else f"{slug}-{n}")
        seen[slug] = n + 1
    return result


def strip_code(text: str) -> str:
    """*text* without fenced blocks or inline code spans (their brackets are not links)."""
    out: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append(re.sub(r"`[^`]*`", "", line))
    return "\n".join(out)


def links(text: str) -> list[str]:
    """Link targets in *text*, excluding images and anything inside code."""
    return _LINK_RE.findall(strip_code(text))


@dataclass(frozen=True)
class BrokenLink:
    target: str
    reason: str


def check_link(source: Path, target: str) -> BrokenLink | None:
    """None if *target* (as written in *source*) resolves; a reason otherwise.

    External (scheme) and mail links are not checked. A bare ``#anchor`` is
    checked against *source* itself.
    """
    if re.match(r"^[a-z][a-z0-9+.-]*:", target):
        return None
    path_part, _, anchor = target.partition("#")
    dest = source if not path_part else (source.parent / path_part).resolve()
    if not dest.exists():
        return BrokenLink(target, f"{dest} does not exist")
    if anchor and dest.suffix == ".md":
        if anchor not in anchors(dest.read_text(encoding="utf-8")):
            return BrokenLink(target, f"no heading with anchor #{anchor} in {dest.name}")
    return None


def broken_links(source: Path) -> list[BrokenLink]:
    text = source.read_text(encoding="utf-8")
    return [b for t in links(text) if (b := check_link(source, t)) is not None]


def remo_commands(text: str) -> list[list[str]]:
    """Argument lists of every ``remo …`` line in the bash code blocks of *text*.

    A ``#`` comment after the command is prose and is dropped.
    """
    found: list[list[str]] = []
    for block in re.findall(r"```(?:bash|sh|console)\n(.*?)```", text, flags=re.DOTALL):
        for raw in block.splitlines():
            line = raw.split(" #", 1)[0].strip()
            if line.startswith("$ "):
                line = line[2:]
            if not line.startswith("remo "):
                continue
            found.append(shlex.split(line)[1:])
    return found
