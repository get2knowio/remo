"""Client for the `remo-host` protocol (contracts/remo-host-protocol.md).

Talks to the `remo-host` command installed on every instance over an
already-established SSH transport. This module owns argv construction for
`remo-host` verbs, JSON response parsing/validation (size cap, malformed
JSON, protocol version negotiation), and exit-code classification. It does
*not* build the SSH transport itself — callers (CLI, web `discovery.py`)
hand in an `ssh_argv_prefix` (e.g. ``["ssh", *opts, target]``) so this module
has no dependency on `core/ssh.py`'s `build_ssh_base_cmd` refactor.

`capabilities --json` parses into the canonical `models.capability.RemoteCapability`,
and `ZellijState`/`DevcontainerRunning` are the canonical enums from
`models.session_target` (both re-exported here for convenience) so their
values line up directly with `SessionTarget` fields for the later
`DiscoverySnapshot` assembly (T026). `ProjectEntry` — one raw item from
`sessions list --json`, before it is combined with instance identity into a
`SessionTarget` — has no existing model, so it stays local to this module.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from dataclasses import dataclass
from enum import Enum

from remo_cli.core.errors import PreconditionError
from remo_cli.core.tab_identity import TAB_KEY_RE
from remo_cli.models.capability import RemoteCapability
from remo_cli.models.detached_job import DetachedJob
from remo_cli.models.host_job import JobRef, JobState, JobStatus
from remo_cli.models.host_stats import DiskUsage, HostStats, TempReading
from remo_cli.models.session_target import DevcontainerRunning, ZellijState

__all__ = [
    "DEFAULT_PAYLOAD_CAP",
    "DEFAULT_TIMEOUT",
    "PROJECT_DELETE_TIMEOUT",
    "SSH_TRANSPORT_EXIT_CODE",
    "SUPPORTED_PROTOCOL_RANGE",
    "DevcontainerRunning",
    "DiskUsage",
    "HostStats",
    "IncompatibleProtocolError",
    "JobRef",
    "JobState",
    "JobStatus",
    "MalformedResponseError",
    "PayloadTooLargeError",
    "REMOTE_PATH_PREFIX",
    "ProjectEntry",
    "RemoHostClientError",
    "RemoHostCommandError",
    "RemoHostExitReason",
    "RemoteCapability",
    "SshTransportError",
    "TabLookup",
    "TabLookupUnsupported",
    "TempReading",
    "ZellijState",
    "build_remo_host_argv",
    "build_remo_host_shell_cmd",
    "delete_project",
    "get_capabilities",
    "get_host_stats",
    "get_job_status",
    "list_sessions",
    "lookup_tab",
    "parse_terminal_count",
    "remo_host_command_words",
    "run_remo_host_json",
    "run_remo_host_words",
    "start_project_clone",
    "start_project_rebuild",
]

# ---------------------------------------------------------------------------
# Protocol constants
# ---------------------------------------------------------------------------

#: Client-supported major protocol range, `[min, max]` inclusive (R2).
SUPPORTED_PROTOCOL_RANGE: tuple[int, int] = (1, 1)

#: Default payload size cap in bytes (contract default: 256 KiB).
DEFAULT_PAYLOAD_CAP = 256 * 1024

#: ssh's own exit code for transport-layer failures (auth, DNS, refused, ...).
SSH_TRANSPORT_EXIT_CODE = 255

DEFAULT_TIMEOUT = 10.0

#: `projects delete` is the one synchronous mutating verb (ends its terminals,
#: `docker rm -f`, `rm -rf` the tree), so it gets a longer budget
#: than :data:`DEFAULT_TIMEOUT`. Clone/rebuild detach host-side and return a
#: job ref immediately, so the 10s default holds for them.
PROJECT_DELETE_TIMEOUT = 30.0

#: The `user_setup` Ansible role installs `remo-host` (and `project-launch`) to
#: ``~/.local/bin``, which is NOT on the PATH of a non-interactive
#: ``ssh <host> <command>`` shell (it doesn't source ``.bashrc``/``.profile``).
#: So every remote invocation is prefixed with this assignment, which the
#: remote shell evaluates before running the command — locating ``remo-host``
#: in ``~/.local/bin`` while still honoring any system-wide install on ``$PATH``
#: (this is also why the CLI's `project-launch` path uses an explicit
#: ``~/.local/bin/...`` path — see ``core.ssh.build_project_launch_remote_cmd``).
REMOTE_PATH_PREFIX = 'PATH="$HOME/.local/bin:$PATH"'


# ---------------------------------------------------------------------------
# Enums
#
# ZellijState / DevcontainerRunning are re-exported from
# models.session_target above (not redefined here) so a ProjectEntry's
# enum values are the exact same type SessionTarget expects.
# ---------------------------------------------------------------------------


class RemoHostExitReason(str, Enum):
    """Classification of a non-zero, non-255 `remo-host` exit code."""

    USAGE_ERROR = "usage_error"                  # exit 2
    INVALID_PROJECT = "invalid_project"           # exit 3
    UNSUPPORTED_SUBCOMMAND = "unsupported_subcommand"  # exit 4
    INTERNAL_ERROR = "internal_error"              # exit 5
    UNKNOWN = "unknown"                            # any other non-zero code


_EXIT_CODE_REASONS: dict[int, RemoHostExitReason] = {
    2: RemoHostExitReason.USAGE_ERROR,
    3: RemoHostExitReason.INVALID_PROJECT,
    4: RemoHostExitReason.UNSUPPORTED_SUBCOMMAND,
    5: RemoHostExitReason.INTERNAL_ERROR,
}


# ---------------------------------------------------------------------------
# Typed errors
# ---------------------------------------------------------------------------


class RemoHostClientError(Exception):
    """Base class for all typed `remo-host` client errors."""


class IncompatibleProtocolError(RemoHostClientError):
    """Host's `protocol_version` is outside the client's supported range."""

    def __init__(
        self,
        reported_version: object,
        supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
    ) -> None:
        self.reported_version = reported_version
        self.supported_range = supported_range
        lo, hi = supported_range
        super().__init__(
            f"remo-host reports protocol_version={reported_version!r}, "
            f"which is outside the supported range [{lo}, {hi}]. "
            "Update remo on this instance."
        )


class MalformedResponseError(RemoHostClientError):
    """stdout was not valid JSON, or lacked the required shape."""

    def __init__(self, reason: str, *, raw_excerpt: str = "") -> None:
        self.reason = reason
        self.raw_excerpt = raw_excerpt
        message = f"remo-host returned a malformed response: {reason}"
        if raw_excerpt:
            message += f" (excerpt: {raw_excerpt!r})"
        super().__init__(message)


class PayloadTooLargeError(RemoHostClientError):
    """stdout exceeded the configured payload size cap."""

    def __init__(self, size: int, cap: int) -> None:
        self.size = size
        self.cap = cap
        super().__init__(
            f"remo-host response of {size} bytes exceeds the {cap}-byte payload cap"
        )


class RemoHostCommandError(RemoHostClientError):
    """`remo-host` exited non-zero with a documented (non-SSH) exit code."""

    def __init__(self, returncode: int, stderr: str, *, verb: str) -> None:
        self.returncode = returncode
        self.stderr = stderr
        self.verb = verb
        self.reason = _EXIT_CODE_REASONS.get(returncode, RemoHostExitReason.UNKNOWN)
        detail = stderr.strip() or "<no stderr>"
        super().__init__(
            f"remo-host {verb} exited {returncode} ({self.reason.value}): {detail}"
        )


class SshTransportError(RemoHostClientError):
    """The SSH transport itself failed (exit 255, timeout, or spawn failure)."""

    def __init__(self, message: str, *, returncode: int | None = None) -> None:
        self.returncode = returncode
        super().__init__(message)


class TabLookupUnsupported(RemoHostClientError):
    """The host predates `sessions lookup` — it has not been upgraded (spec 028)."""


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProjectEntry:
    """One project entry from `remo-host sessions list --json`."""

    name: str
    has_devcontainer: bool
    zellij_state: ZellijState
    devcontainer_running: DevcontainerRunning
    # How many terminals the project's session holds (spec 033, additive): a
    # number, or None when the host could not count within its 2 s cap or is an
    # older host that does not report it.
    terminals: int | None = None
    # Read-only git status (protocol >= 1, additive keys). Older hosts omit
    # them; defaults mean "not tracked / clean", so the entry still parses.
    git_tracked: bool = False
    git_dirty: bool = False
    git_ahead: int = 0
    git_behind: int = 0


@dataclass(frozen=True)
class TabLookup:
    """Host's answer to `sessions lookup`; all-None means "no record for this tab"."""

    project: str | None
    recorded_at: int | None
    zellij_state: ZellijState | None


