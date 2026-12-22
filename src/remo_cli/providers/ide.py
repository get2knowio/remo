"""Business logic for ``remo ide`` — the browser editor (spec 032).

The host side is ``remo-host ide ...`` (``remo-ide.sh.j2``); this module reaches
it through the host's transport (SSH, or this machine for the ``local`` host)
and turns its exit statuses into the ``core/errors.py`` taxonomy.

No Click, no ``sys.exit``. Questions that need a person (enable a project,
recreate a container) are the CLI's: this module reports what it found and
refuses; it never asks.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from remo_cli.core.errors import OperationFailedError, PreconditionError
from remo_cli.core.host_access import get_host_access
from remo_cli.core import ide as workstation
from remo_cli.core.ide import validate_door_port, validate_host_id, validate_label, validate_secret
from remo_cli.core.known_hosts import upgrade_command_for
from remo_cli.core.remo_host_client import (
    RemoHostClientError,
    RemoHostCommandError,
    get_capabilities,
    run_remo_host_words,
)
from remo_cli.core.stale_scripts import note_scripts_version
from remo_cli.models.host import KnownHost
from remo_cli.providers.projects import _host_tools_too_old, resolve_host

__all__ = [
    "IdeStatus",
    "OpenBlocker",
    "NeedsRecreate",
    "OpenResult",
    "ProjectNotFound",
    "enable",
    "ide_unavailable_reason",
    "list_enabled",
    "local_door_port",
    "logout",
    "open_blocker",
    "open_editor",
    "resolve_host",
    "status",
    "stop",
    "supports_workspace_choice",
]

#: The editor's longest wait: a container build and a first start.
OPEN_TIMEOUT_S = 1800.0
#: ``stop`` waits up to 150 seconds for the editors' supervisors (all at once),
#: then ends the door and its helper (remo-ide.sh.j2 ``cmd_stop``).
STOP_TIMEOUT_S = 240.0
QUICK_TIMEOUT_S = 30.0

#: ``remo-ide open`` exit statuses (remo-ide.sh.j2 header), with the message
#: stem the CLI shows; the host's own stderr line follows it.
_OPEN_REFUSALS: dict[int, str] = {
    10: "the project is not enabled for the browser editor",
    11: "this host's devcontainer runtime cannot mount the editor read-only; "
    "the editor needs deacon (--devcontainer-runtime deacon)",
    12: "this container's image cannot run the editor",
    13: "the container's user is not this host's remo user (matching uid), so the editor cannot be run there",
    14: "the editor is not installed on this host",
    15: "the dev container must be recreated to carry the editor's mounts",
    16: "the host's front door is already running in another mode; stop it first",
    17: "no container engine is available on this host",
    18: "the workspace file was not found in the project",
}

#: The ``remo-host`` operation that says ``ide open`` takes ``--workspace`` and
#: ``--folder`` (2026-12-22). Without it the host still opens, as before.
WORKSPACE_OPERATION = "ide.workspace"


@dataclass(frozen=True)
class IdeStatus:
    project: str
    enabled: bool
    devcontainer: bool
    runtime: str
    runtime_supported: bool
    container: str
    mounted: bool | None
    terminals: int | None
    editor: bool
    editors: int
    #: The port of a loopback door (local host) that already runs, if any.
    door_port: int | None = None


@dataclass(frozen=True)
class OpenResult:
    host_id: str
    label: str
    door_socket: str | None
    door_port: int | None
    editors: int
    secret: str | None
    #: The editor's path of the workspace file the login link opens, if any.
    workspace: str | None = None
    #: The editor's path of the project folder, when ``--folder`` forced it.
    folder: str | None = None
    #: The ``*.code-workspace`` file names at the project folder's root.
    workspaces: tuple[str, ...] = ()


@dataclass(frozen=True)
class OpenBlocker:
    """Why a project cannot be opened right now, and the CLI step that fixes it.

    ``kind`` is one of ``no-devcontainer``, ``not-enabled``,
    ``runtime-unsupported`` or ``needs-recreate``. Decided without prompting:
    ``remo ide`` asks about the ones a person can answer, ``remo home`` shows
    the step (spec 042 FR-025).
    """

    kind: str
    message: str
    next_step: str


def open_blocker(
    host: KnownHost, st: IdeStatus, *, require_devcontainer: bool = True
) -> OpenBlocker | None:
    """The first thing that stops *st*'s project from opening, or ``None``.

    Order: no dev container, editor not enabled, runtime cannot mount the
    editor, dev container made before the editor existed. Never changes
    anything. ``remo ide`` passes ``require_devcontainer=False`` (the host
    opens a plain project itself where it can); Home requires one (FR-014).
    """
    enable_step = f"remo ide {host.name} -p {st.project}"
    if require_devcontainer and not st.devcontainer:
        return OpenBlocker(
            "no-devcontainer",
            f"'{st.project}' has no dev container, and the browser editor opens projects through one.",
            f"add a .devcontainer/ to '{st.project}' on '{host.name}', then run: {enable_step}",
        )
    if not st.enabled:
        return OpenBlocker(
            "not-enabled",
            f"The browser editor is not enabled for '{st.project}'.",
            enable_step,
        )
    if st.devcontainer and not st.runtime_supported:
        return OpenBlocker(
            "runtime-unsupported",
            f"'{host.name}' runs the reference devcontainer CLI, which cannot mount the editor "
            "read-only. The editor needs deacon: rebuild the host with --devcontainer-runtime deacon.",
            "rebuild the host with --devcontainer-runtime deacon",
        )
    if st.devcontainer and st.mounted is False and st.container in ("running", "stopped"):
        return OpenBlocker(
            "needs-recreate",
            f"'{st.project}' has a dev container made before the browser editor existed; "
            "the editor needs it recreated.",
            enable_step,
        )
    return None


def local_door_port(host: KnownHost, requested: int | None, running: int | None) -> int:
    """The local host's door port: the one its running door has, else --port or a free one.

    The host runs one door; a request for another port while it runs would be
    refused (exit 16), and --port on the running port would fail the bind check."""
    if running is None:
        return workstation.choose_port(requested)
    if requested is not None and requested != running:
        raise PreconditionError(
            f"The editor's door on this machine already listens on port {running}. "
            f"Use --port {running}, or stop it first: remo ide {host.name} --stop"
        )
    return running


class ProjectNotFound(PreconditionError):
    """Exit 3: the host has no such project (spec 042 treats it as a changed target)."""


class NeedsRecreate(PreconditionError):
    """Exit 15: the container exists without the editor's mounts."""


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _prefix(host: KnownHost) -> list[str]:
    return get_host_access(host).command_prefix(host, batch=True)


