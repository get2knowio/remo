"""Business logic for ``remo projects move`` and ``remo projects backups`` (spec 041).

The machine running the command orchestrates; each host acts on its own files
through the additive ``remo-host move …`` / ``backups …`` verbs
(specs/041-project-move/contracts/remo-host-move.md), reached through the
host's own transport (:func:`remo_cli.core.host_access.get_host_access`: SSH,
or this machine for the ``local`` host). The copy is ``move pack`` on the
source piped into ``move receive`` on the destination by this process, so a
remote → remote move streams through here and the hosts never need to reach
each other (research R1).

Safety order (FR-010..FR-015): preflight on both hosts before any change →
stop the source → copy into a hidden staging folder → compare manifests →
install → retire the source only after re-checking it still matches the
verified copy. The state a rerun needs lives on the hosts, so a rerun from
any machine finishes an interrupted move or reports that it already happened.

No Click, no ``sys.exit``: failures raise the ``core/errors.py`` taxonomy.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from remo_cli.core.errors import (
    MoveInterruptedError,
    MoveVerificationError,
    OperationFailedError,
    PreconditionError,
    ProviderError,
    UserAbortedError,
)
from remo_cli.core.config import LOCAL_HOST_TYPE
from remo_cli.core.known_hosts import upgrade_command_for
from remo_cli.core.project_move import (
    BACKUP_OPERATIONS,
    MOVE_ID_RE,
    MOVE_OPERATIONS,
    Decision,
    HostMoveState,
    MalformedHostAnswer,
    Manifest,
    Stage,
    decide_stage,
    describe_difference,
    human_bytes,
    new_move_id,
    space_needed,
    stale_name_form,
)
from remo_cli.core.remo_host_client import (
    RemoHostClientError,
    RemoHostCommandError,
    SshTransportError,
    get_capabilities,
    remo_host_command_words,
    run_remo_host_words,
)
from remo_cli.core.stale_scripts import note_scripts_version
from remo_cli.core.validation import validate_project_name
from remo_cli.models.host import KnownHost
from remo_cli.providers.projects import _host_tools_too_old, resolve_host

__all__ = [
    "Backup",
    "MoveOptions",
    "MoveResult",
    "list_backups",
    "move_project",
    "remove_backup",
    "render_backups",
    "render_move_result",
    "resolve_host",
]

PrefixFor = Callable[[KnownHost], list[str]]
Confirm = Callable[[str], bool]
Progress = Callable[[str], None]

#: Bounds for the host verbs. ``None`` = as long as it takes: hashing or
#: re-hashing a large checkout, and the copy itself.
STATE_TIMEOUT = 120.0
STOP_TIMEOUT = 120.0
SHORT_TIMEOUT = 60.0
DETECT_TIMEOUT = 10.0
CAPABILITIES_TIMEOUT = 20.0


def default_prefix(host: KnownHost) -> list[str]:
    from remo_cli.core.host_access import get_host_access

    return get_host_access(host).command_prefix(host, batch=True)


def stderr_progress(message: str) -> None:
    """Progress goes to stderr: stdout carries only the result (spec 039)."""
    sys.stderr.write(message + "\n")
    sys.stderr.flush()


@dataclass(frozen=True)
class MoveOptions:
    name: str
    to: str
    from_: str | None = None
    path: str | None = None
    include_ignored: bool = False
    delete_source: bool = False


@dataclass
class MoveResult:
    project: str
    source: str | None
    target: str
    move_id: str | None
    outcome: str  # "moved" | "already-moved"
    path: str | None
    backup: str | None = None
    source_deleted: bool = False
    verified: Manifest | None = None
    tab_records_repointed: int = 0
    trust_revoked: bool = False
    has_devcontainer: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def next_command(self) -> str:
        return f"remo shell {self.target} -p {self.project}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "project": self.project,
            "from": self.source,
            "to": self.target,
            "move_id": self.move_id,
            "outcome": self.outcome,
            "path": self.path,
            "backup": {"host": self.source, "path": self.backup} if self.backup else None,
            "source_deleted": self.source_deleted,
            "verified": (
                {
                    "files": self.verified.files,
                    "bytes": self.verified.bytes,
                    "digest": self.verified.digest,
                }
                if self.verified is not None
                else None
            ),
            "tab_records_repointed": self.tab_records_repointed,
            "trust_revoked": self.trust_revoked,
            "next": self.next_command,
        }


@dataclass(frozen=True)
class Backup:
    id: str
    project: str
    path: str
    moved_to: str
    created_at: str
    status: str

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "project": self.project,
            "path": self.path,
            "moved_to": self.moved_to,
            "created_at": self.created_at,
            "status": self.status,
        }


# ---------------------------------------------------------------------------
# Talking to one host
# ---------------------------------------------------------------------------


class _Host:
    def __init__(self, host: KnownHost, prefix_for: PrefixFor) -> None:
        self.host = host
        self.name = host.name
        self._prefix_for = prefix_for

    def prefix(self) -> list[str]:
        return self._prefix_for(self.host)

    def too_old(self, what: str = "move projects") -> PreconditionError:
        return PreconditionError(
            f"{self.name}'s host tools are too old to {what} — run: {upgrade_command_for(self.host)}"
        )

    def unreachable(self, e: BaseException) -> PreconditionError:
        return PreconditionError(
            f"Cannot reach {self.name}: {str(e).strip() or type(e).__name__}. "
            f"Check it is running and reachable: remo doctor {self.name}"
        )

    def require(self, operations: tuple[str, ...], what: str) -> None:
        try:
            caps = get_capabilities(self.prefix(), timeout=CAPABILITIES_TIMEOUT)
        except RemoHostCommandError as e:
            if _host_tools_too_old(e):
                raise self.too_old(what) from e
            raise OperationFailedError(f"{self.name}: {e}") from e
        except SshTransportError as e:
            raise self.unreachable(e) from e
        except RemoHostClientError as e:
            raise OperationFailedError(f"{self.name}: {e}") from e
        note_scripts_version(self.host, caps.host_tools_version, host_kind=caps.host_kind)
        if not set(operations) <= set(caps.operations):
            raise self.too_old(what)

    def call(self, words: list[str], *, timeout: float | None) -> dict[str, Any]:
        try:
            return run_remo_host_words(self.prefix(), words, timeout=timeout)
        except RemoHostCommandError as e:
            if e.returncode == 3:
                raise PreconditionError(f"{self.name}: {_bare(e.stderr) or e}") from e
            if _host_tools_too_old(e):
                raise self.too_old() from e
            raise OperationFailedError(f"{self.name}: {_bare(e.stderr) or e}") from e
        except SshTransportError as e:
            raise OperationFailedError(f"lost the connection to {self.name}: {e}") from e
        except RemoHostClientError as e:
            raise OperationFailedError(f"{self.name}: {e}") from e

    def state(
        self, name: str, *, path: str | None, include_ignored: bool, estimate: bool, engine: bool
    ) -> HostMoveState:
        words = ["move", "state", "--name", name]
        if path:
            words += ["--path", path]
        if include_ignored:
            words.append("--include-ignored")
        if estimate:
            words.append("--estimate")
        if engine:
            words.append("--engine")
        try:
            payload = self.call([*words, "--json"], timeout=STATE_TIMEOUT)
        except OperationFailedError as e:
            if isinstance(e.__cause__, SshTransportError):
                raise self.unreachable(e.__cause__) from e
            raise
        try:
            return HostMoveState.from_payload(payload)
        except MalformedHostAnswer as e:
            raise OperationFailedError(
                f"{self.name} answered 'move state' unexpectedly: {e}"
            ) from e

    def manifest(self, words: list[str]) -> Manifest:
        payload = self.call(["move", "manifest", *words, "--json"], timeout=None)
        try:
            return Manifest.from_payload(payload)
        except MalformedHostAnswer as e:
            raise OperationFailedError(
                f"{self.name} answered 'move manifest' unexpectedly: {e}"
            ) from e


def _bare(stderr: str) -> str:
    """remo-host's own message without its ``remo-host: verb:`` prefix."""
    lines = [line for line in (stderr or "").strip().splitlines() if line.strip()]
    if not lines:
        return ""
    text = lines[-1]
    if text.startswith("remo-host: "):
        parts = text.split(": ", 2)
        text = parts[2] if len(parts) == 3 else parts[-1]
    return text


