"""Business logic for ``remo local`` — this machine as a remo host (spec 029).

No Click, no ``sys.exit``: failures raise the ``core/errors.py`` taxonomy and
the CLI layer's one boundary maps them to exit codes.

Setup reuses the very Ansible tasks that provision a remote host's scripts
(``ansible/local_setup.yml`` -> ``roles/user_setup/tasks/host_scripts.yml``),
run with a local connection and no privilege escalation. It creates no users
and never edits a shell rc file (FR-012). Prerequisites are *detected*; the
ones the machine's own package manager carries are *offered*, and installed
only after an explicit yes or ``--yes`` (spec 043, :func:`offer_install`; the
catalog is ``providers/local_packages.py``).
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from remo_cli.core import registry
from remo_cli.core.ansible_runner import run_playbook
from remo_cli.core.config import DEFAULT_LOCAL_HOST_NAME, LOCAL_HOST_TYPE
from remo_cli.core.errors import (
    MissingDependencyError,
    OperationFailedError,
    PreconditionError,
    PrerequisiteInstallError,
    UserAbortedError,
)
from remo_cli.core.host_access import (
    local_bin_dir,
    local_container_tools_dir,
    local_env_path,
    local_state_dir,
)
from remo_cli.core.known_hosts import find_remo_host_by_name, get_known_hosts
from remo_cli.core.output import confirm, print_hint, print_info, print_success, print_warning
from remo_cli.core.version import get_current_version
from remo_cli.models.host import KnownHost
from remo_cli.providers import local_packages as packages
from remo_cli.providers import projects

Status = Literal["present", "missing", "not_running"]

#: Where ``/etc/os-release`` lives; a module attribute so tests can point it
#: at a fixture for the per-distro install hints.
OS_RELEASE_PATH = Path("/etc/os-release")

DOCKER_INFO_TIMEOUT_S = 10
BASH_PROBE_TIMEOUT_S = 5
MIN_BASH_MAJOR = 4

#: remo's tmux configuration and the terminal features it relies on need 3.4 (spec 033, FR-062).
MIN_TMUX = (3, 4)
TMUX_PROBE_TIMEOUT_S = 5
#: The browser editor's door runs on Caddy 2.11 or later (spec 032, FR-062). On a
#: local machine it is an optional prerequisite, offered like the rest (spec 043).
MIN_CADDY = (2, 11)
CADDY_PROBE_TIMEOUT_S = 5
ENGINE_START_HINT = "start Docker Desktop / OrbStack / `colima start` / `systemctl start docker`"

#: ``runner(argv, stdout_to_stderr) -> exit status``; the default runs the
#: command in the foreground. Tests inject a fake so no package manager runs.
InstallRunner = Callable[[list[str], bool], int]

Action = Literal["none", "installed", "offered", "declined", "failed", "still_missing", "advice"]
Outcome = Literal["none", "installed", "declined", "not_asked", "failed"]


@dataclass(frozen=True)
class Prerequisite:
    name: str
    required: bool
    status: Status
    detail: str
    install_hint: str
    #: Catalog key (``providers/local_packages.CATALOG``).
    key: str = ""
    #: Set only when missing and the detected package manager offers it (spec 043).
    package: str | None = None
    #: Present but too old, and Homebrew itself installed it: offered as
    #: ``brew upgrade`` (``brew install`` leaves an outdated formula alone).
    upgrade: bool = False


@dataclass(frozen=True)
class SetupResult:
    name: str
    changed: bool


# ---------------------------------------------------------------------------
# Prerequisite detection
# ---------------------------------------------------------------------------


def _os_release() -> dict[str, str]:
    try:
        return packages.parse_os_release(OS_RELEASE_PATH.read_text(encoding="utf-8"))
    except OSError:
        return {}


def _platform() -> tuple[str, dict[str, str]]:
    system = platform.system()
    return system, (_os_release() if system == "Linux" else {})


def current_manager() -> packages.Manager | None:
    """The one package manager remo may run on this machine (spec 043 FR-002)."""
    system, os_release = _platform()
    return packages.detect_manager(system, os_release)


def _missing(name: str, key: str, required: bool, detail: str) -> Prerequisite:
    """A missing row with its hint and, when the detected manager carries it, its package."""
    system, os_release = _platform()
    detected = packages.detect_manager(system, os_release)
    named = packages.hint_manager(system, os_release, detected)
    # The hint is the command remo would run for this one tool: without
    # ``sudo`` when remo already runs as root, like the batch (FR-005).
    hint = packages.hint_for(key, system, os_release, named, root=packages.is_root())
    package = packages.package_for(key, detected, os_release)
    return Prerequisite(name, required, "missing", detail, hint, key=key, package=package)


def _too_old(name: str, key: str, required: bool, detail: str) -> Prerequisite:
    """A tool that is installed but too old: a missing row, offered as
    ``brew upgrade`` when Homebrew is the package manager and installed it
    (spec 043 T022). apt, dnf and pacman keep their ``install`` command, which
    already upgrades an installed package."""
    row = _missing(name, key, required, detail)
    if row.package is None or current_manager() != "brew":
        return row
    if not packages.brew_installed(row.package):
        return row
    hint = packages.display(packages.upgrade_argv("brew", [row.package]))
    return replace(row, install_hint=hint, upgrade=True)


def _bash_candidates() -> list[str]:
    candidates: list[str] = []
    prefix = os.environ.get("HOMEBREW_PREFIX")
    if prefix:
        candidates.append(f"{prefix}/bin/bash")
    candidates += ["/opt/homebrew/bin/bash", "/usr/local/bin/bash"]
    path_hit = shutil.which("bash")
    if path_hit:
        candidates.append(path_hit)
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if directory:
            candidates.append(os.path.join(directory, "bash"))
    seen: set[str] = set()
    ordered: list[str] = []
    for candidate in candidates:
        if candidate not in seen:
            seen.add(candidate)
            ordered.append(candidate)
    return ordered


def _probe_bash(path: str) -> tuple[int, str] | None:
    """``(major, full version)`` of the bash at *path*, or ``None`` if it is not one."""
    if not (os.path.isfile(path) and os.access(path, os.X_OK)):
        return None
    try:
        out = subprocess.run(
            [path, "-c", 'printf "%s %s" "${BASH_VERSINFO[0]}" "${BASH_VERSION%%[^0-9.]*}"'],
            capture_output=True,
            text=True,
            timeout=BASH_PROBE_TIMEOUT_S,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    major, _, version = out.stdout.strip().partition(" ")
    if out.returncode != 0 or not major.isdigit():
        return None
    return int(major), version


def find_bash() -> tuple[str, str] | None:
    """The first bash >= 4 among the candidates: ``(path, version)``."""
    for candidate in _bash_candidates():
        probed = _probe_bash(candidate)
        if probed is not None and probed[0] >= MIN_BASH_MAJOR:
            return candidate, probed[1]
    return None


def _which_prereq(tool: str, *, required: bool) -> Prerequisite:
    found = shutil.which(tool)
    if found:
        return Prerequisite(tool, required, "present", found, "", key=tool)
    return _missing(tool, tool, required, "not found on PATH")


def tmux_version(path: str) -> tuple[int, int] | None:
    """``(major, minor)`` of the tmux at *path* (``tmux 3.4``, ``tmux next-3.5``,
    ``tmux 3.3a``), or ``None`` when it is not a tmux or does not answer."""
    try:
        out = subprocess.run(
            [path, "-V"], capture_output=True, text=True, timeout=TMUX_PROBE_TIMEOUT_S
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.match(r"tmux\s+[^0-9]*(\d+)\.(\d+)", out.stdout.strip())
    if out.returncode != 0 or match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def detect_tmux() -> tuple[str, str] | None:
    """``(path, version)`` of the tmux on PATH when it is 3.4 or later."""
    found = shutil.which("tmux")
    if not found:
        return None
    version = tmux_version(found)
    if version is None or version < MIN_TMUX:
        return None
    return found, f"{version[0]}.{version[1]}"


def _tmux_prereq() -> Prerequisite:
    """tmux >= 3.4 for projects without a dev container (spec 033, FR-062).

    Offered through the package manager unless its package is known to be too
    old (spec 043). Dev containers get remo's own build, so this is only the
    host-side tmux."""
    name = "tmux >= 3.4"
    found = shutil.which("tmux")
    if not found:
        return _missing(name, "tmux", True, "not found on PATH")
    version = tmux_version(found)
    if version is None:
        return _missing(name, "tmux", True, f"{found} did not report a version")
    if version < MIN_TMUX:
        older = (
            f"{found} is tmux {version[0]}.{version[1]}; 3.4 or later is needed "
            "(Debian 12 and Ubuntu 22.04 ship older: install a newer build)"
        )
        return _too_old(name, "tmux", True, older)
    return Prerequisite(
        name, True, "present", f"{found} ({version[0]}.{version[1]})", "", key="tmux"
    )


def caddy_version(path: str) -> tuple[int, int] | None:
    """``(major, minor)`` of the Caddy at *path* (``v2.11.9 h1:...``), or ``None``
    when it is not a Caddy or does not answer."""
    try:
        out = subprocess.run(
            [path, "version"], capture_output=True, text=True, timeout=CADDY_PROBE_TIMEOUT_S
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.match(r"v?(\d+)\.(\d+)", out.stdout.strip())
    if out.returncode != 0 or match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def detect_caddy() -> tuple[str, str] | None:
    """``(path, version)`` of the Caddy on PATH when it is 2.11 or later."""
    found = shutil.which("caddy")
    if not found:
        return None
    version = caddy_version(found)
    if version is None or version < MIN_CADDY:
        return None
    return found, f"{version[0]}.{version[1]}"


def _caddy_prereq() -> Prerequisite:
    """Caddy >= 2.11 for the browser editor (spec 032, FR-062): optional and
    offered like the rest (spec 043); without it ``remo ide`` is unavailable on
    this machine."""
    name = "caddy >= 2.11"
    found = shutil.which("caddy")
    if not found:
        return _missing(name, "caddy", False, "not found on PATH")
    version = caddy_version(found)
    if version is None:
        return _missing(name, "caddy", False, f"{found} did not report a version")
    if version < MIN_CADDY:
        older = f"{found} is caddy {version[0]}.{version[1]}; 2.11 or later is needed"
        return _too_old(name, "caddy", False, older)
    return Prerequisite(
        name, False, "present", f"{found} ({version[0]}.{version[1]})", "", key="caddy"
    )


def detect_devcontainer_runtime() -> tuple[str, str] | None:
    """``(runtime, path)`` with the same precedence as
    ``ansible/tasks/resolve_devcontainer_runtime.yml``: deacon, then the
    reference ``devcontainer`` CLI."""
    for runtime in ("deacon", "devcontainer"):
        found = shutil.which(runtime)
        if found:
            return runtime, found
    return None


def _container_engine() -> Prerequisite:
    name = "container engine"
    docker = shutil.which("docker")
    if not docker:
        # Advice only, on every platform: remo never installs a container engine.
        return _missing(name, "engine", True, "docker not found on PATH")
    try:
        info = subprocess.run(
            [docker, "info"],
            capture_output=True,
            timeout=DOCKER_INFO_TIMEOUT_S,
        )
        running = info.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        running = False
    if running:
        return Prerequisite(name, True, "present", f"docker ({docker})", "", key="engine")
    return Prerequisite(
        name,
        True,
        "not_running",
        f"installed (docker) but not running — {ENGINE_START_HINT}",
        "",
        key="engine",
    )


def check_prerequisites() -> list[Prerequisite]:
    """Detect what local setup needs; read-only and PATH-driven. Installing is
    :func:`offer_install`'s job, and only with consent (spec 043)."""
    results: list[Prerequisite] = []

    bash = find_bash()
    if bash:
        results.append(
            Prerequisite("bash >= 4", True, "present", f"{bash[0]} ({bash[1]})", "", key="bash")
        )
    else:
        results.append(_missing("bash >= 4", "bash", True, "no bash >= 4 found (macOS ships 3.2)"))

    results.append(_which_prereq("git", required=True))
    results.append(_tmux_prereq())
    results.append(_which_prereq("fzf", required=True))

    runtime = detect_devcontainer_runtime()
    if runtime:
        results.append(
            Prerequisite(
                "devcontainer runtime",
                True,
                "present",
                f"{runtime[0]} ({runtime[1]})",
                "",
                key="devcontainer",
            )
        )
    else:
        results.append(
            _missing(
                "devcontainer runtime",
                "devcontainer",
                True,
                "neither deacon nor devcontainer on PATH",
            )
        )

    results.append(_container_engine())
    results.append(_which_prereq("gh", required=False))
    results.append(_caddy_prereq())
    return results


