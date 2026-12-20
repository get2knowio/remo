"""Business logic for ``remo local`` — this machine as a remo host (spec 029).

No Click, no ``sys.exit``: failures raise the ``core/errors.py`` taxonomy and
the CLI layer's one boundary maps them to exit codes.

Setup reuses the very Ansible tasks that provision a remote host's scripts
(``ansible/local_setup.yml`` -> ``roles/user_setup/tasks/host_scripts.yml``),
run with a local connection and no privilege escalation. It installs nothing
system-wide, creates no users and never edits a shell rc file (FR-012);
prerequisites are *detected*, never installed (FR-011).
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
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from remo_cli.core import registry
from remo_cli.core.ansible_runner import run_playbook
from remo_cli.core.config import DEFAULT_LOCAL_HOST_NAME, LOCAL_HOST_TYPE
from remo_cli.core.errors import (
    MissingDependencyError,
    OperationFailedError,
    PreconditionError,
)
from remo_cli.core.host_access import (
    local_bin_dir,
    local_env_path,
    local_state_dir,
)
from remo_cli.core.known_hosts import find_remo_host_by_name, get_known_hosts
from remo_cli.core.output import confirm, print_info, print_success, print_warning
from remo_cli.core.version import get_current_version
from remo_cli.models.host import KnownHost
from remo_cli.providers import projects

Status = Literal["present", "missing", "not_running"]

#: Where ``/etc/os-release`` lives; a module attribute so tests can point it
#: at a fixture for the per-distro install hints.
OS_RELEASE_PATH = Path("/etc/os-release")

DOCKER_INFO_TIMEOUT_S = 10
BASH_PROBE_TIMEOUT_S = 5
MIN_BASH_MAJOR = 4

TMUX_URL = "https://github.com/tmux/tmux/wiki/Installing"
#: remo's tmux configuration and the terminal features it relies on need 3.4 (spec 033, FR-062).
MIN_TMUX = (3, 4)
TMUX_PROBE_TIMEOUT_S = 5
#: The browser editor's door runs on Caddy 2.11 or later (spec 032, FR-062). On a
#: local machine it is a detected, optional prerequisite: remo never installs it.
MIN_CADDY = (2, 11)
CADDY_URL = "https://caddyserver.com/docs/install"
CADDY_PROBE_TIMEOUT_S = 5
DEVCONTAINER_URL = "https://containers.dev/supporting#devcontainer-cli"
DEACON_URL = "https://github.com/get2knowio/deacon"
ENGINE_START_HINT = "start Docker Desktop / OrbStack / `colima start` / `systemctl start docker`"

#: Name -> (brew, apt, dnf, pacman); ``None`` means "no package: use the URL".
_PACKAGES: dict[str, tuple[str | None, str | None, str | None, str | None]] = {
    "bash": ("bash", "bash", "bash", "bash"),
    "git": ("git", "git", "git", "git"),
    "fzf": ("fzf", "fzf", "fzf", "fzf"),
    "tmux": ("tmux", "tmux", "tmux", "tmux"),
    "gh": ("gh", "gh", "gh", "github-cli"),
    "caddy": ("caddy", "caddy", "caddy", "caddy"),
}


@dataclass(frozen=True)
class Prerequisite:
    name: str
    required: bool
    status: Status
    detail: str
    install_hint: str


@dataclass(frozen=True)
class SetupResult:
    name: str
    changed: bool


# ---------------------------------------------------------------------------
# Prerequisite detection
# ---------------------------------------------------------------------------


def _linux_family() -> str:
    """``apt`` | ``dnf`` | ``pacman`` | ``""`` from /etc/os-release ID/ID_LIKE."""
    try:
        text = OS_RELEASE_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""
    ids: list[str] = []
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key in ("ID", "ID_LIKE"):
            ids += value.strip().strip('"').split()
    for ident in ids:
        if ident in ("debian", "ubuntu"):
            return "apt"
        if ident in ("fedora", "rhel", "centos"):
            return "dnf"
        if ident in ("arch", "manjaro"):
            return "pacman"
    return ""


def _install_hint(tool: str, url: str) -> str:
    packages = _PACKAGES.get(tool)
    if platform.system() == "Darwin":
        return f"brew install {packages[0]}" if packages and packages[0] else url
    family = _linux_family()
    if packages and family:
        index = {"apt": 1, "dnf": 2, "pacman": 3}[family]
        package = packages[index]
        if package:
            tool_cmd = {
                "apt": "sudo apt install",
                "dnf": "sudo dnf install",
                "pacman": "sudo pacman -S",
            }[family]
            return f"{tool_cmd} {package}"
    return url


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


def _which_prereq(tool: str, *, required: bool, url: str) -> Prerequisite:
    found = shutil.which(tool)
    if found:
        return Prerequisite(tool, required, "present", found, "")
    return Prerequisite(tool, required, "missing", "not found on PATH", _install_hint(tool, url))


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

    Never installed by remo: the hint says how. Dev containers get remo's own
    build, so this is only the host-side tmux."""
    found = shutil.which("tmux")
    hint = _install_hint("tmux", TMUX_URL)
    if not found:
        return Prerequisite("tmux >= 3.4", True, "missing", "not found on PATH", hint)
    version = tmux_version(found)
    if version is None:
        return Prerequisite(
            "tmux >= 3.4", True, "missing", f"{found} did not report a version", hint
        )
    if version < MIN_TMUX:
        older = (
            f"{found} is tmux {version[0]}.{version[1]}; 3.4 or later is needed "
            "(Debian 12 and Ubuntu 22.04 ship older: install a newer build)"
        )
        return Prerequisite("tmux >= 3.4", True, "missing", older, hint)
    return Prerequisite("tmux >= 3.4", True, "present", f"{found} ({version[0]}.{version[1]})", "")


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
    """Caddy >= 2.11 for the browser editor (spec 032, FR-062): optional, never
    installed by remo; without it ``remo ide`` is unavailable on this machine."""
    name = "caddy >= 2.11"
    hint = _install_hint("caddy", CADDY_URL)
    found = shutil.which("caddy")
    if not found:
        return Prerequisite(name, False, "missing", "not found on PATH", hint)
    version = caddy_version(found)
    if version is None:
        return Prerequisite(name, False, "missing", f"{found} did not report a version", hint)
    if version < MIN_CADDY:
        older = f"{found} is caddy {version[0]}.{version[1]}; 2.11 or later is needed"
        return Prerequisite(name, False, "missing", older, hint)
    return Prerequisite(name, False, "present", f"{found} ({version[0]}.{version[1]})", "")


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
        if platform.system() == "Darwin":
            hint = "brew install --cask docker   (or install OrbStack / colima)"
        else:
            hint = "install Docker Engine: https://docs.docker.com/engine/install/"
        return Prerequisite(name, True, "missing", "docker not found on PATH", hint)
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
        return Prerequisite(name, True, "present", f"docker ({docker})", "")
    return Prerequisite(
        name,
        True,
        "not_running",
        f"installed (docker) but not running — {ENGINE_START_HINT}",
        "",
    )


