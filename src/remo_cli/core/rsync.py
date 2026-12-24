"""Rsync-based file transfer for remo cp.

Spec 037 (US2) qualified this path against a real sshd; the rules it fixed:

* ``-a`` implies ``-r``, so a non-recursive copy passes ``--no-recursive`` —
  and because rsync then merely *prints* ``skipping directory NAME`` and exits
  0, that line is turned into an error naming the directory (POSIX ``cp``
  semantics: files named alongside are still copied, the exit is non-zero).
* The ``-e`` remote-shell string follows rsync's own splitting rule: each SSH
  option is wrapped in double quotes and an inner ``"`` is doubled.
* Ownership is never recreated (``--no-owner --no-group``): a numeric uid from
  another machine means nothing here. Modes, times and links are preserved.
* Paths follow ``--``, so a local name that starts with ``-`` (a file called
  ``-v``, or ``--rsh=CMD`` picked up by a shell glob) is a path, never an rsync
  option — ``--rsh`` would otherwise run CMD on this machine.
* A host path reaches the far rsync exactly as typed, spaces, quotes and other
  special characters included. That is rsync's job, not ours (escaping here
  too would escape twice), so the local rsync is checked first
  (:func:`local_rsync`): GNU rsync 3.2.4 and newer protect host paths by
  default, 3.0.0–3.2.3 get ``--protect-args``, and anything else — Apple's
  ``openrsync``, a GNU rsync older than 3.0.0, an unrecognised build — is
  refused before any host is contacted. ``RSYNC_OLD_ARGS``, which turns that
  protection off in 3.2.4+, is never passed on.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field

from remo_cli.core.errors import LocalRsyncError
from remo_cli.core.output import print_error

RSYNC_BASE_ARGS = ("-az", "--no-owner", "--no-group")

#: GNU rsync protects host paths by default from this release on.
PROTECTS_BY_DEFAULT = (3, 2, 4)
#: The oldest GNU rsync with ``--protect-args``.
OLDEST_SUPPORTED = (3, 0, 0)
#: Environment variables that would weaken that protection; never passed on.
UNSAFE_ENV_VARS = ("RSYNC_OLD_ARGS",)

RSYNC_MISSING_MESSAGE = "rsync is not installed. Please install rsync and try again."
_INSTALL_HINT = "brew install rsync"

_GNU_VERSION_RE = re.compile(r"^rsync\s+version\s+v?(\d+)\.(\d+)\.(\d+)")

_SKIPPED_DIR_RE = re.compile(r"^skipping directory (.+)$")

# ssh's own words when it cannot connect or authenticate (lowercased). rsync
# normally reports such a failure as exit 255, but it can race ssh's exit and
# report 12 ("error in rsync protocol data stream") instead — measured with
# GNU rsync 3.5.2 on macOS in 12 of 80 tries (#406) — so on exit 12 this text
# is what tells an SSH failure apart from a protocol one.
_SSH_FAILURE_MARKERS = (
    "ssh: connect to host",
    "connection refused",
    "could not resolve hostname",
    "host key verification failed",
    "connection timed out",
    "operation timed out",
    "kex_exchange_identification",
    "connection closed by",
    "connection reset by",
    "no route to host",
)
# "Permission denied (publickey,password)." is ssh's; rsync's own is
# "Permission denied (13)", a number, which stays a destination problem.
_SSH_AUTH_DENIED_RE = re.compile(r"permission denied \([a-z]")


@dataclass
class CopyOutcome:
    """What one rsync run produced (spec 037 data-model.md ``CopyOutcome``)."""

    returncode: int
    skipped_dirs: list[str] = field(default_factory=list)
    hint: str | None = None


@dataclass(frozen=True)
class LocalRsync:
    """The rsync on this machine, as far as ``remo cp`` cares.

    ``extra_args`` are what it needs so that host paths reach the far side
    untouched: nothing for GNU rsync 3.2.4+, ``--protect-args`` before that.
    """

    version: tuple[int, int, int]
    extra_args: tuple[str, ...] = ()


def classify_rsync_version(text: str) -> LocalRsync:
    """Decide from ``rsync --version`` output whether ``remo cp`` can use it.

    Raises :exc:`LocalRsyncError` (one line, naming the remedy) for Apple's
    ``openrsync``, a GNU rsync older than 3.0.0, or output that is not GNU
    rsync's.
    """
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    if first.lower().startswith("openrsync"):
        raise LocalRsyncError(
            "remo cp needs GNU rsync on this machine; openrsync can misplace host paths "
            f"with spaces, quotes or other special characters: {_INSTALL_HINT}"
        )
    match = _GNU_VERSION_RE.match(first)
    if match is not None:
        version = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if version >= PROTECTS_BY_DEFAULT:
            return LocalRsync(version)
        if version >= OLDEST_SUPPORTED:
            return LocalRsync(version, ("--protect-args",))
    found = first or "no version output"
    raise LocalRsyncError(
        f"remo cp needs GNU rsync 3.0.0 or newer on this machine (found: {found}): "
        f"install it (on macOS: {_INSTALL_HINT})"
    )


#: One probe per rsync binary per process (keyed by its resolved path).
_PROBES: dict[str, LocalRsync] = {}


def local_rsync() -> LocalRsync:
    """Probe the ``rsync`` on ``PATH`` once and classify it.

    Raises :exc:`LocalRsyncError` when rsync is missing, cannot be run, or
    cannot be used safely (:func:`classify_rsync_version`). Nothing here
    contacts a host.
    """
    path = shutil.which("rsync")
    if path is None:
        raise LocalRsyncError(RSYNC_MISSING_MESSAGE)
    cached = _PROBES.get(path)
    if cached is not None:
        return cached
    try:
        result = subprocess.run(
            [path, "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LocalRsyncError(
            f"could not run '{path} --version' ({exc}): install GNU rsync "
            f"(on macOS: {_INSTALL_HINT})"
        ) from exc
    text = (result.stdout or b"").decode(errors="replace")
    if not text.strip():
        text = (result.stderr or b"").decode(errors="replace")
    probe = classify_rsync_version(text)
    _PROBES[path] = probe
    return probe


def rsync_environment() -> dict[str, str]:
    """This process's environment without the variables that would let rsync
    hand host paths to the remote shell unprotected."""
    return {key: value for key, value in os.environ.items() if key not in UNSAFE_ENV_VARS}


def rsync_e_command(ssh_opts: Sequence[str]) -> str:
    """The ``rsync -e`` value for *ssh_opts*.

    rsync splits this string itself (rsync(1), ``--rsh``): spaces separate
    arguments, single and double quotes group, and a doubled quote inside a
    quoted string is one literal quote. Wrapping every option in ``"…"`` and
    doubling its inner ``"`` therefore hands ssh exactly *ssh_opts*; single
    quotes (an EC2 ``ProxyCommand``'s ``'portNumber=%p'``) are literal inside
    double quotes and need nothing.
    """
    quoted = "".join(' "' + opt.replace('"', '""') + '"' for opt in ssh_opts)
    return "ssh" + quoted


def build_rsync_argv(
    ssh_opts: Sequence[str],
    sources: Sequence[str],
    dest: str,
    *,
    recursive: bool,
    progress: bool,
    extra_args: Sequence[str] = (),
) -> list[str]:
    argv = ["rsync", *RSYNC_BASE_ARGS, *extra_args]
    if not recursive:
        argv.append("--no-recursive")
    if progress:
        argv.append("--progress")
    # `--` ends option parsing: every source and the destination is a path,
    # whatever it starts with (a local `--rsh=CMD` would otherwise run CMD).
    argv += ["-e", rsync_e_command(ssh_opts), "--", *sources, dest]
    return argv


def skipped_directories(stdout: str, sources: Sequence[str], ssh_target: str) -> list[str]:
    """Directory names rsync skipped in non-recursive mode.

    A source written with a trailing slash is reported as ``.``; name the
    source(s) the user typed instead, without the ``user@host:`` prefix.
    """
    names: list[str] = []
    for line in stdout.splitlines():
        match = _SKIPPED_DIR_RE.match(line.strip())
        if not match:
            continue
        name = match.group(1)
        if name == ".":
            prefix = f"{ssh_target}:"
            slashed = [s.removeprefix(prefix) for s in sources if s.endswith("/")]
            names.extend(slashed or ["."])
        else:
            names.append(name)
    # One message per directory even if rsync reported it twice.
    return list(dict.fromkeys(names))


def _is_ssh_failure(text: str) -> bool:
    """Whether lowercased rsync stderr carries ssh's own connection failure."""
    return any(marker in text for marker in _SSH_FAILURE_MARKERS) or bool(
        _SSH_AUTH_DENIED_RE.search(text)
    )


def failure_hint(returncode: int, stderr: str, host_label: str | None) -> str | None:
    """One actionable line for a recognised rsync failure (research R9)."""
    if returncode == 0:
        return None
    where = host_label or "the remote host"
    text = stderr.lower()
    if returncode in (12, 127) and ("command not found" in text or "rsync: not found" in text):
        return f"rsync is missing on {where}: install it there (e.g. sudo apt install rsync)"
    if returncode == 255 or (returncode == 12 and _is_ssh_failure(text)):
        # ssh's own failure (rsync never uses 255) — including an SSH
        # "Permission denied (publickey)", which is not about the destination.
        target = f"remo shell {host_label}" if host_label else "remo shell"
        return f"SSH connection failed (exit {returncode}): check that '{target}' works"
    if "permission denied" in text:
        return "Permission denied at the destination: check the path and its owner"
    if "not a directory" in text:
        return "Part of the destination path is a file, not a directory: check the path"
    if "mkdir" in text and "failed" in text:
        return "The destination directory does not exist: create its parent first"
    if "no such file or directory" in text:
        return "A source path does not exist: check the path (remote paths are on the host)"
    if returncode == 3:
        # rsync's "errors selecting input/output files, dirs". Its own reason
        # can be lost in a race when the far side exits first (measured: 2 of
        # 60 runs under load printed nothing), so this hint never depends on it.
        return (
            "rsync could not use a source or destination path (exit 3): check that each "
            "source exists and that the destination's parent is a directory"
        )
    return None


def _run_streaming(argv: list[str], env: dict[str, str]) -> tuple[int, str, str]:
    """Run rsync with stdout passed through to the terminal as it arrives
    (``--progress`` redraws with carriage returns, so chunks, not lines)
    while keeping a copy to scan for skipped directories. stderr is drained
    on a thread so neither pipe can fill and stall rsync."""
    collected = bytearray()
    errors: list[bytes] = []
    out = getattr(sys.stdout, "buffer", None)
    with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as process:
        assert process.stdout is not None and process.stderr is not None
        stderr_pipe = process.stderr
        drain = threading.Thread(target=lambda: errors.append(stderr_pipe.read()), daemon=True)
        drain.start()
        while chunk := os.read(process.stdout.fileno(), 65536):
            collected += chunk
            if out is not None:
                out.write(chunk)
                out.flush()
            else:
                sys.stdout.write(chunk.decode(errors="replace"))
                sys.stdout.flush()
        drain.join()
        returncode = process.wait()
    return returncode, collected.decode(errors="replace"), b"".join(errors).decode(errors="replace")


def transfer(
    ssh_opts: list[str],
    ssh_target: str,
    sources: list[str],
    dest: str,
    recursive: bool = False,
    progress: bool = False,
    host_label: str | None = None,
) -> int:
    """Execute an rsync transfer using the given SSH options.

    Parameters
    ----------
    ssh_opts:
        SSH option flags (flat list, e.g. ``["-o", "StrictHostKeyChecking=no"]``).
    ssh_target:
        The ``user@host`` string; the caller embeds it into *sources* or
        *dest*, and it is stripped again when naming a skipped source.
    sources:
        One or more source paths.  For downloads these will contain the
        ``user@host:`` prefix; for uploads they are plain local paths.
    dest:
        The destination path.  For uploads this will contain the
        ``user@host:`` prefix; for downloads it is a plain local path.
    recursive:
        When ``False``, directories are refused (``--no-recursive``).
    progress:
        When ``True``, add ``--progress`` and stream rsync's stdout live.
    host_label:
        The host's name, used only in hint text.

    Returns
    -------
    int
        The rsync exit code, or 1 when rsync succeeded but skipped a
        directory because ``-r`` was not given, or when this machine's rsync
        is missing or cannot be used safely (nothing is run then).
    """
    try:
        rsync = local_rsync()
    except LocalRsyncError as exc:
        print_error(str(exc))
        return 1
    argv = build_rsync_argv(
        ssh_opts,
        sources,
        dest,
        recursive=recursive,
        progress=progress,
        extra_args=rsync.extra_args,
    )
    env = rsync_environment()

    # stderr is read from a pipe to EOF, not from a file: when the far side
    # fails, its message arrives through ssh, which can still be writing
    # after rsync itself has exited (measured: a temp file read at rsync's
    # exit came up empty). A pipe is held open until ssh is done.
    try:
        if progress:
            rc, stdout, stderr = _run_streaming(argv, env)
        else:
            result = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            rc = result.returncode
            stdout = (result.stdout or b"").decode(errors="replace")
            stderr = (result.stderr or b"").decode(errors="replace")
    except FileNotFoundError:
        print_error(RSYNC_MISSING_MESSAGE)
        return 1
    stderr_content = stderr.strip()

    outcome = CopyOutcome(
        returncode=rc,
        skipped_dirs=skipped_directories(stdout, sources, ssh_target),
        hint=failure_hint(rc, stderr_content, host_label),
    )

    if outcome.returncode != 0:
        print_error("Transfer failed.")
        if stderr_content:
            sys.stderr.write(stderr_content + "\n")
        if outcome.hint:
            print_error(outcome.hint)

    for name in outcome.skipped_dirs:
        print_error(f"'{name}' is a directory: use -r to copy directories")
    if outcome.skipped_dirs and outcome.returncode == 0:
        outcome.returncode = 1

    return outcome.returncode