def missing_required(results: list[Prerequisite]) -> list[Prerequisite]:
    return [r for r in results if r.required and r.status == "missing"]


def render_prerequisites(results: list[Prerequisite]) -> str:
    """The ``remo local check`` table (contracts/cli-local.md)."""
    rows = []
    for r in results:
        label = r.name if r.required else f"{r.name} (optional)"
        status = r.status.replace("_", " ")
        detail = r.install_hint if r.status == "missing" and r.install_hint else r.detail
        rows.append((label, status, detail))
    w1 = max(len("TOOL"), *(len(r[0]) for r in rows))
    w2 = max(len("STATUS"), *(len(r[1]) for r in rows))
    lines = [f"{'TOOL':<{w1}}  {'STATUS':<{w2}}  DETAIL / INSTALL"]
    lines += [f"{a:<{w1}}  {b:<{w2}}  {c}" for a, b, c in rows]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Offering to install what is missing (spec 043)
# ---------------------------------------------------------------------------


#: Actions of a row that was part of the offered batch.
_OFFERED_ACTIONS = frozenset({"installed", "offered", "declined", "failed", "still_missing"})


@dataclass
class InstallReport:
    """What the install offer did in this run (contracts/cli-local.md, JSON)."""

    manager: str | None
    command: list[str] | None
    asked: bool
    outcome: Outcome
    exit_status: int | None
    #: The detection the offer started from, and the final one (re-detected
    #: after a successful install, else the same list).
    before: list[Prerequisite]
    results: list[Prerequisite]
    actions: dict[str, Action]
    #: Every command offered, in the order they run: the install batch, then
    #: (Homebrew only) ``brew upgrade`` for outdated formulae it installed.
    #: ``command`` is the first, or on failure the one that failed; the JSON
    #: document keeps its one ``command`` and each row's ``install_command``
    #: names the command that row is in.
    commands: list[list[str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        before = {r.name: r for r in self.before}
        rows: list[dict[str, object]] = []
        for r in self.results:
            first = before.get(r.name, r)
            action = self.actions.get(r.name, "none")
            offered = action in _OFFERED_ACTIONS
            needs_advice = action == "advice"
            rows.append(
                {
                    "name": r.name,
                    "required": r.required,
                    "status": r.status,
                    "detail": r.detail,
                    "action": action,
                    "install_command": first.install_hint if offered else None,
                    "advice": (first.install_hint or first.detail) if needs_advice else None,
                }
            )
        return {
            "package_manager": self.manager,
            "install": {
                "command": self.command,
                "asked": self.asked,
                "outcome": self.outcome,
                "exit_status": self.exit_status,
            },
            "prerequisites": rows,
        }


def _install_runner(argv: list[str], stdout_to_stderr: bool) -> int:
    return packages.run_install(argv, stdout_to_stderr=stdout_to_stderr)


def _is_interactive() -> bool:
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def _actions(
    results: list[Prerequisite], offered_names: set[str], offered_action: Action
) -> dict[str, Action]:
    actions: dict[str, Action] = {}
    for r in results:
        if r.status == "present":
            actions[r.name] = "none"
        elif r.name in offered_names:
            actions[r.name] = offered_action
        else:
            actions[r.name] = "advice"
    return actions


def offer_install(
    results: list[Prerequisite],
    *,
    verb: str,
    install_yes: bool = False,
    interactive: bool | None = None,
    json_output: bool = False,
    runner: InstallRunner | None = None,
    recheck: Callable[[], list[Prerequisite]] | None = None,
) -> InstallReport:
    """Offer the missing prerequisites the package manager carries, as one batch.

    The only place remo installs anything on a local host (spec 043). It runs
    the command only on an explicit yes at the prompt or *install_yes*
    (``--yes``); with *json_output* or without a terminal it prints the command
    and changes nothing. The command is an argument list run in the foreground,
    so a ``sudo`` prompt is the person's own. After a successful run it detects
    again (*recheck*). Never raises for a failed run (the report says
    ``failed``; :func:`require_prerequisites` raises); an interrupted run
    raises :class:`UserAbortedError`.
    """
    manager = current_manager()
    offered = [r for r in results if r.status == "missing" and r.package]
    if manager is None or not offered:
        if manager is None and any(r.status == "missing" for r in results):
            system, _ = _platform()
            if system == "Darwin":
                print_hint(
                    "remo can install these for you once Homebrew is installed: "
                    f"{packages.HOMEBREW_URL}"
                )
        return InstallReport(
            manager,
            None,
            False,
            "none",
            None,
            results,
            results,
            _actions(results, set(), "offered"),
        )

    names = {r.name for r in offered}
    to_install = [r for r in offered if not r.upgrade]
    to_upgrade = [r for r in offered if r.upgrade]
    label = packages.MANAGERS[manager].label
    commands: list[list[str]] = []
    if to_install:
        commands.append(
            packages.install_argv(
                manager,
                [r.package for r in to_install if r.package],
                assume_yes=install_yes,
                root=packages.is_root(),
            )
        )
        print_info(f"remo can install {', '.join(r.name for r in to_install)} with {label}:")
        print_info(f"    {packages.display(commands[-1])}")
    if to_upgrade:
        commands.append(
            packages.upgrade_argv(manager, [r.package for r in to_upgrade if r.package])
        )
        print_info(
            f"remo can upgrade {', '.join(r.name for r in to_upgrade)} with {label} "
            "(installed but too old):"
        )
        print_info(f"    {packages.display(commands[-1])}")
    argv = commands[0]
    by_hand = [r for r in results if r.status == "missing" and r.name not in names]
    for r in by_hand:
        print_info(f"Install by hand: {r.name} — {r.install_hint or r.detail}")

    def report(outcome: Outcome, asked: bool, action: Action) -> InstallReport:
        return InstallReport(
            manager,
            argv,
            asked,
            outcome,
            None,
            results,
            results,
            _actions(results, names, action),
            commands,
        )

    asked = False
    if not install_yes:
        if json_output:
            print_warning("Nothing was installed: --json never asks. Re-run with --yes to install.")
            return report("not_asked", False, "offered")
        if interactive is None:
            interactive = _is_interactive()
        if not interactive:
            print_warning(
                "No terminal to ask on: nothing was installed. Run the command above "
                "yourself, or re-run with --yes."
            )
            return report("not_asked", False, "offered")
        asked = True
        if not confirm("Install these now?", default=False, yes_flag="--yes"):
            print_warning("Nothing was installed.")
            return report("declined", True, "declined")

    run = runner or _install_runner
    status = 0
    for argv in commands:
        try:
            status = run(argv, json_output)
        except KeyboardInterrupt as e:
            raise UserAbortedError(
                f"The install was interrupted: {packages.display(argv)}."
                + (" Nothing was registered." if verb == "setup" else "")
                + f" Re-run: remo local {verb}"
            ) from e
        if status != 0:
            failed = report("failed", asked, "failed")
            failed.command = argv
            failed.exit_status = status
            return failed

    print_info("Checking again...")
    again = (recheck or check_prerequisites)()
    by_name = {r.name: r for r in again}
    actions = _actions(again, set(), "offered")
    for name in names:
        actions[name] = (
            "installed"
            if by_name.get(name) and by_name[name].status == "present"
            else "still_missing"
        )
    return InstallReport(
        manager, commands[0], asked, "installed", status, results, again, actions, commands
    )


def require_prerequisites(report: InstallReport, verb: str) -> None:
    """Raise for what stops *verb*: a failed install, then (setup) a required
    tool still missing — exit 3 when the person declined the offer (spec 043
    FR-031), else today's :class:`PreconditionError`."""
    if report.outcome == "failed" and report.command is not None:
        status = report.exit_status if report.exit_status is not None else 1
        stopped = " Nothing was registered." if verb == "setup" else ""
        raise PrerequisiteInstallError(
            f"The install command failed (exit status {status}): "
            f"{packages.display(report.command)}.{stopped} See the package manager's output "
            f"above, then re-run: remo local {verb}",
            report.command,
            status,
        )
    if verb != "setup":
        return
    absent = missing_required(report.results)
    if not absent:
        return
    names = ", ".join(r.name for r in absent)
    if report.outcome == "declined":
        raise UserAbortedError(
            f"Nothing was installed, and required tools are missing: {names}. Install them "
            "(see the table above), then re-run: remo local setup"
        )
    raise PreconditionError(
        f"required tools are missing: {names}. Install them (see the table above), then "
        "re-run: remo local setup"
    )


def ensure_prerequisites(
    *,
    verb: str,
    install_yes: bool = False,
    interactive: bool | None = None,
    json_output: bool = False,
    runner: InstallRunner | None = None,
    show_table: bool = False,
) -> InstallReport:
    """Detect, show, offer, and (after an install) detect again.

    *show_table* (``check``) always prints the table, and prints it again after
    an install. Without it (``setup``) the table is printed only when there is
    something to offer or a required tool is missing, as before spec 043.
    """
    results = check_prerequisites()
    offerable = any(r.status == "missing" and r.package for r in results)
    shown = show_table or offerable or bool(missing_required(results))
    if shown:
        print(render_prerequisites(results))
    report = offer_install(
        results,
        verb=verb,
        install_yes=install_yes,
        interactive=interactive,
        json_output=json_output,
        runner=runner,
    )
    if report.outcome == "installed" and (show_table or missing_required(report.results)):
        print()
        print(render_prerequisites(report.results))
    return report


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


def get_local_host() -> KnownHost | None:
    """The one ``local`` registry entry, if setup has registered it."""
    return next((h for h in get_known_hosts() if h.type == LOCAL_HOST_TYPE), None)


def _require_local_host() -> KnownHost:
    host = get_local_host()
    if host is None:
        raise PreconditionError(
            "remo local setup has not completed on this machine — run: remo local setup"
        )
    return host


def _normalize_projects_dir(value: str) -> str:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    path = Path(os.path.normpath(path))
    if not path.is_dir():
        raise PreconditionError(f"--projects-dir {value!r}: {path} is not a directory")
    return str(path)


#: The ``local.env`` key ``ansible/local_setup.yml`` records the projects folder under.
PROJECTS_DIR_KEY = "REMO_PROJECTS_DIR"


def persisted_projects_dir() -> str:
    """The projects folder the host scripts were last installed with, or ``""``.

    ``remo remove local`` deregisters the host but keeps the scripts and
    ``local.env`` (#281), so this is what lets a later ``remo local setup``
    without ``--projects-dir`` restore the folder. The value is the rest of the
    line, verbatim: the file is never sourced by a shell, so a path with spaces
    needs no quoting.
    """
    try:
        text = local_env_path().read_text(encoding="utf-8")
    except OSError:
        return ""
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() == PROJECTS_DIR_KEY:
            return value
    return ""


def _default_projects_dir(existing: KnownHost | None) -> str:
    """``--projects-dir`` not given: the registered value, else the persisted one."""
    if existing is not None:
        return existing.projects_dir
    persisted = persisted_projects_dir()
    if not persisted:
        return ""
    if not Path(persisted).is_dir():
        print_warning(
            f"The previous projects folder {persisted} no longer exists; continuing "
            "without one. Set one with: remo local setup --projects-dir DIR"
        )
        return ""
    print_info(f'Restoring the projects folder {persisted} (clear it with: --projects-dir "")')
    return persisted


def _register(name: str, projects_dir: str) -> bool:
    """Create or update the single local entry. Returns whether it changed."""
    desired = KnownHost(
        type=LOCAL_HOST_TYPE,
        name=name,
        host="localhost",
        user=getpass.getuser(),
        access_mode="direct",
        region=projects_dir,
    )
    current = get_local_host()
    if current == desired:
        return False

    def _mutate(hosts: list[KnownHost]) -> list[KnownHost]:
        # Replace the FIRST local entry (the one get_local_host() returns); a
        # hand-edited extra one is preserved, never silently deleted
        # (contracts/registry-local-entry.md).
        out: list[KnownHost] = []
        replaced = False
        for h in hosts:
            if h.type == LOCAL_HOST_TYPE and not replaced:
                out.append(desired)
                replaced = True
            else:
                out.append(h)
        if not replaced:
            out.append(desired)
        return out

    registry.mutate_registry(_mutate)
    return True


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------


def _state_signature() -> str:
    """A digest of everything local setup installs, to report a no-op run."""
    digest = hashlib.sha256()
    bin_dir = local_bin_dir()
    paths: list[Path] = []
    if bin_dir.is_dir():
        paths += sorted(
            p
            for p in bin_dir.iterdir()
            if p.is_file()
            and (
                p.name.startswith("remo-")
                or p.name in ("project-menu", "project-launch", "devshell")
            )
        )
    # The container tools (tmux.conf, remo-term, ...): a run that rewrites
    # only these is still a change (#421).
    tools_dir = local_container_tools_dir()
    if tools_dir.is_dir():
        paths += sorted(p for p in tools_dir.rglob("*") if p.is_file() and not p.is_symlink())
    paths += [
        local_env_path(),
        local_state_dir() / "host-info",
        Path.home() / ".remo-version",
    ]
    for path in paths:
        digest.update(str(path).encode())
        try:
            digest.update(path.read_bytes())
        except OSError:
            digest.update(b"<absent>")
    return digest.hexdigest()


def _tool_path_dirs(runtime: tuple[str, str] | None) -> str:
    """Colon-joined directories the host scripts need on PATH under ``ssh host <cmd>``.

    The directories of the detected tmux, fzf, git, devcontainer runtime and
    container-engine CLI, plus the usual Homebrew prefixes when present. A
    non-interactive ssh shell on macOS starts with a bare system PATH
    (spec 030 FR-008a); ``remo-lib.sh`` re-adds these. De-duplicated, in order.
    """
    found = [shutil.which(tool) for tool in ("tmux", "fzf", "git", "docker")]
    if runtime:
        found.append(runtime[1])
    dirs = [os.path.dirname(p) for p in found if p]
    dirs += [d for d in ("/opt/homebrew/bin", "/usr/local/bin") if os.path.isdir(d)]
    ordered: list[str] = []
    for d in dirs:
        if d and d not in ordered:
            ordered.append(d)
    return ":".join(ordered)


#: Marks that the "remo no longer uses Zellij here" note has been shown.
ZELLIJ_NOTE_MARKER = "zellij-note-shown"


def _note_switch_to_tmux() -> None:
    """Say whether this machine now runs tmux or still waits for Zellij sessions.

    The play defers the switch while a Zellij session of one of this machine's
    projects is live (spec 033, FR-080) and says so itself; this is the one line
    that tells the person what state they are in afterwards. A person's own
    Zellij sessions never defer anything.
    """
    try:
        text = (local_state_dir() / "host-info").read_text(encoding="utf-8")
    except OSError:
        text = ""
    if "multiplexer=tmux" in text.splitlines():
        # Said once per machine: it is news the first time and noise on every
        # later run, while the zellij binary stays installed.
        marker = local_state_dir() / ZELLIJ_NOTE_MARKER
        if shutil.which("zellij") and not marker.exists():
            print_info(
                "remo no longer uses Zellij here. Your own Zellij sessions are untouched, "
                "and the zellij binary is left in place (remove it when you like)."
            )
            try:
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text("1\n", encoding="utf-8")
            except OSError:
                pass  # worst case the note is said again next run
        return
    print_warning(
        "The switch to tmux is pending: live Zellij sessions of your projects must be "
        "ended first (zellij kill-session NAME), then re-run: remo local setup"
    )


def setup(
    *,
    name: str | None = None,
    projects_dir: str | None = None,
    assume_yes: bool = False,
    verbose: bool = False,
    ssh_resume: bool | None = None,
    install_yes: bool = False,
    interactive: bool | None = None,
    json_output: bool = False,
    runner: InstallRunner | None = None,
    on_report: Callable[[InstallReport], None] | None = None,
) -> SetupResult:
    """Install the host scripts for this machine and register the local host.

    *projects_dir*: ``None`` keeps the registered value (or, with no local
    entry, the folder the scripts were last installed with — see
    :func:`persisted_projects_dir`), ``""`` clears it, any other value sets it.
    *assume_yes* is consent for the ``--allow-ssh-resume`` opt-in only.
    *install_yes* is consent to install missing prerequisites without asking
    (``--yes`` on the command line, spec 043); it is deliberately separate, so a
    caller whose yes was for something else (the automatic upgrade offered by
    ``remo shell``) grants no install. *json_output* never asks. *on_report*
    receives the prerequisite report as soon as it exists, even when setup then
    stops.
    """
    existing = get_local_host()
    effective_name = name or (existing.name if existing else DEFAULT_LOCAL_HOST_NAME)
    clash = find_remo_host_by_name(effective_name)
    if clash is not None and clash.type != LOCAL_HOST_TYPE:
        raise PreconditionError(
            f"'{effective_name}' is already registered (type: {clash.type}). "
            f"Choose a different name: remo local setup --name <name>"
        )
    if projects_dir == "":
        effective_projects: str | None = ""
    elif projects_dir is not None:
        effective_projects = _normalize_projects_dir(projects_dir)
    else:
        effective_projects = None  # resolved after the prerequisites (it may print)

    report = ensure_prerequisites(
        verb="setup",
        install_yes=install_yes,
        interactive=interactive,
        json_output=json_output,
        runner=runner,
    )
    if on_report is not None:
        on_report(report)
    require_prerequisites(report, "setup")
    results = report.results
    for r in results:
        if r.status == "not_running":
            print_warning(f"{r.name}: {r.detail}")
        elif r.status == "missing":
            if r.name.startswith("caddy"):
                print_warning(
                    f"{r.name}: {r.detail} — optional; without it `remo ide` is unavailable "
                    f"on this machine. {r.install_hint}"
                )
            else:
                print_warning(f"{r.name} not found — optional; {r.install_hint}")

    bash = find_bash()
    if bash is None:  # the required-tools gate above makes this unreachable
        raise PreconditionError("no bash >= 4 found. Install it, then re-run: remo local setup")

    if effective_projects is None:
        effective_projects = _default_projects_dir(existing)

    runtime = detect_devcontainer_runtime()
    before = _state_signature()

    # JSON form: a key=value pair splits at the first space, so a projects
    # folder (or interpreter) path containing one would be truncated.
    play_vars: dict[str, str] = {
        "ansible_python_interpreter": sys.executable,
        "remo_bash_path": bash[0],
        "remo_local_projects_dir": effective_projects,
        "remo_local_path": _tool_path_dirs(runtime),
    }
    host_tmux = detect_tmux()
    if host_tmux:
        play_vars["remo_local_tmux"] = host_tmux[0]
    host_caddy = detect_caddy()
    if host_caddy:
        play_vars["remo_local_caddy"] = host_caddy[0]
    if runtime:
        play_vars["devcontainer_runtime"] = runtime[0]
    version = get_current_version()
    if version != "unknown":
        play_vars["remo_version"] = version
    extra_vars = ["-e", json.dumps(play_vars)]

    print_info("Installing remo's host scripts for this machine...")
    previous_become = os.environ.get("ANSIBLE_BECOME")
    os.environ["ANSIBLE_BECOME"] = "False"  # ansible.cfg defaults become=True
    try:
        rc = run_playbook("local_setup.yml", extra_vars, verbose=verbose)
    except FileNotFoundError as e:
        raise MissingDependencyError(
            "ansible-playbook was not found; 'remo local setup' runs an Ansible "
            "play on this machine. Install it with: uv tool install --with ansible-core remo-cli"
        ) from e
    finally:
        if previous_become is None:
            os.environ.pop("ANSIBLE_BECOME", None)
        else:
            os.environ["ANSIBLE_BECOME"] = previous_become
    if rc != 0:
        raise OperationFailedError(
            f"Local setup failed (playbook rc={rc}). Re-run with -v for the full output."
        )

    scripts_changed = _state_signature() != before
    _note_switch_to_tmux()
    entry_changed = _register(effective_name, effective_projects)
    if ssh_resume is not None:
        if json_output:  # --json never asks, here either
            configure_ssh_resume(ssh_resume, assume_yes=assume_yes, interactive=False)
        else:
            configure_ssh_resume(ssh_resume, assume_yes=assume_yes)
    # A rename leaves no second entry behind: _register replaces the one.
    if scripts_changed or entry_changed:
        print_success(f"Local host '{effective_name}' is set up.")
        print_info(f"Open it with:  remo shell {effective_name}")
    else:
        print_success(f"Already up to date: local host '{effective_name}'.")
    return SetupResult(effective_name, scripts_changed or entry_changed)


# ---------------------------------------------------------------------------
# Resume over SSH: the one opt-in that needs sudo (spec 030, FR-014..018)
# ---------------------------------------------------------------------------

SSH_DROPIN_NAME = "remo-accept-env.conf"
SSH_DROPIN_CONTENT = "# Added by remo local setup --allow-ssh-resume\nAcceptEnv TZ REMO_TAB_KEY\n"
_SSHD_INCLUDE = re.compile(r"^\s*Include\s+.*sshd_config\.d/\*", re.IGNORECASE | re.MULTILINE)
SSHD_BINARY = "/usr/sbin/sshd"
#: Where sshd lives when it is neither at :data:`SSHD_BINARY` nor on ``PATH``
#: (``sudo``'s secure_path and a user's PATH rarely include an ``sbin``).
SSHD_FALLBACKS = ("/usr/local/sbin/sshd", "/opt/homebrew/sbin/sshd")

#: ``runner(argv) -> CompletedProcess``; the default shells out. Tests inject a
#: fake so no real sudo ever runs.
Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


def _default_runner(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True)


def _is_executable(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def find_sshd(
    *,
    which: Callable[[str], str | None] = shutil.which,
    is_executable: Callable[[str], bool] = _is_executable,
) -> str | None:
    """Return the sshd to validate with: :data:`SSHD_BINARY`, then ``PATH``,
    then :data:`SSHD_FALLBACKS`; ``None`` when there is none (issue #285)."""
    if is_executable(SSHD_BINARY):
        return SSHD_BINARY
    on_path = which("sshd")
    if on_path:
        return on_path
    return next((c for c in SSHD_FALLBACKS if is_executable(c)), None)


def _manual_ssh_resume_text(dropin: Path, enable: bool) -> str:
    if enable:
        return (
            f"To enable resume over SSH by hand, make {dropin} (as root) contain:\n"
            + "".join(f"    {line}\n" for line in SSH_DROPIN_CONTENT.splitlines())
            + "then reload the SSH server (Linux: systemctl reload ssh; macOS: nothing to do)."
        )
    return f"To disable it by hand, delete {dropin} (as root) and reload the SSH server."


def configure_ssh_resume(
    enable: bool,
    *,
    assume_yes: bool = False,
    runner: Runner | None = None,
    etc_root: Path = Path("/etc"),
    interactive: bool | None = None,
    locate_sshd: Callable[[], str | None] = find_sshd,
) -> None:
    """Add or remove the sshd ``AcceptEnv`` drop-in that lets ``remo resume`` work
    when this machine is reached over SSH (spec 030 R7).

    The only place local setup uses ``sudo``, and only here, behind the explicit
    ``--allow-ssh-resume`` / ``--no-allow-ssh-resume`` flag. Idempotent: a drop-in
    that is already in the wanted state asks for no privilege at all. Never
    raises for "cannot / will not change it" (unsupported config, no consent,
    non-interactive): it prints the manual steps and returns. Raises
    :class:`OperationFailedError` only when sshd rejects the new configuration,
    after restoring the previous file.
    """
    run = runner or _default_runner
    ssh_dir = etc_root / "ssh"
    config = ssh_dir / "sshd_config"
    dropin = ssh_dir / "sshd_config.d" / SSH_DROPIN_NAME

    try:
        config_text = config.read_text(encoding="utf-8")
    except OSError:
        config_text = ""
    if not _SSHD_INCLUDE.search(config_text):
        print_warning(
            f"Cannot manage the SSH server configuration automatically: {config} is "
            "unreadable or does not include sshd_config.d/*."
        )
        print_info(_manual_ssh_resume_text(dropin, enable))
        return

    # Without an sshd to run ``-t`` with, a change could not be validated or
    # reverted safely, so it is not made at all.
    sshd = locate_sshd()
    if sshd is None:
        print_warning(
            "Cannot manage the SSH server configuration automatically: no sshd found at "
            f"{SSHD_BINARY}, on PATH, or at {', '.join(SSHD_FALLBACKS)}."
        )
        print_info(_manual_ssh_resume_text(dropin, enable))
        return

    try:
        current: str | None = dropin.read_text(encoding="utf-8")
    except OSError:
        current = None

    if enable and current == SSH_DROPIN_CONTENT:
        print_info("Resume over SSH is already enabled.")
        return
    if not enable and current is None:
        print_info("Resume over SSH is already disabled.")
        return

    if interactive is None:
        interactive = sys.stdin.isatty()
    if not interactive and not assume_yes:
        print_warning("Not changing the SSH server configuration: this needs your consent.")
        print_info(_manual_ssh_resume_text(dropin, enable))
        return

    verb = "add" if enable else "remove"
    print_info(
        f"Resume over SSH will {verb} {dropin}"
        + (" containing `AcceptEnv TZ REMO_TAB_KEY`" if enable else "")
        + ". It needs sudo because the SSH server's configuration is system-wide."
    )
    if not assume_yes and not confirm(
        f"{verb.capitalize()} it now?", default=False, yes_flag="--yes"
    ):
        print_info("Left SSH configuration unchanged.")
        return

    def sudo(*argv: str) -> subprocess.CompletedProcess[str]:
        return run(["sudo", *argv])

    def install(text: str) -> None:
        with tempfile.TemporaryDirectory(prefix="remo-ssh-") as tmp:
            staged = Path(tmp) / SSH_DROPIN_NAME
            staged.write_text(text, encoding="utf-8")
            done = sudo("install", "-m", "0644", str(staged), str(dropin))
        if done.returncode != 0:
            raise OperationFailedError(
                f"could not write {dropin}: {(done.stderr or '').strip() or 'sudo failed'}"
            )

    def remove() -> None:
        done = sudo("rm", "-f", str(dropin))
        if done.returncode != 0:
            raise OperationFailedError(
                f"could not remove {dropin}: {(done.stderr or '').strip() or 'sudo failed'}"
            )

    def restore() -> None:
        if current is None:
            sudo("rm", "-f", str(dropin))
        else:
            install(current)

    if enable:
        install(SSH_DROPIN_CONTENT)
    else:
        remove()

    checked = sudo(sshd, "-t")
    if checked.returncode != 0:
        restore()
        raise OperationFailedError(
            "the SSH server rejected the new configuration; it was put back as it was. "
            f"sshd said: {(checked.stderr or checked.stdout or '').strip() or 'no message'}"
        )

    if platform.system() != "Darwin":
        # macOS starts sshd per connection and re-reads its config; Linux needs a reload.
        reloaded = sudo("systemctl", "reload", "ssh")
        if reloaded.returncode != 0:
            reloaded = sudo("systemctl", "reload", "sshd")
        if reloaded.returncode != 0:
            print_warning(
                "Could not reload the SSH server; it picks the change up on its next restart."
            )
    print_success(f"Resume over SSH is now {'enabled' if enable else 'disabled'}.")


# ---------------------------------------------------------------------------
# Project index (the host scripts own the file; we just call remo-host)
# ---------------------------------------------------------------------------


def add_project(path: str, name: str | None = None) -> dict:
    return projects.add_project(_require_local_host(), path, name)


def remove_project(name: str) -> dict:
    return projects.remove_project(_require_local_host(), name)


def list_projects() -> list[dict]:
    return projects.list_projects(_require_local_host())


def render_projects(project_rows: list[dict]) -> str:
    return projects.render_projects(project_rows, get_local_host())


def local_setup_state() -> str:
    """One line for ``remo local check``: is the local host set up?"""
    host = get_local_host()
    marker = Path.home() / ".remo-version"
    version = marker.read_text(encoding="utf-8").strip() if marker.is_file() else ""
    if host is None or not version or not local_env_path().is_file():
        return "Local host: not set up (run: remo local setup)"
    return f"Local host: {host.name} (setup complete, scripts {version})"


def local_host_summary() -> dict[str, object]:
    """``local_host`` of ``remo local check --json``: the same facts as :func:`local_setup_state`."""
    host = get_local_host()
    marker = Path.home() / ".remo-version"
    version = marker.read_text(encoding="utf-8").strip() if marker.is_file() else ""
    set_up = host is not None and bool(version) and local_env_path().is_file()
    return {
        "name": host.name if host is not None else None,
        "set_up": set_up,
        "scripts_version": version or None,
    }


__all__ = [
    "InstallReport",
    "Prerequisite",
    "SetupResult",
    "add_project",
    "check_prerequisites",
    "configure_ssh_resume",
    "current_manager",
    "detect_devcontainer_runtime",
    "ensure_prerequisites",
    "find_bash",
    "get_local_host",
    "list_projects",
    "local_host_summary",
    "local_setup_state",
    "missing_required",
    "offer_install",
    "persisted_projects_dir",
    "remove_project",
    "render_prerequisites",
    "render_projects",
    "require_prerequisites",
    "setup",
]