def _run(host: KnownHost, words: list[str], *, timeout: float = QUICK_TIMEOUT_S) -> dict[str, Any]:
    try:
        return run_remo_host_words(_prefix(host), ["ide", *words], timeout=timeout)
    except RemoHostCommandError as e:
        text = e.stderr.strip()
        if e.returncode == 3:
            raise ProjectNotFound(text or str(e)) from e
        if e.returncode in _OPEN_REFUSALS and words[0] == "open":
            stem = _OPEN_REFUSALS[e.returncode]
            if e.returncode == 15:
                raise NeedsRecreate(f"{stem}. {text}".strip()) from e
            raise PreconditionError(f"{stem}. {text}".strip()) from e
        if _host_tools_too_old(e):
            raise PreconditionError(
                f"{host.name}'s host tools are too old for the browser editor — "
                f"run: {upgrade_command_for(host)}"
            ) from e
        raise OperationFailedError(text or str(e)) from e
    except RemoHostClientError as e:
        raise OperationFailedError(str(e)) from e


def ide_unavailable_reason(host: KnownHost) -> str | None:
    """Why *host* cannot run the editor, or ``None`` when it can (FR-002).

    A host that does not advertise the editor in ``remo-host capabilities``, or
    has not switched to tmux (spec 033), needs an upgrade."""
    try:
        caps = get_capabilities(_prefix(host))
    except RemoHostCommandError as e:
        if _host_tools_too_old(e):
            return "its host tools are too old"
        raise OperationFailedError(str(e)) from e
    except RemoHostClientError as e:
        raise OperationFailedError(str(e)) from e
    note_scripts_version(host, caps.host_tools_version, host_kind=caps.host_kind)
    if not caps.tmux:
        return "it has not switched to tmux terminals yet"
    if not caps.ide or "ide.open" not in caps.operations:
        return "the browser editor is not installed on it"
    return None


def supports_workspace_choice(host: KnownHost) -> bool:
    """Whether *host*'s ``ide open`` takes ``--workspace`` / ``--folder``."""
    try:
        caps = get_capabilities(_prefix(host))
    except (RemoHostCommandError, RemoHostClientError) as e:
        raise OperationFailedError(str(e)) from e
    return WORKSPACE_OPERATION in caps.operations