def _same_host(a: KnownHost, b: KnownHost) -> bool:
    return (a.type, a.name) == (b.type, b.name)


# ---------------------------------------------------------------------------
# Finding the source
# ---------------------------------------------------------------------------


def _registered_hosts() -> list[KnownHost]:
    from remo_cli.core.registry import read_registry

    return list(read_registry(readonly=True).hosts)


def _find_holders(
    name: str, candidates: list[KnownHost], prefix_for: PrefixFor
) -> tuple[list[KnownHost], list[str]]:
    """Which candidates list *name* (read-only ``projects list``), and which did not answer."""
    holders: list[KnownHost] = []
    unanswered: list[str] = []
    if not candidates:
        return holders, unanswered

    def ask(host: KnownHost) -> bool:
        payload = run_remo_host_words(
            prefix_for(host), ["projects", "list", "--json"], timeout=DETECT_TIMEOUT
        )
        projects = payload.get("projects", [])
        return isinstance(projects, list) and any(
            isinstance(p, dict) and p.get("name") == name and p.get("status") != "shadowed"
            for p in projects
        )

    pool = ThreadPoolExecutor(max_workers=min(16, len(candidates)))
    try:
        futures = {pool.submit(ask, h): h for h in candidates}
        done, pending = wait(futures, timeout=DETECT_TIMEOUT + 5)
        for future in done:
            host = futures[future]
            try:
                if future.result():
                    holders.append(host)
            except Exception:  # noqa: BLE001 — one host never breaks the search
                unanswered.append(host.name)
        unanswered.extend(futures[f].name for f in pending)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    holders.sort(key=lambda h: h.name)
    unanswered.sort()
    return holders, unanswered