# ---------------------------------------------------------------------------
# argv / shell-string construction
# ---------------------------------------------------------------------------


def _reject_unsupported_flags(verb: str, **flags: object) -> None:
    """Raise ValueError if any flag in *flags* carries a non-default value.

    Per-verb flag validation: a caller passing e.g. ``repo=`` to
    ``"host stats"`` is a programming error surfaced immediately, never a
    silently-dropped flag.
    """
    passed = sorted(k for k, v in flags.items() if v not in (None, False))
    if passed:
        raise ValueError(
            f"flag(s) {', '.join(passed)} are not supported by the {verb!r} verb"
        )


def _validate_tab_key(key: str) -> str:
    # The key becomes a host-side filename; the host validates again (FR-008).
    if not TAB_KEY_RE.match(key):
        raise ValueError("key must be 32 lowercase hex characters")
    return key


def _require_flag(verb: str, flag_name: str, value: str | None) -> str:
    if not value:
        raise ValueError(f"{flag_name} is required for the {verb!r} verb")
    return value


def build_remo_host_argv(
    verb: str,
    *,
    project: str | None = None,
    json: bool = True,
    repo: str | None = None,
    name: str | None = None,
    job: str | None = None,
    no_cache: bool = False,
    key: str | None = None,
    path: str | None = None,
) -> list[str]:
    """Build the `remo-host` argv for *verb* as a clean list (no shell quoting).

    ``"projects add"`` (``path`` + optional ``name``), ``"projects remove"``
    (``project``) and ``"projects list"`` are the project-index verbs
    (spec 029); *path* belongs to ``"projects add"`` only.

    Supported verbs: ``"capabilities"``, ``"sessions list"``,
    ``"sessions attach"``, ``"sessions lookup"`` (takes *key*, spec 028),
    ``"host stats"``, ``"jobs status"``, ``"jobs list"`` (optional
    *project*), ``"jobs cancel"`` (*job*, spec 039),
    ``"projects clone"``, ``"projects delete"``, ``"projects rebuild"``
    (contracts/remo-host-protocol.md). *project* is required for
    ``"sessions attach"``/``"projects delete"``/``"projects rebuild"`` and
    ignored by the pre-existing read-only verbs (unchanged legacy
    behavior); *repo* (+ optional *name*) belongs to ``"projects clone"``,
    *job* to ``"jobs status"``, *no_cache* to ``"projects rebuild"``.
    Passing a flag to a verb that does not take it raises ValueError.
    *json* appends ``--json`` after the verb's flags; it has no effect on
    ``"sessions attach"``, which is always interactive and never emits
    ``--json``.

    Returns a plain argv list — safe to pass straight to
    ``subprocess.run([...])`` (no ``shell=True``). Callers that need a
    single shell-quoted string for embedding in an ``ssh ... "remote cmd"``
    invocation should use :func:`build_remo_host_shell_cmd` instead.
    """
    argv = ["remo-host", *verb.split()]

    if verb == "sessions lookup":
        _reject_unsupported_flags(
            verb, project=project, repo=repo, name=name, job=job, no_cache=no_cache
        )
        argv += ["--key", _validate_tab_key(_require_flag(verb, "key", key))]
        if json:
            argv.append("--json")
        return argv

    _reject_unsupported_flags(verb, key=key)
    if verb != "projects add":
        _reject_unsupported_flags(verb, path=path)

    if verb == "projects add":
        _reject_unsupported_flags(verb, project=project, repo=repo, job=job, no_cache=no_cache)
        argv += ["--path", _require_flag(verb, "path", path)]
        if name:
            argv += ["--name", name]
        if json:
            argv.append("--json")
        return argv

    if verb == "projects remove":
        _reject_unsupported_flags(verb, repo=repo, name=name, job=job, no_cache=no_cache)
        argv += ["--project", _require_flag(verb, "project", project)]
        if json:
            argv.append("--json")
        return argv

    if verb == "projects list":
        _reject_unsupported_flags(
            verb, project=project, repo=repo, name=name, job=job, no_cache=no_cache
        )
        if json:
            argv.append("--json")
        return argv

    if verb == "sessions attach":
        _reject_unsupported_flags(verb, repo=repo, name=name, job=job, no_cache=no_cache)
        if not project:
            raise ValueError("project is required for the 'sessions attach' verb")
        argv += ["--project", project]
        return argv

    if verb == "host stats":
        _reject_unsupported_flags(
            verb, project=project, repo=repo, name=name, job=job, no_cache=no_cache
        )
    elif verb in ("jobs status", "jobs cancel"):
        _reject_unsupported_flags(verb, project=project, repo=repo, name=name, no_cache=no_cache)
        argv += ["--job", _require_flag(verb, "job", job)]
    elif verb == "jobs list":
        # Spec 039: *project* optionally narrows the list.
        _reject_unsupported_flags(verb, repo=repo, name=name, job=job, no_cache=no_cache)
        if project:
            argv += ["--project", project]
    elif verb == "projects clone":
        _reject_unsupported_flags(verb, project=project, job=job, no_cache=no_cache)
        argv += ["--repo", _require_flag(verb, "repo", repo)]
        if name:
            argv += ["--name", name]
    elif verb == "projects delete":
        _reject_unsupported_flags(verb, repo=repo, name=name, job=job, no_cache=no_cache)
        argv += ["--project", _require_flag(verb, "project", project)]
    elif verb == "projects rebuild":
        _reject_unsupported_flags(verb, repo=repo, name=name, job=job)
        argv += ["--project", _require_flag(verb, "project", project)]
        if no_cache:
            argv.append("--no-cache")
    else:
        # Pre-existing verbs (capabilities, sessions list) and forward-compat
        # unknown verbs: byte-identical legacy behavior — *project* stays
        # ignored, but the new flags are still rejected.
        _reject_unsupported_flags(verb, repo=repo, name=name, job=job, no_cache=no_cache)

    if json:
        argv.append("--json")
    return argv