def list_enabled(host: KnownHost) -> list[str]:
    """Names of *host*'s projects that carry the editor marker."""
    payload = _run(host, ["list", "--json"])
    entries = payload.get("projects")
    if not isinstance(entries, list):
        raise OperationFailedError("the host's editor listing has no 'projects' array")
    names: list[str] = []
    for entry in entries:
        name = entry.get("name") if isinstance(entry, dict) else None
        if isinstance(name, str) and name:
            names.append(name)
    return names


def status(host: KnownHost, project: str) -> IdeStatus:
    """What the CLI must know before it changes anything for *project*."""
    p = _run(host, ["status", "--project", project, "--json"])
    terminals = p.get("terminals")
    mounted = p.get("mounted")
    door_port = p.get("door_port")
    return IdeStatus(
        project=project,
        enabled=p.get("enabled") is True,
        devcontainer=p.get("devcontainer") is True,
        runtime=str(p.get("runtime", "")),
        runtime_supported=p.get("runtime_supported") is not False,
        container=str(p.get("container", "unknown")),
        mounted=mounted if isinstance(mounted, bool) else None,
        terminals=terminals
        if isinstance(terminals, int) and not isinstance(terminals, bool)
        else None,
        editor=p.get("editor") is True,
        editors=_count(p.get("editors")),
        door_port=door_port
        if isinstance(door_port, int)
        and not isinstance(door_port, bool)
        and 1024 <= door_port <= 65535
        else None,
    )


def enable(host: KnownHost, project: str) -> bool:
    """Create the project's marker; returns whether it is now excluded from git."""
    p = _run(host, ["enable", "--project", project, "--json"])
    return p.get("excluded") is True


def open_editor(
    host: KnownHost,
    project: str,
    *,
    door: str,
    mint: bool,
    recreate: bool,
    workspace: str | None = None,
    folder: bool = False,
) -> OpenResult:
    """Make the container, the editor and the door ready (FR-003).

    *door* is ``unix`` (remote hosts) or ``tcp:PORT`` (the local host).
    Starts only what is not running; a second call starts nothing.

    The host opens the project's only ``*.code-workspace`` file by default;
    *workspace* (relative to the project root) chooses one, *folder* forces
    the folder. Either needs a host that advertises ``ide.workspace``."""
    if workspace is not None and folder:
        raise ValueError("give at most one of workspace and folder")
    words = ["open", "--project", project, "--door", door, "--json"]
    if not mint:
        words.append("--no-mint")
    if recreate:
        words.append("--recreate")
    if workspace is not None or folder:
        option = "--workspace" if workspace is not None else "--folder"
        if not supports_workspace_choice(host):
            raise PreconditionError(
                f"{host.name}'s host tools are too old for {option} — "
                f"run: {upgrade_command_for(host)}"
            )
        words += ["--workspace", workspace] if workspace is not None else ["--folder"]
    p = _run(host, words, timeout=OPEN_TIMEOUT_S)
    socket_path = p.get("door_socket")
    port = p.get("door_port")
    if (socket_path is None) == (port is None):
        raise OperationFailedError("the host named neither one door socket nor one door port")
    if socket_path is not None and not isinstance(socket_path, str):
        raise OperationFailedError("the host returned an invalid door socket path")
    secret = p.get("secret")
    editors = p.get("editors")
    names = p.get("workspaces")
    return OpenResult(
        host_id=validate_host_id(p.get("host_id")),
        label=validate_label(p.get("label")),
        door_socket=socket_path,
        door_port=None if port is None else validate_door_port(port),
        editors=editors if isinstance(editors, int) and not isinstance(editors, bool) else 0,
        secret=None if secret is None else validate_secret(secret),
        workspace=_editor_path(p.get("workspace"), "workspace"),
        folder=_editor_path(p.get("folder"), "folder"),
        workspaces=tuple(
            n for n in (names if isinstance(names, list) else []) if isinstance(n, str) and n
        ),
    )


def _editor_path(value: object, what: str) -> str | None:
    """An absolute editor path from the host's reply, or ``None``; raise on junk."""
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or not value.startswith("/")
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
    ):
        raise OperationFailedError(f"the host returned an invalid {what} path")
    return value


def stop(host: KnownHost) -> tuple[int, bool]:
    """Stop every editor and the door on *host*: ``(editors stopped, door stopped)``."""
    p = _run(host, ["stop", "--json"], timeout=STOP_TIMEOUT_S)
    n = p.get("editors_stopped")
    return (n if isinstance(n, int) and not isinstance(n, bool) else 0), p.get(
        "door_stopped"
    ) is True


def logout(host: KnownHost) -> None:
    """Invalidate every door cookie and pending login link on *host* (FR-006)."""
    _run(host, ["logout", "--json"])