def _resolve_source(
    opts: MoveOptions,
    target: KnownHost,
    prefix_for: PrefixFor,
    registered: Callable[[], list[KnownHost]],
    progress: Progress,
) -> KnownHost | None:
    """The source host, or None when only the destination holds NAME (a rerun)."""
    if opts.from_ is not None:
        source = resolve_host(opts.from_)
        if _same_host(source, target):
            raise PreconditionError(
                f"{opts.name} would move from {target.name} to itself — pick another --to."
            )
        return source
    candidates = [h for h in registered() if not _same_host(h, target)]
    holders, unanswered = _find_holders(opts.name, candidates, prefix_for)
    not_asked = f" ({', '.join(unanswered)} did not answer.)" if unanswered else ""
    if len(holders) > 1:
        names = ", ".join(h.name for h in holders)
        raise PreconditionError(
            f"{opts.name} exists on more than one host ({names}). Choose the source with --from HOST."
        )
    if len(holders) == 1:
        if unanswered:
            progress(
                f"Found {opts.name} on {holders[0].name}; {', '.join(unanswered)} did not answer."
            )
        return holders[0]
    progress(f"No other host lists {opts.name}{not_asked}; checking {target.name}.")
    return None


# ---------------------------------------------------------------------------
# The move
# ---------------------------------------------------------------------------


def move_project(
    opts: MoveOptions,
    *,
    confirm: Confirm,
    progress: Progress = stderr_progress,
    prefix_for: PrefixFor = default_prefix,
    registered: Callable[[], list[KnownHost]] = _registered_hosts,
    repoint: Callable[[str, str, str], int] | None = None,
    now: datetime | None = None,
) -> MoveResult:
    """Move project ``opts.name`` to ``opts.to`` (spec 041). See module docstring."""
    try:
        validate_project_name(opts.name)
    except ValueError as e:
        raise PreconditionError(f"Invalid project name: {e}") from e
    if repoint is None:
        from remo_cli.core.tab_records import repoint as repoint_records

        repoint = repoint_records

    target_host = resolve_host(opts.to)
    source_host = _resolve_source(opts, target_host, prefix_for, registered, progress)
    target = _Host(target_host, prefix_for)
    if opts.path and target_host.type != LOCAL_HOST_TYPE:
        warning = local_home_path_warning(opts.path, target.name)
        if warning:
            progress(warning)
    target.require(MOVE_OPERATIONS, "move projects")
    dst = target.state(
        opts.name, path=opts.path, include_ignored=False, estimate=False, engine=True
    )

    if source_host is None:
        if dst.status is not None and dst.incoming is not None:
            return _already_moved(opts, None, target, dst, prefix_for, repoint, progress)
        if dst.status is not None:
            raise PreconditionError(
                f"{opts.name} is already on {target.name}, and no other host lists it."
            )
        raise PreconditionError(
            f"No registered host has a project named {opts.name}. List a host's projects: remo projects list HOST"
        )

    source = _Host(source_host, prefix_for)
    source.require(MOVE_OPERATIONS, "move projects")
    src = source.state(
        opts.name, path=None, include_ignored=opts.include_ignored, estimate=True, engine=False
    )
    decision = decide_stage(src, dst)

    if decision is Decision.ALREADY_MOVED:
        return _already_moved(opts, source, target, dst, prefix_for, repoint, progress, src=src)
    if decision is Decision.COLLISION:
        if (
            src.retired is not None
            and dst.incoming is not None
            and src.retired.move_id == dst.incoming.move_id
        ):
            raise PreconditionError(
                f"{opts.name} already moved from {source.name} to {target.name} (move {src.retired.move_id}), and "
                f"{source.name} has a project named {opts.name} again (at {src.path}). Nothing was changed. To move "
                f"this one too, first remove or rename one of the two (remo projects remove HOST {opts.name})."
            )
        raise PreconditionError(
            f"{target.name} already has a project named {opts.name} (at {dst.path}). Remove it there first "
            f"(remo projects remove {target.name} {opts.name}), or move to another host."
        )
    if decision is Decision.ON_DESTINATION:
        raise PreconditionError(f"{opts.name} is already on {target.name}, not on {source.name}.")
    if decision is Decision.NOT_FOUND:
        if src.status == "missing":
            raise PreconditionError(
                f"{opts.name}'s folder is missing on {source.name} ({src.path}). Re-add it where it is now: "
                f"remo projects add {source.name} PATH --name {opts.name}"
            )
        raise PreconditionError(
            f"{source.name} has no project named {opts.name}. List its projects: remo projects list {source.name}"
        )
    if decision is Decision.FINISH_RETIRE:
        return _finish_retire(opts, source, target, src, dst, confirm, repoint, progress)
    return _fresh_move(opts, source, target, src, dst, confirm, repoint, progress, now)


