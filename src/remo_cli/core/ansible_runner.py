"""Ansible playbook runner for remo.

Invokes ansible-playbook as a subprocess, with optional filtered output that
shows only PLAY and TASK names, or verbose pass-through mode.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from remo_cli.core.config import get_ansible_dir, get_remo_home, is_verbose
from remo_cli.core.errors import AnsibleCollectionsError, OperationInterruptedError
from remo_cli.core.output import BLUE, NC, print_error, print_info, print_warning, use_color

# ANSI color reset for inline use
_RESET = NC


def _find_co_installed(name: str) -> str:
    """Find a binary co-installed alongside the running Python interpreter.

    Checks ``sys.executable``'s bin directory first (covers uv tool installs
    and venv installs), then falls back to *name* alone (resolved via PATH).
    """
    candidate = Path(sys.executable).parent / name
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return name


def _plugin_marker_name(playbook_dir: Path) -> str:
    # One marker per plugin playbook directory, so a plugin's requirements
    # changing never re-triggers remo's own install (or another plugin's).
    digest = hashlib.sha256(str(playbook_dir.resolve()).encode()).hexdigest()[:16]
    return f"collections-{digest}.lock"


#: Where a first-run collection install comes from:
#:
#: * ``auto`` (the default): Ansible Galaxy first, from ``requirements.yml``
#:   and its version floors; if that fails and ``git`` is available, the
#:   ``requirements-github.yml`` beside it, with a warning saying so;
#: * ``galaxy``: Galaxy only;
#: * ``github``: the pinned list only: the same collections at release tags on
#:   their GitHub source repositories, installed with ``--no-deps`` so nothing
#:   is resolved on Galaxy. CI sets this.
COLLECTIONS_SOURCE_ENV = "REMO_ANSIBLE_COLLECTIONS_SOURCE"
COLLECTIONS_SOURCES = ("auto", "galaxy", "github")
GITHUB_REQUIREMENTS_NAME = "requirements-github.yml"


def _collections_source(requirements_file: Path) -> str:
    source = os.environ.get(COLLECTIONS_SOURCE_ENV, "").strip().lower() or "auto"
    if source not in COLLECTIONS_SOURCES:
        raise AnsibleCollectionsError(
            f"{COLLECTIONS_SOURCE_ENV} must be one of {', '.join(COLLECTIONS_SOURCES)}, "
            f"not {source!r}",
            str(requirements_file),
        )
    return source


def _galaxy_args(requirements_file: Path) -> list[str]:
    return ["-r", str(requirements_file)]


def _github_args(requirements_file: Path) -> list[str] | None:
    pinned = requirements_file.with_name(GITHUB_REQUIREMENTS_NAME)
    if not pinned.is_file():
        return None
    return ["--no-deps", "-r", str(pinned)]


def collections_install_args(requirements_file: Path) -> list[str]:
    """The arguments of the FIRST ``ansible-galaxy collection install`` attempt.

    Galaxy's for ``auto`` and ``galaxy``; the pinned GitHub list's for
    ``github``. Raises :class:`AnsibleCollectionsError` for an unknown source,
    or for ``github`` when the pinned list beside *requirements_file* is
    missing: falling back to Galaxy then would hide the very outage the
    setting is for.
    """
    if _collections_source(requirements_file) != "github":
        return _galaxy_args(requirements_file)
    args = _github_args(requirements_file)
    if args is None:
        raise AnsibleCollectionsError(
            f"{COLLECTIONS_SOURCE_ENV}=github, but there is no {GITHUB_REQUIREMENTS_NAME} "
            f"beside {requirements_file}",
            str(requirements_file),
        )
    return args


def _galaxy_install(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_find_co_installed("ansible-galaxy"), "collection", "install", "--upgrade", *args],
        capture_output=True,
        text=True,
    )


def _failure_detail(result: subprocess.CompletedProcess[str]) -> str:
    return result.stderr.strip() or f"ansible-galaxy exited {result.returncode}"


def _ensure_collections(
    requirements_file: Path | None = None, marker_name: str = "collections.lock"
) -> None:
    """Install the Ansible collections a requirements.yml names, if it has changed.

    Raises :class:`AnsibleCollectionsError` when the install fails, so the CLI
    boundary reports it like any other failure (exit 1, and the error document
    under ``--json``) and no marker is written. Where the collections come
    from follows :data:`COLLECTIONS_SOURCE_ENV`; by default a Galaxy failure
    falls back to the pinned GitHub list.

    Uses a SHA-256 hash of the requirements file stored in REMO_HOME as a
    marker so the install only runs once (or again when requirements change).
    Collections are installed to Ansible's default user location
    (``~/.ansible/collections/``). With no arguments this is remo's own
    ``ansible/requirements.yml`` under the ``collections.lock`` marker that
    the Docker image seeds; a provider plugin's playbook directory gets its
    own marker (see :func:`run_playbook`).
    """
    if requirements_file is None:
        requirements_file = get_ansible_dir() / "requirements.yml"
    if not requirements_file.is_file():
        return

    remo_home = get_remo_home()
    marker_file = remo_home / marker_name

    current_hash = hashlib.sha256(requirements_file.read_bytes()).hexdigest()
    if marker_file.is_file() and marker_file.read_text().strip() == current_hash:
        return

    # The marker stays the hash of requirements.yml whichever source installs
    # it: both lists satisfy the same floors, so switching source alone does
    # not reinstall.
    source = _collections_source(requirements_file)
    install_args = collections_install_args(requirements_file)

    print_info("Installing Ansible collections (first run)...")

    result = _galaxy_install(install_args)
    if result.returncode != 0 and source == "auto":
        github_args = _github_args(requirements_file)
        galaxy_detail = _failure_detail(result)
        if github_args is None:
            pass  # nothing to fall back to: report Galaxy's own failure
        elif shutil.which("git") is None:
            raise AnsibleCollectionsError(
                f"Failed to install Ansible collections from {requirements_file}:\n"
                f"{galaxy_detail}\n"
                f"remo can install the same collections from GitHub instead, but that "
                f"needs git, which is not on PATH.",
                str(requirements_file),
            )
        else:
            print_warning(
                "Ansible Galaxy could not install the collections; installing the same "
                "collections from their GitHub repositories instead "
                f"(pinned in {GITHUB_REQUIREMENTS_NAME})."
            )
            result = _galaxy_install(github_args)
            if result.returncode != 0:
                raise AnsibleCollectionsError(
                    f"Failed to install Ansible collections from {requirements_file}.\n"
                    f"From Ansible Galaxy:\n{galaxy_detail}\n"
                    f"From GitHub ({GITHUB_REQUIREMENTS_NAME}):\n{_failure_detail(result)}",
                    str(requirements_file),
                )
    if result.returncode != 0:
        raise AnsibleCollectionsError(
            f"Failed to install Ansible collections from {requirements_file}:\n"
            f"{_failure_detail(result)}",
            str(requirements_file),
        )

    marker_file.write_text(current_hash)


def _filter_line(line: str, pending: list[str]) -> str | None:
    """Apply the awk-equivalent filter logic to a single output line.

    ``pending`` is a single-element list used as a mutable cell holding the
    currently buffered task name (or empty string for none).

    Returns the string to print, or ``None`` if the line should be suppressed.
    Side-effects: may update ``pending[0]``.
    """
    # PLAY [ ... ] ****  → print in blue, stripping trailing **
    if re.match(r"^PLAY \[", line):
        output_parts: list[str] = []
        if pending[0]:
            output_parts.append(f"\r  · {pending[0]}")
            pending[0] = ""
        cleaned = re.sub(r" \*{2,}$", "", line)
        # Color only on a terminal and never with NO_COLOR (spec 039 FR-003).
        if use_color(sys.stdout):
            cleaned = f"{BLUE}{cleaned}{NC}"
        output_parts.append(f"\r\n\r{cleaned}")
        return "\n".join(output_parts)

    # PLAY RECAP → flush pending, suppress line
    if re.match(r"^PLAY RECAP", line):
        if pending[0]:
            result = f"\r  · {pending[0]}"
            pending[0] = ""
            return result
        return None

    # TASK [ ... ] ****  → buffer the name
    if re.match(r"^TASK \[", line):
        task = line
        task = re.sub(r"^TASK \[", "", task)
        task = re.sub(r"\] \*{2,}$", "", task)
        task = re.sub(r"^[a-zA-Z_]+ : ", "", task)
        if re.match(r"^Display ", task):
            pending[0] = ""
        else:
            pending[0] = task
        return None

    # skipping: → discard pending task (task was skipped)
    if re.match(r"^skipping:", line):
        pending[0] = ""
        return None

    # Execution lines → flush pending task name if buffered
    if re.match(
        r"^ok:|^changed:|^fatal:|^failed:|^included:|^RUNNING HANDLER|^FAILED - RETRYING:",
        line,
    ):
        if pending[0]:
            result = f"\r  · {pending[0]}"
            pending[0] = ""
            return result
        return None

    # All other lines are suppressed in filtered mode
    return None


def build_configure_extra_vars(
    tools_only: tuple[str, ...], tools_skip: tuple[str, ...]
) -> list[str]:
    """Timezone + tool-selection + version-pin extra-vars shared by every
    create/configure playbook invocation (FR-015; replaces 8 inline copies).
    """
    from remo_cli.core.ssh import detect_timezone  # noqa: PLC0415
    from remo_cli.core.validation import build_tool_args  # noqa: PLC0415
    from remo_cli.core.version import get_current_version  # noqa: PLC0415

    extra_vars: list[str] = []

    tz = detect_timezone()
    if tz:
        extra_vars.extend(["-e", f"timezone={tz}"])

    extra_vars.extend(build_tool_args(tools_only, tools_skip))

    current = get_current_version()
    if current != "unknown":
        extra_vars.extend(["-e", f"remo_version={current}"])

    return extra_vars


def run_resize_playbook(
    playbook: str,
    extra_vars: list[str],
    verbose: bool = False,
    playbook_dir: Path | None = None,
) -> None:
    """Run a resize playbook; raise on failure (FR-016; replaces the
    Incus/Proxmox private ``_run_resize_playbook`` copies)."""
    from remo_cli.core.errors import OperationFailedError  # noqa: PLC0415

    rc = run_playbook(playbook, extra_vars, verbose=verbose, playbook_dir=playbook_dir)
    if rc != 0:
        raise OperationFailedError(f"Resize failed (playbook rc={rc}).")


def run_playbook(
    playbook: str,
    extra_vars: list[str] | None = None,
    inventory: str | None = None,
    verbose: bool = False,
    playbook_dir: Path | None = None,
) -> int:
    """Run an Ansible playbook.

    Parameters
    ----------
    playbook:
        Name of the playbook file, relative to *playbook_dir* (default: remo's
        own ansible/ directory).
    extra_vars:
        Additional arguments to pass verbatim to ansible-playbook (e.g.
        ``["-e", "key=value", "-e", "other=val"]``).
    inventory:
        If provided, ``-i <inventory>`` is appended to the command.
    verbose:
        When ``True`` (or when the ``REMO_VERBOSE`` env var is ``"1"``),
        ansible-playbook output passes through directly rather than being
        filtered.
    playbook_dir:
        A provider plugin's own playbook directory (docs/provider-plugins.md).
        Its ``requirements.yml``, if any, is installed under its own marker.
        The run still happens from remo's ansible/ directory, so remo's
        ``ansible.cfg`` and shared roles apply; roles next to the plugin's
        playbook are found by Ansible itself. Relative paths in the plugin's
        playbooks do NOT resolve against remo's tree, so the play receives
        ``remo_core_ansible_dir`` to reach remo's shared ``tasks/`` and its
        ``group_vars/all.yml`` defaults (via ``vars_files``).

    Returns
    -------
    int
        The exit code of ansible-playbook (0 on success).
    """
    _ensure_collections()
    if playbook_dir is not None:
        _ensure_collections(playbook_dir / "requirements.yml", _plugin_marker_name(playbook_dir))

    ansible_dir = get_ansible_dir()
    ansible_cmd = _find_co_installed("ansible-playbook")

    cmd: list[str] = [ansible_cmd, playbook]
    if playbook_dir is not None:
        cmd = [
            ansible_cmd,
            str(playbook_dir / playbook),
            # JSON form: a path containing spaces would split a key=value pair.
            "-e",
            json.dumps({"remo_core_ansible_dir": str(ansible_dir)}),
        ]
    if extra_vars:
        cmd.extend(extra_vars)
    if inventory is not None:
        cmd.extend(["-i", inventory])

    use_verbose = verbose or is_verbose()

    if use_verbose:
        result = subprocess.run(cmd, cwd=str(ansible_dir))
        return result.returncode

    # --- Filtered mode ---
    log_fd, log_path = tempfile.mkstemp(prefix="remo-playbook.")
    os.close(log_fd)

    proc: subprocess.Popen[bytes] | None = None

    def _cleanup() -> None:
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            os.unlink(log_path)
        except OSError:
            pass

    def _signal_handler(signum: int, frame: object) -> None:  # noqa: ARG001
        _cleanup()
        # A typed error, not sys.exit(130): a --json caller still gets its
        # error document (the exit status is unchanged: 130).
        raise OperationInterruptedError(
            f"Interrupted: the {playbook} play was stopped before it finished."
        )

    previous_handlers = (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM))
    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    env = os.environ.copy()
    env["ANSIBLE_NOCOLOR"] = "1"

    try:
        with open(log_path, "wb") as log_file_handle:
            proc = subprocess.Popen(
                cmd,
                cwd=str(ansible_dir),
                stdout=log_file_handle,
                stderr=subprocess.STDOUT,
                env=env,
            )

        # Incrementally read new lines from the log file and feed through filter
        pending: list[str] = [""]
        lines_read = 0

        while True:
            still_running = proc.poll() is None

            # Read any new lines from the log
            with open(log_path, "r", errors="replace") as lf:
                all_lines = lf.readlines()

            total_lines = len(all_lines)
            if total_lines > lines_read:
                new_lines = all_lines[lines_read:total_lines]
                lines_read = total_lines
                for raw_line in new_lines:
                    text = raw_line.rstrip("\n").rstrip("\r")
                    output = _filter_line(text, pending)
                    if output is not None:
                        sys.stdout.write(output + "\n")
                        sys.stdout.flush()

            if not still_running:
                break

            time.sleep(0.5)

        # Final flush: read any lines appended after poll() returned
        time.sleep(0.2)
        with open(log_path, "r", errors="replace") as lf:
            all_lines = lf.readlines()
        total_lines = len(all_lines)
        if total_lines > lines_read:
            new_lines = all_lines[lines_read:total_lines]
            for raw_line in new_lines:
                text = raw_line.rstrip("\n").rstrip("\r")
                output = _filter_line(text, pending)
                if output is not None:
                    sys.stdout.write(output + "\n")
                    sys.stdout.flush()
        # Flush any remaining pending task at end
        if pending[0]:
            sys.stdout.write(f"\r  · {pending[0]}\n")
            sys.stdout.flush()
            pending[0] = ""

        rc = proc.wait()

        if rc != 0:
            print("")
            print_error("Playbook failed. Full output:")
            print("─────────────────────────────────────────────────")
            with open(log_path, "r", errors="replace") as lf:
                sys.stdout.write(lf.read())
            print("─────────────────────────────────────────────────")
            os.unlink(log_path)
            return rc

        os.unlink(log_path)
        return rc

    except Exception:
        _cleanup()
        raise
    finally:
        # Whatever ran before the play handles the next Ctrl-C again (Python's
        # KeyboardInterrupt, normally), not this play's finished cleanup.
        signal.signal(signal.SIGINT, previous_handlers[0])
        signal.signal(signal.SIGTERM, previous_handlers[1])