def check_prerequisites() -> list[Prerequisite]:
    """Detect (never install) what local setup needs; pure and PATH-driven."""
    results: list[Prerequisite] = []

    bash = find_bash()
    if bash:
        results.append(Prerequisite("bash >= 4", True, "present", f"{bash[0]} ({bash[1]})", ""))
    else:
        results.append(
            Prerequisite(
                "bash >= 4",
                True,
                "missing",
                "no bash >= 4 found (macOS ships 3.2)",
                _install_hint("bash", "https://www.gnu.org/software/bash/"),
            )
        )

    results.append(_which_prereq("git", required=True, url="https://git-scm.com/downloads"))
    results.append(_tmux_prereq())
    results.append(
        _which_prereq("fzf", required=True, url="https://github.com/junegunn/fzf#installation")
    )

    runtime = detect_devcontainer_runtime()
    if runtime:
        results.append(
            Prerequisite(
                "devcontainer runtime", True, "present", f"{runtime[0]} ({runtime[1]})", ""
            )
        )
    else:
        hint = (
            "brew install deacon  (or: npm install -g @devcontainers/cli)"
            if platform.system() == "Darwin"
            else f"{DEACON_URL}  (or: npm install -g @devcontainers/cli)"
        )
        results.append(
            Prerequisite(
                "devcontainer runtime",
                True,
                "missing",
                "neither deacon nor devcontainer on PATH",
                hint,
            )
        )

    results.append(_container_engine())
    results.append(_which_prereq("gh", required=False, url="https://cli.github.com"))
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
        if shutil.which("zellij"):
            print_info(
                "remo no longer uses Zellij here. Your own Zellij sessions are untouched, "
                "and the zellij binary is left in place (remove it when you like)."
            )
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
) -> SetupResult:
    """Install the host scripts for this machine and register the local host.

    *projects_dir*: ``None`` keeps the registered value (or, with no local
    entry, the folder the scripts were last installed with — see
    :func:`persisted_projects_dir`), ``""`` clears it, any other value sets it. *assume_yes* is accepted for symmetry with the other
    upgrade paths; setup asks nothing today (it never escalates privileges).
    """
    # Setup itself asks nothing and never escalates; *assume_yes* only counts as
    # consent for the opt-in below, which is the one place sudo is ever used.
    results = check_prerequisites()
    absent = missing_required(results)
    if absent:
        print(render_prerequisites(results))
        raise PreconditionError(
            "required tools are missing: "
            + ", ".join(r.name for r in absent)
            + ". Install them (see the table above), then re-run: remo local setup"
        )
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
    assert bash is not None  # guaranteed by the required-tools gate above

    existing = get_local_host()
    effective_name = name or (existing.name if existing else DEFAULT_LOCAL_HOST_NAME)
    clash = find_remo_host_by_name(effective_name)
    if clash is not None and clash.type != LOCAL_HOST_TYPE:
        raise PreconditionError(
            f"'{effective_name}' is already registered (type: {clash.type}). "
            f"Choose a different name: remo local setup --name <name>"
        )
    if projects_dir is None:
        effective_projects = _default_projects_dir(existing)
    elif projects_dir == "":
        effective_projects = ""
    else:
        effective_projects = _normalize_projects_dir(projects_dir)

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


__all__ = [
    "Prerequisite",
    "SetupResult",
    "add_project",
    "check_prerequisites",
    "configure_ssh_resume",
    "detect_devcontainer_runtime",
    "find_bash",
    "get_local_host",
    "list_projects",
    "local_setup_state",
    "missing_required",
    "persisted_projects_dir",
    "remove_project",
    "render_prerequisites",
    "render_projects",
    "setup",
]