def _preflight(
    opts: MoveOptions, source: _Host, target: _Host, src: HostMoveState, dst: HostMoveState
) -> None:
    """Every refusal of FR-004/FR-006 before anything changes."""
    name = opts.name
    if src.git == "linked":
        raise PreconditionError(
            f"{name} on {source.name} is a linked Git worktree or submodule checkout: its repository lives "
            "elsewhere and would not move with it. Move the main checkout instead."
        )
    if src.running_jobs:
        job = src.running_jobs[0]
        raise PreconditionError(
            f"{name} has a running job on {source.name} ({', '.join(src.running_jobs)}). Wait for it to finish, "
            f"or cancel it: remo jobs cancel {source.name} {job}"
        )
    if dst.dest_exists:
        raise PreconditionError(
            f"{dst.dest} already exists on {target.name}. Choose another folder with --path, or move it aside."
        )
    needed = space_needed(src.estimate_bytes)
    if needed is not None and dst.free_bytes is not None and dst.free_bytes < needed:
        raise PreconditionError(
            f"Not enough space on {target.name}: the copy needs about {human_bytes(needed)} "
            f"({human_bytes(src.estimate_bytes)} + 10%), and {human_bytes(dst.free_bytes)} is free for "
            f"{os.path.dirname(dst.dest)}. Free some space there, or choose another folder with --path."
        )
    if src.has_devcontainer:
        if not dst.docker:
            raise PreconditionError(
                f"{target.name}'s container engine is not answering, and {name} has a dev container to build "
                f"there. Start it on {target.name} (check: remo doctor {target.name})."
            )
        if not dst.runtime_present:
            raise PreconditionError(
                f"{target.name} has no dev container runtime ({dst.runtime}). Install the host tools: "
                f"{upgrade_command_for(target.host)}"
            )


def _ask(confirm: Confirm, prompt: str, declined: str) -> None:
    if not confirm(prompt):
        raise UserAbortedError(f"{declined} Re-run with --yes to proceed without a prompt.")


_IGNORED_NOTE = (
    "Note: files Git ignores in {name} on {host} are not copied (no --include-ignored) and are deleted "
    "with the checkout (--delete-source)."
)


def _ignored_warning(src: HostMoveState, include_ignored: bool) -> str:
    """--delete-source on a Git checkout without --include-ignored deletes what
    was never copied: files Git ignores (.env files, local databases, build
    outputs). Say so in the question itself."""
    if include_ignored or src.git != "git":
        return ""
    return (
        " Files Git ignores (.env files, local data, build outputs) are NOT copied without "
        "--include-ignored and would be deleted with it."
    )


def lfs_warning(name: str, src: HostMoveState, dst: HostMoveState, target_name: str) -> str | None:
    """A warning when NAME uses Git LFS and the destination has no git-lfs (#368).

    The move itself does not need git-lfs on either host (verification runs no
    filter), so this never refuses; but without it, Git on the destination
    shows every LFS file as modified. Unknown (older host tools) says nothing.
    """
    if src.lfs is not True or dst.git_lfs is not False:
        return None
    return (
        f"Warning: {name} uses Git LFS, and git-lfs is not installed on {target_name}. The files are copied "
        f"and verified as they are, but Git on {target_name} will show the LFS files as modified until "
        "git-lfs is installed there (then run: git lfs install)."
    )


def _live_text(src: HostMoveState) -> str:
    parts = []
    if src.terminals is None:
        parts.append("its terminals could not be counted")
    elif src.terminals:
        parts.append(f"{src.terminals} terminal{'s' if src.terminals != 1 else ''} open")
    if src.container_running:
        parts.append("its dev container is running")
    return ", ".join(parts) or "it is in use"


