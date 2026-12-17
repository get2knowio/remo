"""Every `remo` command and long flag in the getting-started guide exists
(spec 039 FR-035), and in the operator handbook and support matrix (spec 040 FR-022).

The guide's code blocks are the commands a new user copies; a renamed command
or flag must fail here rather than in someone's first session. Comments after
`#` are prose and are not checked; commands of provider plugins that are not
installed in this environment are skipped by name (their own test suites pin
their surface).
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import click
import pytest

from remo_cli.cli.main import cli

_DOCS = Path(__file__).resolve().parents[2] / "docs"
# The handbook and the support matrix are held to the same rule (spec 040 FR-022).
GUIDES = [_DOCS / "getting-started.md", _DOCS / "operator-handbook.md", _DOCS / "support-matrix.md"]
PLUGIN_GROUPS = {"ec2", "hetzner"}


def _commands(path: Path) -> list[list[str]]:
    text = path.read_text()
    found: list[list[str]] = []
    for block in re.findall(r"```bash\n(.*?)```", text, flags=re.DOTALL):
        for raw in block.splitlines():
            line = raw.split(" #", 1)[0].strip()
            if not line.startswith("remo "):
                continue
            found.append(shlex.split(line)[1:])
    return found


def _resolve(words: list[str]) -> tuple[click.Command, list[str]]:
    command: click.Command = cli
    rest = list(words)
    while isinstance(command, click.Group) and rest and not rest[0].startswith("-"):
        sub = command.get_command(click.Context(command), rest[0])
        if sub is None:
            break
        command = sub
        rest.pop(0)
    return command, rest


def _cases() -> list[tuple[str, list[str]]]:
    cases = []
    for guide in GUIDES:
        for words in _commands(guide):
            cases.append((f"{guide.name}: remo {' '.join(words)}", words))
    return cases


def test_the_guide_has_commands():
    assert len(_cases()) >= 15


@pytest.mark.parametrize("guide", GUIDES, ids=lambda p: p.name)
def test_every_guide_contributes_commands(guide: Path) -> None:
    # A guide whose bash blocks yield nothing would pass the check vacuously.
    assert _commands(guide), f"{guide.name} has no `remo` command in a bash block"


@pytest.mark.parametrize(("label", "words"), _cases(), ids=[c[0] for c in _cases()])
def test_command_and_flags_exist(label: str, words: list[str]) -> None:
    if words and words[0] in PLUGIN_GROUPS:
        pytest.skip(f"{words[0]} is a provider plugin, not installed here")
    command, rest = _resolve(words)
    if isinstance(command, click.Group):
        assert not rest or rest[0].startswith("-"), f"{label}: unknown subcommand {rest[0]!r}"
    known = {opt for param in command.params for opt in (*param.opts, *param.secondary_opts)}
    known |= {"--help", "-h"}
    for word in rest:
        if word.startswith("--"):
            flag = word.split("=", 1)[0]
            assert flag in known, f"{label}: {flag} is not an option of `{command.name}`"