def build_remo_host_shell_cmd(
    verb: str,
    *,
    project: str | None = None,
    json: bool = True,
) -> str:
    """Like :func:`build_remo_host_argv` but returns one shell-quoted string.

    For embedding as the remote command in ``ssh <opts> <target> "<cmd>"``
    (e.g. ``ssh -tt ... "remo-host sessions attach --project <quoted>"``).
    Prefixed with :data:`REMOTE_PATH_PREFIX` so the remote shell can locate
    ``remo-host`` in ``~/.local/bin`` (not on a non-interactive shell's PATH).
    """
    return f"{REMOTE_PATH_PREFIX} {shlex.join(build_remo_host_argv(verb, project=project, json=json))}"


# ---------------------------------------------------------------------------
# Low-level subprocess runner
# ---------------------------------------------------------------------------


def _invoke(argv: list[str], *, timeout: float | None) -> subprocess.CompletedProcess[bytes]:
    """Run *argv* via `subprocess.run`, mapping spawn failures to typed errors.

    Captures stdout/stderr as raw bytes (not decoded) so payload-size
    enforcement happens before any text decoding/parsing.
    """
    try:
        return subprocess.run(argv, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise SshTransportError(f"remo-host invocation timed out after {timeout}s") from e
    except OSError as e:
        raise SshTransportError(f"failed to invoke ssh: {e}") from e


def _classify_exit(result: subprocess.CompletedProcess[bytes], *, verb: str) -> None:
    """Raise a typed error if *result* did not exit 0."""
    if result.returncode == 0:
        return
    if result.returncode == SSH_TRANSPORT_EXIT_CODE:
        stderr = result.stderr.decode("utf-8", errors="replace").strip()
        raise SshTransportError(
            stderr or "ssh exited 255 (transport failure)",
            returncode=SSH_TRANSPORT_EXIT_CODE,
        )
    stderr = result.stderr.decode("utf-8", errors="replace")
    raise RemoHostCommandError(result.returncode, stderr, verb=verb)


def _decode_json_payload(
    stdout: bytes,
    *,
    payload_cap: int,
) -> dict:
    """Enforce the payload cap, then decode+parse *stdout* as a JSON object."""
    if len(stdout) > payload_cap:
        raise PayloadTooLargeError(len(stdout), payload_cap)

    try:
        text = stdout.decode("utf-8")
    except UnicodeDecodeError as e:
        raise MalformedResponseError(f"stdout is not valid UTF-8: {e}") from e

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as e:
        raise MalformedResponseError(
            f"stdout is not valid JSON: {e}",
            raw_excerpt=text[:200],
        ) from e

    if not isinstance(payload, dict):
        raise MalformedResponseError(
            f"expected a JSON object, got {type(payload).__name__}",
            raw_excerpt=text[:200],
        )

    return payload


def _check_protocol_version(
    payload: dict,
    *,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> int:
    """Validate `payload["protocol_version"]` against *supported_range*."""
    version = payload.get("protocol_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise MalformedResponseError(
            f"missing or non-integer protocol_version: {version!r}"
        )

    lo, hi = supported_range
    if not (lo <= version <= hi):
        raise IncompatibleProtocolError(version, supported_range)

    return version


def run_remo_host_json(
    ssh_argv_prefix: list[str],
    verb: str,
    *,
    project: str | None = None,
    repo: str | None = None,
    name: str | None = None,
    job: str | None = None,
    no_cache: bool = False,
    key: str | None = None,
    path: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    payload_cap: int = DEFAULT_PAYLOAD_CAP,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> dict:
    """Run a JSON `remo-host` verb over *ssh_argv_prefix* and return the payload dict.

    *ssh_argv_prefix* is the already-built SSH invocation, e.g.
    ``["ssh", *opts, "user@host"]`` — this function appends the
    ``remo-host`` argv itself and never touches SSH option construction.
    The per-verb flags (*project*, *repo*, *name*, *job*, *no_cache*) are
    passed straight through to :func:`build_remo_host_argv`.

    Raises :class:`SshTransportError`, :class:`RemoHostCommandError`,
    :class:`PayloadTooLargeError`, :class:`MalformedResponseError`, or
    :class:`IncompatibleProtocolError` on failure.
    """
    # REMOTE_PATH_PREFIX is a separate command word; ssh joins the post-target
    # words with spaces, so the remote shell evaluates it as a `PATH=... cmd`
    # assignment prefix that locates remo-host in ~/.local/bin.
    #
    # The transport rejoins these words for a shell. Quote all command
    # arguments at this boundary so accepted names and paths stay single words.
    command = build_remo_host_argv(
        verb,
        project=project,
        json=True,
        repo=repo,
        name=name,
        job=job,
        no_cache=no_cache,
        key=key,
        path=path,
    )
    argv = [*ssh_argv_prefix, REMOTE_PATH_PREFIX, *(shlex.quote(word) for word in command)]
    result = _invoke(argv, timeout=timeout)
    _classify_exit(result, verb=verb)
    payload = _decode_json_payload(result.stdout, payload_cap=payload_cap)
    _check_protocol_version(payload, supported_range=supported_range)
    return payload


def remo_host_command_words(words: list[str]) -> list[str]:
    """The words that follow a transport prefix to run ``remo-host WORDS``.

    For verbs whose flags :func:`build_remo_host_argv` does not model (the
    project-move verbs, spec 041). Every word is shell-quoted at this
    boundary, exactly as :func:`run_remo_host_json` does, because both
    transports rejoin the words for a shell.
    """
    return [REMOTE_PATH_PREFIX, *(shlex.quote(word) for word in ["remo-host", *words])]


def run_remo_host_words(
    ssh_argv_prefix: list[str],
    words: list[str],
    *,
    timeout: float | None = DEFAULT_TIMEOUT,
    payload_cap: int = DEFAULT_PAYLOAD_CAP,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> dict:
    """Run ``remo-host WORDS`` (a JSON verb) and return the checked payload.

    Same transport, exit-code, size and protocol checks as
    :func:`run_remo_host_json`; *timeout* ``None`` waits as long as the verb
    takes (hashing a large checkout).
    """
    argv = [*ssh_argv_prefix, *remo_host_command_words(words)]
    result = _invoke(argv, timeout=timeout)
    _classify_exit(result, verb=" ".join(words[:2]))
    payload = _decode_json_payload(result.stdout, payload_cap=payload_cap)
    _check_protocol_version(payload, supported_range=supported_range)
    return payload


def get_capabilities(
    ssh_argv_prefix: list[str],
    *,
    timeout: float = DEFAULT_TIMEOUT,
    payload_cap: int = DEFAULT_PAYLOAD_CAP,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> RemoteCapability:
    """Run `remo-host capabilities --json` and return a typed result.

    Unknown extra top-level fields are ignored (additive-compatible, R2).
    """
    payload = run_remo_host_json(
        ssh_argv_prefix,
        "capabilities",
        timeout=timeout,
        payload_cap=payload_cap,
        supported_range=supported_range,
    )
    try:
        return RemoteCapability.from_dict(payload)
    except ValueError as e:
        raise MalformedResponseError(f"capabilities response invalid: {e}") from e


def parse_terminal_count(value: object) -> int | None:
    """A terminal count from the host: a non-negative int, else None (unknown)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _coerce_count(value: object) -> int:
    """Coerce a git ahead/behind count to a non-negative int, defaulting to 0.

    Tolerant of the host emitting the count as a string or omitting it; a
    negative or unparseable value clamps to 0 rather than failing the entry.
    """
    if isinstance(value, bool):  # bool is an int subclass — reject it explicitly
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, str):
        try:
            return max(0, int(value.strip()))
        except ValueError:
            return 0
    return 0


def list_sessions(
    ssh_argv_prefix: list[str],
    *,
    timeout: float = DEFAULT_TIMEOUT,
    payload_cap: int = DEFAULT_PAYLOAD_CAP,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> list[ProjectEntry]:
    """Run `remo-host sessions list --json` and return typed project entries.

    Individual project entries with an unrecognized `zellij_state` or
    `devcontainer_running` enum value are skipped (logged by the caller if
    desired) rather than failing the whole response — unknown *extra*
    fields on an entry are simply ignored. A structurally invalid
    `projects` list (missing, or not a list) is still a
    :class:`MalformedResponseError`.
    """
    payload = run_remo_host_json(
        ssh_argv_prefix,
        "sessions list",
        timeout=timeout,
        payload_cap=payload_cap,
        supported_range=supported_range,
    )

    raw_projects = payload.get("projects")
    if not isinstance(raw_projects, list):
        raise MalformedResponseError(
            f"expected 'projects' to be a list, got {type(raw_projects).__name__}"
        )

    entries: list[ProjectEntry] = []
    for raw in raw_projects:
        if not isinstance(raw, dict):
            continue
        try:
            entries.append(
                ProjectEntry(
                    name=str(raw["name"]),
                    has_devcontainer=bool(raw.get("has_devcontainer", False)),
                    zellij_state=ZellijState(raw["zellij_state"]),
                    devcontainer_running=DevcontainerRunning(raw["devcontainer_running"]),
                    terminals=parse_terminal_count(raw.get("terminals")),
                    git_tracked=bool(raw.get("git_tracked", False)),
                    git_dirty=bool(raw.get("git_dirty", False)),
                    git_ahead=_coerce_count(raw.get("git_ahead")),
                    git_behind=_coerce_count(raw.get("git_behind")),
                )
            )
        except (KeyError, ValueError):
            # Unknown/invalid enum value or missing required field on this
            # entry only — skip it, the rest of the response is still usable.
            continue

    return entries


#: usage error / unsupported subcommand (old remo-host) / command not found (no remo-host).
_NOT_UPGRADED_EXIT_CODES = frozenset({2, 4, 127})


def lookup_tab(
    ssh_argv_prefix: list[str],
    key: str,
    *,
    timeout: float = 5.0,
    payload_cap: int = DEFAULT_PAYLOAD_CAP,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> TabLookup:
    """Run `remo-host sessions lookup --key K --json` (spec 028).

    Called directly with no capabilities round-trip: an old host answers an
    unknown `sessions` subcommand with exit 4 (or a usage exit 2), and a host
    that has no `remo-host` at all (configured before it existed, or an added
    host never `remo configure`d) makes the remote shell exit 127. All three
    are the "host not upgraded" signal and raise :class:`TabLookupUnsupported`.
    """
    try:
        payload = run_remo_host_json(
            ssh_argv_prefix,
            "sessions lookup",
            key=key,
            timeout=timeout,
            payload_cap=payload_cap,
            supported_range=supported_range,
        )
    except RemoHostCommandError as e:
        if e.returncode in _NOT_UPGRADED_EXIT_CODES:
            raise TabLookupUnsupported(str(e)) from e
        raise

    # The host must answer for the key it was asked about; an answer for any
    # other key could name another tab's project (SC-003).
    if payload.get("key") != key:
        raise MalformedResponseError("sessions lookup answered for a different key")
    project = payload.get("project")
    if project is None:
        return TabLookup(None, None, None)
    recorded_at = payload.get("recorded_at")
    raw_state = payload.get("zellij_state")
    if (
        not isinstance(project, str)
        or isinstance(recorded_at, bool)
        or not isinstance(recorded_at, int)
        or not isinstance(raw_state, str)
    ):
        raise MalformedResponseError("sessions lookup response has the wrong field types")
    try:
        state = ZellijState(raw_state)
    except ValueError as e:
        raise MalformedResponseError(f"unknown zellij_state {raw_state!r}") from e
    return TabLookup(project, recorded_at, state)


# ---------------------------------------------------------------------------
# Client-side input pre-validation (defense in depth, FR-014)
#
# The remo-host template validates these again host-side; this layer exists
# so an unvalidated string never even reaches the remote argv. Invalid input
# is a caller/user mistake, so it raises the core taxonomy's
# PreconditionError (not a client transport/protocol error).
# ---------------------------------------------------------------------------

#: ``owner/repo`` shorthand (mirrors the host-side clone validation).
_REPO_SHORT_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

#: ``https://github.com/owner/repo`` URL form (optionally ``.git`` / trailing slash).
_REPO_URL_RE = re.compile(
    r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?/?$"
)

#: Safe charset for project names and job ids (single path component,
#: no separators, no shell metacharacters).
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _validate_repo(repo: str) -> str:
    invalid = (
        not repo
        or repo.startswith("-")
        or not (_REPO_SHORT_RE.match(repo) or _REPO_URL_RE.match(repo))
        # The charset admits "." and ".." as whole segments ("../.." would
        # otherwise pass as owner/repo and read as a local path traversal).
        or any(seg in {".", ".."} for seg in repo.split("/"))
    )
    if invalid:
        raise PreconditionError(
            f"Invalid repository {repo!r}: expected 'owner/repo' or an "
            "https://github.com/owner/repo URL."
        )
    return repo


def _validate_safe_name(value: str, *, what: str) -> str:
    if (
        not value
        or value.startswith("-")
        or value in {".", ".."}
        or not _SAFE_NAME_RE.match(value)
    ):
        raise PreconditionError(
            f"Invalid {what} {value!r}: only letters, digits, '.', '_' and '-' "
            "are allowed, and it must not start with '-'."
        )
    return value


def _validate_existing_project(project: str) -> str:
    """Validate the name of an EXISTING project (delete/rebuild targets).

    Uses the shared :func:`~remo_cli.core.validation.validate_project_name`
    contract — the same checks discovery/attach and the host-side bash
    validator apply — so any project the console can list and attach to can
    also be deleted and rebuilt (spaces and Unicode are legal there; the
    stricter :data:`_SAFE_NAME_RE` charset stays for NEW names minted by
    clone and for job ids). The argv is shlex-joined, so the wider charset
    costs no shell safety. Two argv-level hazards stay rejected on top of
    the shared checks: a leading ``-`` (reads as another remo-host option)
    and ``.`` (aliases the projects root itself on a destructive verb).
    """
    from remo_cli.core.validation import validate_project_name

    try:
        validate_project_name(project)
    except ValueError as e:
        raise PreconditionError(f"Invalid project name: {e}") from e
    if project.startswith("-") or project == ".":
        raise PreconditionError(
            f"Invalid project name {project!r}: it must not start with '-' "
            "and must not be '.'."
        )
    return project


# ---------------------------------------------------------------------------
# Typed wrappers: host stats, project maintenance, job polling
# ---------------------------------------------------------------------------


def get_host_stats(
    ssh_argv_prefix: list[str],
    *,
    timeout: float = DEFAULT_TIMEOUT,
    payload_cap: int = DEFAULT_PAYLOAD_CAP,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> HostStats:
    """Run `remo-host host stats --json` and return a typed snapshot.

    Missing/garbage stats fields degrade to safe defaults (see
    :class:`~remo_cli.models.host_stats.HostStats`) — a partially-broken
    host still reports what it can.
    """
    payload = run_remo_host_json(
        ssh_argv_prefix,
        "host stats",
        timeout=timeout,
        payload_cap=payload_cap,
        supported_range=supported_range,
    )
    return HostStats.from_dict(payload)


def get_job_status(
    ssh_argv_prefix: list[str],
    job_id: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    payload_cap: int = DEFAULT_PAYLOAD_CAP,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> JobStatus:
    """Run `remo-host jobs status --job ID --json` and return a typed status."""
    _validate_safe_name(job_id, what="job id")
    payload = run_remo_host_json(
        ssh_argv_prefix,
        "jobs status",
        job=job_id,
        timeout=timeout,
        payload_cap=payload_cap,
        supported_range=supported_range,
    )
    try:
        return JobStatus.from_dict(payload)
    except ValueError as e:
        raise MalformedResponseError(f"job status response invalid: {e}") from e


def list_jobs(
    ssh_argv_prefix: list[str],
    *,
    project: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    payload_cap: int = DEFAULT_PAYLOAD_CAP,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> list[DetachedJob]:
    """Run `remo-host jobs list --json [--project P]` (spec 039), newest first.

    Entries that cannot be parsed are skipped rather than failing the list.
    """
    if project is not None:
        # An existing project's name: spaces and Unicode are legal (the argv
        # is shell-quoted), as for delete/rebuild.
        _validate_existing_project(project)
    payload = run_remo_host_json(
        ssh_argv_prefix,
        "jobs list",
        project=project,
        timeout=timeout,
        payload_cap=payload_cap,
        supported_range=supported_range,
    )
    entries = payload.get("jobs")
    if not isinstance(entries, list):
        raise MalformedResponseError("jobs list response has no 'jobs' array")
    jobs: list[DetachedJob] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            jobs.append(DetachedJob.from_dict(entry))
        except ValueError:
            continue
    return jobs


def get_job(
    ssh_argv_prefix: list[str],
    job_id: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    payload_cap: int = DEFAULT_PAYLOAD_CAP,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> DetachedJob:
    """`jobs status` parsed as a :class:`DetachedJob` (kind, command, cancel
    state and the log tail; spec 039)."""
    _validate_safe_name(job_id, what="job id")
    payload = run_remo_host_json(
        ssh_argv_prefix,
        "jobs status",
        job=job_id,
        timeout=timeout,
        payload_cap=payload_cap,
        supported_range=supported_range,
    )
    try:
        return DetachedJob.from_dict(payload)
    except ValueError as e:
        raise MalformedResponseError(f"job status response invalid: {e}") from e


def cancel_job(
    ssh_argv_prefix: list[str],
    job_id: str,
    *,
    timeout: float = 60,
    payload_cap: int = DEFAULT_PAYLOAD_CAP,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> bool:
    """Run `remo-host jobs cancel --job ID --json` (spec 039).

    Returns whether the job was still running (and so was cancelled). The
    timeout covers the host's grace period before it escalates to KILL.
    """
    _validate_safe_name(job_id, what="job id")
    payload = run_remo_host_json(
        ssh_argv_prefix,
        "jobs cancel",
        job=job_id,
        timeout=timeout,
        payload_cap=payload_cap,
        supported_range=supported_range,
    )
    return payload.get("was_running") is True


def start_project_clone(
    ssh_argv_prefix: list[str],
    repo: str,
    *,
    name: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    payload_cap: int = DEFAULT_PAYLOAD_CAP,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> JobRef:
    """Run `remo-host projects clone --repo V [--name N] --json`.

    The clone detaches host-side and returns a job ref immediately
    (202-style), so the default :data:`DEFAULT_TIMEOUT` holds; poll with
    :func:`get_job_status`.
    """
    _validate_repo(repo)
    if name is not None:
        _validate_safe_name(name, what="project name")
    payload = run_remo_host_json(
        ssh_argv_prefix,
        "projects clone",
        repo=repo,
        name=name,
        timeout=timeout,
        payload_cap=payload_cap,
        supported_range=supported_range,
    )
    try:
        return JobRef.from_dict(payload)
    except ValueError as e:
        raise MalformedResponseError(f"clone job ref response invalid: {e}") from e


def delete_project(
    ssh_argv_prefix: list[str],
    project: str,
    *,
    timeout: float = PROJECT_DELETE_TIMEOUT,
    payload_cap: int = DEFAULT_PAYLOAD_CAP,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> None:
    """Run `remo-host projects delete --project N --json` (synchronous).

    Success returns None; failures raise the usual typed client errors
    (an unknown project surfaces as :class:`RemoHostCommandError` with
    reason ``invalid_project``, exit 3).
    """
    _validate_existing_project(project)
    run_remo_host_json(
        ssh_argv_prefix,
        "projects delete",
        project=project,
        timeout=timeout,
        payload_cap=payload_cap,
        supported_range=supported_range,
    )


def start_project_rebuild(
    ssh_argv_prefix: list[str],
    project: str,
    *,
    no_cache: bool = False,
    timeout: float = DEFAULT_TIMEOUT,
    payload_cap: int = DEFAULT_PAYLOAD_CAP,
    supported_range: tuple[int, int] = SUPPORTED_PROTOCOL_RANGE,
) -> JobRef:
    """Run `remo-host projects rebuild --project N [--no-cache] --json`.

    The rebuild detaches host-side and returns a job ref immediately
    (202-style), so the default :data:`DEFAULT_TIMEOUT` holds; poll with
    :func:`get_job_status`.
    """
    _validate_existing_project(project)
    payload = run_remo_host_json(
        ssh_argv_prefix,
        "projects rebuild",
        project=project,
        no_cache=no_cache,
        timeout=timeout,
        payload_cap=payload_cap,
        supported_range=supported_range,
    )
    try:
        return JobRef.from_dict(payload)
    except ValueError as e:
        raise MalformedResponseError(f"rebuild job ref response invalid: {e}") from e