def _fresh_move(
    opts: MoveOptions,
    source: _Host,
    target: _Host,
    src: HostMoveState,
    dst: HostMoveState,
    confirm: Confirm,
    repoint: Callable[[str, str, str], int],
    progress: Progress,
    now: datetime | None,
) -> MoveResult:
    name = opts.name
    _preflight(opts, source, target, src, dst)
    free = "unknown" if dst.free_bytes is None else human_bytes(dst.free_bytes)
    if dst.free_bytes is None:
        # df gave no answer: the space check (FR-004) cannot be made. Say so
        # rather than skip it silently; a copy that runs out of space fails
        # in the copy stage, with nothing retired and the staging copy removed.
        progress(
            f"Warning: could not tell how much space is free on {target.name} for {os.path.dirname(dst.dest)}; "
            "the space check was skipped."
        )
    lfs = lfs_warning(name, src, dst, target.name)
    if lfs:
        progress(lfs)
    progress(
        f"Moving {name} from {source.name} to {target.name}: about {src.estimate_files or 0} entries, "
        f"{human_bytes(src.estimate_bytes)} (free on {target.name}: {free})."
    )
    stop_confirmed = False
    if src.live:
        _ask(
            confirm,
            f"{name} is open on {source.name} ({_live_text(src)}). Stop it to move it?",
            f"Not moved: {name} is still open on {source.name}.",
        )
        stop_confirmed = True
    if opts.delete_source:
        _ask(
            confirm,
            f"Delete {name}'s checkout on {source.name} once the copy is verified (no backup is kept)?"
            + _ignored_warning(src, opts.include_ignored),
            f"Not moved: {name} was left as it is.",
        )
        if not opts.include_ignored and src.git == "git":
            progress(_IGNORED_NOTE.format(name=name, host=source.name))

    move_id = new_move_id(now)
    path_words = ["--path", opts.path] if opts.path else []
    ignored = ["--include-ignored"] if opts.include_ignored else []
    stage = Stage.PREFLIGHT
    staging_cleaned = True
    result = MoveResult(
        project=name,
        source=source.name,
        target=target.name,
        move_id=move_id,
        outcome="moved",
        path=None,
        has_devcontainer=src.has_devcontainer,
    )
    try:
        if dst.staging:
            target.call(
                ["move", "discard", "--name", name, *path_words, "--json"], timeout=STOP_TIMEOUT
            )
        progress(f"Stopping {name} on {source.name}…")
        stop_words = ["move", "stop", "--project", name]
        if not stop_confirmed:
            stop_words.append("--if-idle")
        source.call([*stop_words, "--json"], timeout=STOP_TIMEOUT)
        stage = Stage.STOPPED
        progress(f"Copying {name} to {target.name}…")
        staging_cleaned = False
        _stream(source, target, name, move_id, path_words, ignored)
        stage = Stage.COPIED
        progress("Verifying the copy…")
        source_manifest = source.manifest(["--project", name, *ignored])
        copy_manifest = target.manifest(["--staging", move_id, "--name", name, *path_words])
        difference = describe_difference(source_manifest, copy_manifest)
        if difference is not None:
            staging_cleaned = _discard(target, name, move_id, path_words)
            raise MoveVerificationError(
                stage.value,
                f"The copy of {name} on {target.name} does not match {source.name}: {difference}. "
                + _upgrade_hint(source, target, source_manifest, copy_manifest)
                + _where(stage, name, source, target, staging_cleaned, dst.dest),
            )
        stage = Stage.VERIFIED
        result.verified = source_manifest
        installed = target.call(
            [
                "move",
                "install",
                "--name",
                name,
                "--move-id",
                move_id,
                "--from",
                source.name,
                *ignored,
                *path_words,
                "--json",
            ],
            timeout=SHORT_TIMEOUT,
        )
        staging_cleaned = True
        stage = Stage.INSTALLED
        result.path = str(installed.get("path") or dst.dest)
        progress(
            f"Installed {name} on {target.name} at {result.path}; retiring {source.name}'s copy…"
        )
        retired = _retire(source, name, move_id, target.name, source_manifest.digest, opts)
        stage = Stage.RETIRED
        result.backup = retired.get("backup") if isinstance(retired.get("backup"), str) else None
        result.source_deleted = opts.delete_source
        result.trust_revoked = bool(retired.get("trust_revoked"))
        result.tab_records_repointed = repoint(source.name, name, target.name)
    except MoveInterruptedError:
        raise
    except (ProviderError, KeyboardInterrupt, Exception) as e:
        if stage in (Stage.STOPPED, Stage.COPIED, Stage.VERIFIED) and not staging_cleaned:
            staging_cleaned = _discard(target, name, move_id, path_words)
        if isinstance(e, KeyboardInterrupt):
            reason = "interrupted"
        else:
            reason = str(e) or type(e).__name__
        if stage is Stage.INSTALLED and _retired_by(source, name, move_id):
            # The retire failed after the source's checkout had left its path
            # (a leftover .remo-delete folder that would not go): the project
            # is no longer on both hosts, whatever the failure says (#369).
            raise MoveInterruptedError(
                Stage.RETIRED.value,
                f"The move of {name} stopped ({reason}). {name} moved to {target.name} and "
                f"{source.name}'s copy was retired, but its cleanup and this machine's tab records "
                "were not finished. Run the same command again to finish.",
            ) from e
        raise MoveInterruptedError(
            stage.value,
            f"The move of {name} stopped ({reason}). "
            + _where(stage, name, source, target, staging_cleaned, dst.dest),
        ) from e
    return result


def _retire(
    source: _Host,
    name: str,
    move_id: str,
    target_name: str,
    digest: str,
    opts: MoveOptions,
    *,
    include_ignored: bool | None = None,
) -> dict[str, Any]:
    ignored = opts.include_ignored if include_ignored is None else include_ignored
    words = [
        "move",
        "retire",
        "--project",
        name,
        "--move-id",
        move_id,
        "--to",
        target_name,
        "--expect-digest",
        digest,
    ]
    if ignored:
        words.append("--include-ignored")
    if opts.delete_source:
        words.append("--delete")
    return source.call([*words, "--json"], timeout=None)


