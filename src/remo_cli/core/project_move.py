"""Provider-neutral pieces of a project move (spec 041).

Pure: the move id, the parsed answers of the host verbs (``remo-host move
state`` and ``move manifest``), how two manifests compare, and which stage a
move is in given what both hosts report. No I/O, no Click, no provider
names. The step runner is ``providers/project_move.py``; the host verbs are
specs/041-project-move/contracts/remo-host-move.md.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any

MOVE_ID_RE = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$")

#: Every host verb a move uses. A host that does not advertise all of them in
#: ``capabilities`` has tools too old to take part in a move.
MOVE_OPERATIONS: tuple[str, ...] = (
    "move.state",
    "move.stop",
    "move.pack",
    "move.manifest",
    "move.receive",
    "move.discard",
    "move.install",
    "move.retire",
)
BACKUP_OPERATIONS: tuple[str, ...] = ("backups.list", "backups.delete")

#: Free space the destination must have beyond the estimated copy (FR-004).
SPACE_MARGIN = 1.10


class Stage(str, Enum):
    """How far a move got; reported when it stops part-way."""

    PREFLIGHT = "preflight"
    STOPPED = "stopped"
    COPIED = "copied"
    VERIFIED = "verified"
    INSTALLED = "installed"
    RETIRED = "retired"
    DONE = "done"


class Decision(str, Enum):
    """What a (re)run does, from both hosts' state (data-model.md)."""

    FRESH = "fresh"
    FINISH_RETIRE = "finish-retire"
    ALREADY_MOVED = "already-moved"
    COLLISION = "collision"
    ON_DESTINATION = "on-destination"
    NOT_FOUND = "not-found"


def new_move_id(now: datetime | None = None) -> str:
    when = (now or datetime.now(UTC)).astimezone(UTC)
    return f"{when:%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}"


class MalformedHostAnswer(ValueError):
    """A host verb's JSON did not have the documented shape."""


def _req(payload: dict[str, Any], key: str, kind: type | tuple[type, ...]) -> Any:
    value = payload.get(key)
    if not isinstance(value, kind) or (isinstance(value, bool) and kind is int):
        raise MalformedHostAnswer(f"'{key}' is missing or has the wrong type")
    return value


def _opt_int(payload: dict[str, Any], key: str) -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise MalformedHostAnswer(f"'{key}' is not a number")
    return value


def _opt_bool(payload: dict[str, Any], key: str) -> bool | None:
    value = payload.get(key)
    if value is None or isinstance(value, bool):
        return value
    raise MalformedHostAnswer(f"'{key}' is not true or false")


@dataclass(frozen=True)
class MoveRecord:
    move_id: str
    detail: str  # incoming: the source label; retired: the backup path ("" when deleted)
    include_ignored: bool = False


@dataclass(frozen=True)
class HostMoveState:
    """One host's answer to ``remo-host move state``."""

    name: str
    path: str | None
    status: str | None  # "ok" | "missing" | None when the host has no such project
    source: str | None
    live: bool
    terminals: int | None
    container_running: bool
    running_jobs: tuple[str, ...]
    has_devcontainer: bool
    git: str  # "git" | "linked" | "none"
    estimate_bytes: int | None
    estimate_files: int | None
    dest: str
    dest_exists: bool
    free_bytes: int | None
    docker: bool
    runtime: str
    runtime_present: bool
    incoming: MoveRecord | None
    retired: MoveRecord | None
    staging: tuple[str, ...]
    #: The project uses Git LFS, and this host has git-lfs (#368). None from
    #: host tools that do not say.
    lfs: bool | None = None
    git_lfs: bool | None = None

    @property
    def has_project(self) -> bool:
        return self.status == "ok"

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> HostMoveState:
        project = payload.get("project")
        if project is not None and not isinstance(project, dict):
            raise MalformedHostAnswer("'project' has the wrong type")
        incoming = payload.get("incoming")
        retired = payload.get("retired")
        jobs = _req(payload, "running_jobs", list)
        staging = _req(payload, "staging", list)
        return cls(
            name=_req(payload, "name", str),
            path=project.get("path") if project else None,
            status=project.get("status") if project else None,
            source=project.get("source") if project else None,
            live=bool(_req(payload, "live", bool)),
            terminals=_opt_int(payload, "terminals"),
            container_running=bool(_req(payload, "container_running", bool)),
            running_jobs=tuple(str(j) for j in jobs),
            has_devcontainer=bool(_req(payload, "has_devcontainer", bool)),
            git=_req(payload, "git", str),
            estimate_bytes=_opt_int(payload, "estimate_bytes"),
            estimate_files=_opt_int(payload, "estimate_files"),
            dest=_req(payload, "dest", str),
            dest_exists=bool(_req(payload, "dest_exists", bool)),
            free_bytes=_opt_int(payload, "free_bytes"),
            docker=bool(_req(payload, "docker", bool)),
            runtime=_req(payload, "runtime", str),
            runtime_present=bool(_req(payload, "runtime_present", bool)),
            incoming=_record(incoming, "from"),
            retired=_record(retired, "backup"),
            staging=tuple(str(s) for s in staging),
            lfs=_opt_bool(payload, "lfs"),
            git_lfs=_opt_bool(payload, "git_lfs"),
        )


