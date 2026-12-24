"""What to install for a component remo knows of but does not have (#94).

A default install carries no provider SDK and no provider Ansible collection:
each first-party provider is its own distribution, reachable as an extra of
``remo-cli`` and as an ``install.sh --with`` name (#258). When one is absent its
command simply does not exist, so the only place to say how to get it is here.

The names are read from the installed ``remo-cli`` distribution's own metadata
(its ``Provides-Extra`` / ``Requires-Dist``), never listed in this module, so
core names no provider and a new first-party plugin needs no change here.
"""

from __future__ import annotations

import re
from importlib import metadata

INSTALL_SCRIPT_URL = "https://raw.githubusercontent.com/get2knowio/remo/main/install.sh"

_DIST = "remo-cli"
# `remo-provider-foo; extra == "foo"` -> ("remo-provider-foo", "foo")
_EXTRA_REQUIREMENT = re.compile(
    r"""^\s*(?P<dist>[A-Za-z0-9][A-Za-z0-9._-]*)[^;]*;.*\bextra\s*==\s*["'](?P<extra>[^"']+)["']"""
)


def install_command(name: str) -> str:
    """The one-line remedy for a missing component called *name*."""
    return (
        f"curl -fsSL {INSTALL_SCRIPT_URL} | bash -s -- --with {name} "
        f"(from a source checkout: uv sync --extra {name})"
    )


def _normalize(dist: str) -> str:
    return re.sub(r"[-_.]+", "-", dist).lower()


def _is_installed(dist: str) -> bool:
    try:
        metadata.distribution(dist)
    except metadata.PackageNotFoundError:
        return False
    return True


def missing_first_party_component(name: str) -> bool:
    """Whether *name* is an extra of ``remo-cli`` that brings in a first-party
    ``remo-*`` distribution which is not installed.

    Extras that only pull third-party packages (``dev``, ``web``) do not count:
    the first is not something a user installs, and the second has its own
    always-present command that explains itself. Any failure to read the
    metadata (a broken or unusual install) answers ``False`` — this only
    decides whether to add a hint to an error that is raised anyway.
    """
    try:
        requires = metadata.distribution(_DIST).requires or []
    except metadata.PackageNotFoundError:
        return False
    for requirement in requires:
        match = _EXTRA_REQUIREMENT.match(requirement)
        if match is None or match.group("extra") != name:
            continue
        dist = _normalize(match.group("dist"))
        if dist.startswith("remo-") and dist != _DIST and not _is_installed(dist):
            return True
    return False