def _retired_by(source: _Host, name: str, move_id: str) -> bool:
    """True when the source records NAME as retired by this move."""
    try:
        state = source.state(name, path=None, include_ignored=False, estimate=False, engine=False)
    except Exception:  # noqa: BLE001 — unknown means "say what we know", the safe message
        return False
    return state.retired is not None and state.retired.move_id == move_id


def local_home_path_warning(path: str, target_name: str) -> str | None:
    """A warning when --path looks like this machine's shell expanded "~".

    ``--path ~/x`` unquoted reaches remo as this machine's home folder, not
    the destination's. It may still be meant (the same home path on both), so
    this warns and never refuses.
    """
    home = os.path.expanduser("~").rstrip("/")
    if not home or home == "~":
        return None
    if path != home and not path.startswith(home + "/"):
        return None
    rest = path[len(home) :]
    return (
        f"Warning: --path {path} is under this machine's home folder ({home}). If you meant the home "
        f"folder on {target_name}, your shell expanded ~ before remo saw it: quote it, as in "
        f"--path '~{rest}'."
    )


def _discard(target: _Host, name: str, move_id: str, path_words: list[str]) -> bool:
    try:
        target.call(
            ["move", "discard", "--name", name, "--move-id", move_id, *path_words, "--json"],
            timeout=STOP_TIMEOUT,
        )
        return True
    except (ProviderError, Exception):  # noqa: BLE001 — reported in the message instead
        return False


def _upgrade_hint(
    source: _Host, target: _Host, source_manifest: Manifest, copy_manifest: Manifest
) -> str:
    """When one host's tools still compare file names byte for byte, the copy
    may differ only in how a name is spelled (#369): name that host and how to
    upgrade it, so the user is not left with an unexplained mismatch."""
    stale = stale_name_form(source_manifest, copy_manifest)
    if stale is None:
        return ""
    old = source if stale == "source" else target
    other = target if old is source else source
    return (
        f"{old.name}'s host tools compare file names the old way, unlike {other.name}'s; upgrade them "
        f"({upgrade_command_for(old.host)}) and run the same command again. "
    )


def _where(
    stage: Stage, name: str, source: _Host, target: _Host, staging_cleaned: bool, dest: str
) -> str:
    """What is on which host now, and the next step (FR-014)."""
    if stage is Stage.PREFLIGHT:
        return (
            f"Nothing was copied; {name} is still complete on {source.name}. Fix the problem and run the same "
            "command again."
        )
    if stage in (Stage.STOPPED, Stage.COPIED, Stage.VERIFIED):
        leftover = (
            f"The partial copy on {target.name} was removed."
            if staging_cleaned
            else f"A partial copy may remain hidden beside {dest} on {target.name}; the next run removes it."
        )
        return (
            f"{name} is complete and unchanged on {source.name} (stopped; open it with: remo shell "
            f"{source.name} -p {name}). {leftover} Run the same command again to retry."
        )
    if stage is Stage.INSTALLED:
        return (
            f"{name} is now on {target.name} AND still on {source.name} (not retired). Run the same command "
            f"again to finish: it checks both copies match before retiring {source.name}'s. To keep {name} on "
            f"{source.name} instead: remo projects remove {target.name} {name}, then delete {dest} on {target.name}."
        )
    return (
        f"{name} moved to {target.name} and {source.name}'s copy was retired, but this machine's tab "
        "records were not updated. Run the same command again to finish."
    )


