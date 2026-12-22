"""Say when a host's remo scripts are older than this CLI.

The host-side scripts (``remo-host``, ``remo-ide.sh``, ``remo-lib.sh``, …) are
copied onto a host by ``remo local setup`` or by provisioning, and only a
re-run refreshes them. Upgrading the CLI alone leaves the old scripts in place,
so a fix that lives in them never arrives and the command fails as before with
nothing saying why. This module prints one line on stderr when that is the
case, naming the host, both versions and the command that refreshes them. It
never refuses anything: the command goes on.

Where the scripts version comes from, without a new round trip:

* the local host: its ``~/.remo-version`` marker, read when a host-side command
  is about to run there (:meth:`~remo_cli.core.host_access.LocalAccess`);
* any other host: the ``host_tools_version`` its ``remo-host capabilities``
  answer already carries, for the commands that ask it (``remo ide``,
  ``remo projects move``).

``remo shell`` and ``remo doctor`` compare versions themselves (an upgrade
offer, a check row); they call :func:`mark_reported` / :func:`suppress` so the
same fact is not said twice.

Only plain releases and pre-releases are compared (``5.0.0rc7 < 5.0.0rc9 <
5.0.0``). An unknown, unparsable or development (``.dev`` / ``+local``)
version on either side says nothing: a source checkout's version moves with
every commit and is not something ``remo local setup`` can match. Scripts
newer than the CLI say nothing either: the protocol range already refuses a
host the CLI cannot talk to, and ``remo shell`` / ``remo doctor`` name
``remo self-update`` for that case.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from remo_cli.models.host import KnownHost

__all__ = [
    "local_scripts_version",
    "mark_reported",
    "note_local_host",
    "note_scripts_version",
    "stale_scripts_message",
    "suppress",
]

# A release or pre-release, nothing else: ``5.0.0``, ``v5.0.0``, ``5.0.0rc9``,
# ``5.0.0-rc.9``, ``5.0.0b1``. Dev and local-version builds do not match.
_RELEASE_RE = re.compile(r"v?\d+\.\d+\.\d+(?:[.-]?(?:rc|alpha|beta|a|b)\.?\d+)?")

#: Hosts already warned about (or whose versions another check already
#: reported) in this process — one command invocation.
_reported: set[str] = set()
_suppressed = False


def _comparable(version: str | None) -> str | None:
    """*version* stripped, or ``None`` when it is not a release / pre-release."""
    if not version:
        return None
    text = version.strip()
    return text if _RELEASE_RE.fullmatch(text) else None


def stale_scripts_message(
    host: KnownHost,
    scripts_version: str | None,
    cli_version: str,
    *,
    host_kind: str | None = None,
) -> str | None:
    """The warning for *host*, or ``None`` when its scripts are not older."""
    from remo_cli.core.known_hosts import upgrade_command_for  # noqa: PLC0415
    from remo_cli.core.version import version_is_newer  # noqa: PLC0415

    scripts, cli = _comparable(scripts_version), _comparable(cli_version)
    if scripts is None or cli is None or not version_is_newer(cli, scripts):
        return None
    command = upgrade_command_for(host, host_kind=host_kind)
    return (
        f"Warning: the remo scripts on '{host.name}' are v{scripts.lstrip('v')}, older than "
        f"this remo (v{cli.lstrip('v')}); fixes in the newer scripts do not apply there "
        f"until you run: {command}"
    )


def note_scripts_version(
    host: KnownHost, scripts_version: str | None, *, host_kind: str | None = None
) -> None:
    """Warn once on stderr if *host*'s scripts are older than this CLI."""
    from remo_cli.core.output import print_warning  # noqa: PLC0415
    from remo_cli.core.version import get_current_version  # noqa: PLC0415

    if _suppressed or host.name in _reported:
        return
    try:
        message = stale_scripts_message(
            host, scripts_version, get_current_version(), host_kind=host_kind
        )
    except Exception:  # noqa: BLE001 — a warning must never break the command
        return
    if message is None:
        return
    _reported.add(host.name)
    print_warning(message)


def local_scripts_version() -> str | None:
    """This machine's ``~/.remo-version`` (``remo local setup`` writes it)."""
    try:
        text = (Path.home() / ".remo-version").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return text or None


def note_local_host(host: KnownHost) -> None:
    """:func:`note_scripts_version` for the local host, from its marker file."""
    if _suppressed or host.name in _reported:
        return
    note_scripts_version(host, local_scripts_version())


def mark_reported(host: KnownHost) -> None:
    """Another check already compared *host*'s versions: stay silent about it."""
    _reported.add(host.name)


def suppress() -> None:
    """Stay silent for the rest of this invocation (``remo doctor`` reports it)."""
    global _suppressed
    _suppressed = True


def _reset() -> None:
    """Tests only: forget what this process has said."""
    global _suppressed
    _reported.clear()
    _suppressed = False