def _record(raw: object, detail_key: str) -> MoveRecord | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("move_id"), str):
        raise MalformedHostAnswer("a move record has the wrong shape")
    return MoveRecord(
        move_id=raw["move_id"],
        detail=str(raw.get(detail_key) or ""),
        include_ignored=bool(raw.get("include_ignored", False)),
    )


#: How a current host compares file names in a manifest: in Unicode NFC
#: (#369). A host whose answer has no ``names`` compares them byte for byte;
#: the two agree on every tree whose names are all in NFC (ASCII included).
NAME_FORM = "nfc"


@dataclass(frozen=True)
class Manifest:
    """``remo-host move manifest``: what one copy of a project holds."""

    files: int
    bytes: int
    digest: str
    git: dict[str, str] | None
    names: str | None = None  # NAME_FORM, or None from older host tools

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> Manifest:
        digest = _req(payload, "digest", str)
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise MalformedHostAnswer("'digest' is not a SHA-256")
        git = payload.get("git")
        if git is not None and not (
            isinstance(git, dict)
            and all(isinstance(git.get(k), str) for k in ("head", "refs_digest", "status_digest"))
        ):
            raise MalformedHostAnswer("'git' has the wrong shape")
        names = payload.get("names")
        if names is not None and not isinstance(names, str):
            raise MalformedHostAnswer("'names' has the wrong type")
        return cls(
            files=_req(payload, "files", int),
            bytes=_req(payload, "bytes", int),
            digest=digest,
            git=dict(git) if git is not None else None,
            names=names,
        )


def stale_name_form(source: Manifest, copy: Manifest) -> str | None:
    """``"source"`` or ``"copy"`` when that side's host tools compare file names
    the old way and the digests differ, so the difference may be only how a
    name is spelled (NFC on one host, NFD on the other) rather than the copy.
    None otherwise."""
    if source.digest == copy.digest or source.names == copy.names:
        return None
    return "source" if source.names != NAME_FORM else "copy"


def describe_difference(source: Manifest, copy: Manifest) -> str | None:
    """None when the two copies match; else what differs, for the user."""
    if source.files != copy.files:
        return f"the copy has {copy.files} files, the source {source.files}"
    if source.digest != copy.digest:
        if stale_name_form(source, copy) is not None:
            return (
                "file contents, executable bits, symlink targets or the Unicode spelling of a "
                "file name differ (one host's tools compare names the old way)"
            )
        return "file contents, executable bits or symlink targets differ"
    if (source.git is None) != (copy.git is None):
        return "one copy is a Git checkout and the other is not"
    if source.git is not None and copy.git is not None:
        if source.git["head"] != copy.git["head"]:
            return "the checked-out branch or commit differs"
        if source.git["refs_digest"] != copy.git["refs_digest"]:
            return "branches, tags or the stash differ"
        if source.git["status_digest"] != copy.git["status_digest"]:
            return "the working-tree status differs"
    return None


def decide_stage(source: HostMoveState, dest: HostMoveState) -> Decision:
    """Which way a (re)run goes, from both hosts' state (data-model.md table)."""
    on_source = source.has_project
    on_dest = dest.status is not None
    if on_source and not on_dest:
        return Decision.FRESH
    if on_source and on_dest:
        if dest.incoming is None:
            return Decision.COLLISION
        # The source already retired its copy for that very move: what it holds
        # now was put back afterwards (a restored backup, a new checkout), not
        # the half of an interrupted move. Two different projects, one name.
        if source.retired is not None and source.retired.move_id == dest.incoming.move_id:
            return Decision.COLLISION
        return Decision.FINISH_RETIRE
    if on_dest:
        return Decision.ALREADY_MOVED if dest.incoming is not None else Decision.ON_DESTINATION
    return Decision.NOT_FOUND


def space_needed(estimate_bytes: int | None) -> int | None:
    if estimate_bytes is None:
        return None
    return int(estimate_bytes * SPACE_MARGIN)


def human_bytes(n: int | None) -> str:
    if n is None:
        return "unknown"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"  # pragma: no cover - loop always returns