def _stream(
    source: _Host, target: _Host, name: str, move_id: str, path_words: list[str], ignored: list[str]
) -> None:
    """``move pack`` on the source piped into ``move receive`` on the destination."""
    pack_argv = [
        *source.prefix(),
        *remo_host_command_words(["move", "pack", "--project", name, *ignored]),
    ]
    recv_argv = [
        *target.prefix(),
        *remo_host_command_words(
            ["move", "receive", "--name", name, "--move-id", move_id, *path_words, "--json"]
        ),
    ]
    with tempfile.TemporaryFile() as pack_err, tempfile.TemporaryFile() as recv_err:
        try:
            pack = subprocess.Popen(
                pack_argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=pack_err
            )
        except OSError as e:
            raise OperationFailedError(f"could not start the copy from {source.name}: {e}") from e
        try:
            try:
                recv = subprocess.Popen(
                    recv_argv, stdin=pack.stdout, stdout=subprocess.PIPE, stderr=recv_err
                )
            except OSError as e:
                raise OperationFailedError(f"could not start the copy to {target.name}: {e}") from e
            assert pack.stdout is not None
            pack.stdout.close()  # the receiver owns the read end now
            try:
                recv_out, _ = recv.communicate()
                pack.wait()
            finally:
                for proc in (recv, pack):
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
        finally:
            if pack.poll() is None:
                pack.kill()
                pack.wait()
        pack_err.seek(0)
        recv_err.seek(0)
        pack_msg = _bare(pack_err.read().decode("utf-8", "replace"))
        recv_msg = _bare(recv_err.read().decode("utf-8", "replace"))
    if pack.returncode != 0:
        # A receiver that stops reading (a full disk, a refusal) kills the
        # sender with a broken pipe: then the receiver's reason is the cause.
        also = (
            f"; {target.name} stopped receiving (exit {recv.returncode}): {recv_msg or 'no detail'}"
            if recv.returncode != 0
            else ""
        )
        raise OperationFailedError(
            f"reading {name} on {source.name} failed (exit {pack.returncode}): {pack_msg or 'no detail'}{also}"
        )
    if recv.returncode != 0:
        if recv.returncode == 3:
            raise PreconditionError(f"{target.name}: {recv_msg}")
        raise OperationFailedError(
            f"writing {name} on {target.name} failed (exit {recv.returncode}): {recv_msg or 'no detail'}"
        )
    try:
        payload = json.loads(recv_out.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise OperationFailedError(
            f"{target.name} answered 'move receive' unexpectedly: {e}"
        ) from e
    if not isinstance(payload, dict) or not isinstance(payload.get("staging"), str):
        raise OperationFailedError(f"{target.name} answered 'move receive' unexpectedly")


def _finish_retire(
    opts: MoveOptions,
    source: _Host,
    target: _Host,
    src: HostMoveState,
    dst: HostMoveState,
    confirm: Confirm,
    repoint: Callable[[str, str, str], int],
    progress: Progress,
) -> MoveResult:
    """Both hosts hold NAME and the destination's copy arrived by a move: an
    interrupted move. Retire the source only if both copies are identical."""
    name = opts.name
    assert dst.incoming is not None
    move_id = dst.incoming.move_id
    ignored = dst.incoming.include_ignored
    words = ["--project", name, *(["--include-ignored"] if ignored else [])]
    progress(
        f"{name} is on both {source.name} and {target.name} (an earlier move, {move_id}); comparing them…"
    )
    if src.running_jobs:
        raise PreconditionError(
            f"{name} has a running job on {source.name} ({', '.join(src.running_jobs)}); nothing was retired. "
            f"Cancel it first: remo jobs cancel {source.name} {src.running_jobs[0]}"
        )
    if src.live:
        _ask(
            confirm,
            f"{name} is open on {source.name} ({_live_text(src)}). Stop it to finish the move?",
            f"Not finished: {name} is still open on {source.name}; both copies were kept.",
        )
        source.call(["move", "stop", "--project", name, "--json"], timeout=STOP_TIMEOUT)
    if opts.delete_source:
        _ask(
            confirm,
            f"Delete {name}'s checkout on {source.name} once both copies are confirmed identical (no backup)?"
            + _ignored_warning(src, ignored),
            f"Not finished: both copies of {name} were kept.",
        )
        if not ignored and src.git == "git":
            progress(_IGNORED_NOTE.format(name=name, host=source.name))
    source_manifest = source.manifest(words)
    copy_manifest = target.manifest(words)
    difference = describe_difference(source_manifest, copy_manifest)
    if difference is not None:
        raise MoveVerificationError(
            Stage.INSTALLED.value,
            f"{name} is on both {source.name} and {target.name}, and they differ: {difference}. "
            + _upgrade_hint(source, target, source_manifest, copy_manifest)
            + "Nothing was retired. Keep the one you want and remove the other from its host's list "
            f"(remo projects remove HOST {name}).",
        )
    result = MoveResult(
        project=name,
        source=source.name,
        target=target.name,
        move_id=move_id,
        outcome="moved",
        path=dst.path,
        verified=source_manifest,
        has_devcontainer=src.has_devcontainer,
    )
    try:
        retired = _retire(
            source,
            name,
            move_id,
            target.name,
            source_manifest.digest,
            opts,
            include_ignored=ignored,
        )
    except ProviderError as e:
        raise MoveInterruptedError(
            Stage.INSTALLED.value,
            f"The move of {name} stopped ({e}). "
            + _where(Stage.INSTALLED, name, source, target, True, dst.dest),
        ) from e
    result.backup = retired.get("backup") if isinstance(retired.get("backup"), str) else None
    result.source_deleted = opts.delete_source
    result.trust_revoked = bool(retired.get("trust_revoked"))
    result.tab_records_repointed = repoint(source.name, name, target.name)
    return result


def _already_moved(
    opts: MoveOptions,
    source: _Host | None,
    target: _Host,
    dst: HostMoveState,
    prefix_for: PrefixFor,
    repoint: Callable[[str, str, str], int],
    progress: Progress,
    *,
    src: HostMoveState | None = None,
) -> MoveResult:
    """The destination already holds NAME from a move and the source does not."""
    assert dst.incoming is not None
    name = opts.name
    move_id = dst.incoming.move_id
    source_label = source.name if source is not None else dst.incoming.detail
    if source is None and source_label:
        try:
            source = _Host(resolve_host(source_label), prefix_for)
        except PreconditionError:
            source = None
    backup: str | None = None
    if source is not None:
        if src is None:
            try:
                source.require(MOVE_OPERATIONS, "move projects")
                src = source.state(
                    name, path=None, include_ignored=False, estimate=False, engine=False
                )
            except ProviderError:
                src = None
        finish = [
            "move",
            "retire",
            "--project",
            name,
            "--move-id",
            move_id,
            "--to",
            target.name,
            "--expect-digest",
            "0" * 64,
            "--json",
        ]
        if src is not None and src.retired is not None and src.retired.move_id == move_id:
            backup = src.retired.detail or None
            # Finish a cleanup the earlier run may not have completed.
            source.call(finish, timeout=None)  # may delete a large .remo-delete folder
        elif src is not None and src.status == "missing":
            # The source still lists NAME but its folder is gone: the earlier
            # run may have been killed between moving the checkout aside and
            # recording it. The host recognizes this move's own backup folder
            # and finishes; anything else it refuses, and is reported, not hidden.
            try:
                retired = source.call(finish, timeout=None)
            except PreconditionError as e:
                progress(f"Left {source.name}'s list as it is: {e}")
            else:
                backup = retired.get("backup") if isinstance(retired.get("backup"), str) else None
    repointed = repoint(source_label, name, target.name) if source_label else 0
    progress(f"{name} already moved to {target.name} (move {move_id}); nothing to copy.")
    return MoveResult(
        project=name,
        source=source_label or None,
        target=target.name,
        move_id=move_id,
        outcome="already-moved",
        path=dst.path,
        backup=backup,
        tab_records_repointed=repointed,
    )


def render_move_result(result: MoveResult) -> str:
    lines: list[str] = []
    if result.outcome == "already-moved":
        lines.append(
            f"{result.project} already moved to {result.target}"
            + (f" from {result.source}." if result.source else ".")
        )
    else:
        detail = ""
        if result.verified is not None:
            detail = (
                f" ({result.verified.files} files, {human_bytes(result.verified.bytes)}, verified)"
            )
        lines.append(f"Moved {result.project} from {result.source} to {result.target}{detail}.")
    if result.backup:
        lines.append(f"Backup on {result.source}: {result.backup}")
        lines.append(
            f"  list: remo projects backups list {result.source} · remove: "
            f"remo projects backups remove {result.source} {result.move_id}"
        )
    elif result.source_deleted:
        lines.append(f"{result.source}'s copy was deleted (--delete-source); no backup was kept.")
    if result.trust_revoked:
        lines.append(
            f"Revoked the reference-runtime workspace approval for the old path on {result.source}."
        )
    if result.tab_records_repointed:
        n = result.tab_records_repointed
        lines.append(
            f"remo resume now follows {result.project} to {result.target} ({n} tab{'s' if n != 1 else ''})."
        )
    lines.append(f"Open it: {result.next_command}")
    if result.has_devcontainer:
        lines.append(
            "  The first start builds its dev container there. A project with host hooks needs approval on "
            "that host first: docs/workspace-trust.md"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Backups
# ---------------------------------------------------------------------------


def list_backups(host: KnownHost, *, prefix_for: PrefixFor = default_prefix) -> list[Backup]:
    h = _Host(host, prefix_for)
    h.require(BACKUP_OPERATIONS, "list or remove move backups")
    payload = h.call(["backups", "list", "--json"], timeout=SHORT_TIMEOUT)
    raw = payload.get("backups", [])
    found: list[Backup] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                found.append(
                    Backup(
                        id=item["id"],
                        project=str(item.get("project", "")),
                        path=str(item.get("path", "")),
                        moved_to=str(item.get("moved_to", "")),
                        created_at=str(item.get("created_at", "")),
                        status=str(item.get("status", "")),
                    )
                )
    return found


def find_backup(
    host: KnownHost, backup_id: str, *, prefix_for: PrefixFor = default_prefix
) -> Backup:
    if not MOVE_ID_RE.match(backup_id):
        raise PreconditionError(
            f"'{backup_id}' is not a backup id. List them: remo projects backups list {host.name}"
        )
    for backup in list_backups(host, prefix_for=prefix_for):
        if backup.id == backup_id:
            return backup
    raise PreconditionError(
        f"{host.name} has no backup {backup_id}. List them: remo projects backups list {host.name}"
    )


def remove_backup(
    host: KnownHost, backup_id: str, *, prefix_for: PrefixFor = default_prefix
) -> None:
    _Host(host, prefix_for).call(["backups", "delete", "--id", backup_id, "--json"], timeout=None)


def render_backups(backups: list[Backup], host: KnownHost) -> str:
    if not backups:
        return f"No backups on {host.name}."
    rows = [("ID", "PROJECT", "MOVED TO", "CREATED", "STATUS", "PATH")]
    rows += [(b.id, b.project, b.moved_to, b.created_at, b.status, b.path) for b in backups]
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]) - 1)]
    return "\n".join(
        "  ".join([*(c.ljust(w) for c, w in zip(r[:-1], widths, strict=True)), r[-1]]).rstrip()
        for r in rows
    )
