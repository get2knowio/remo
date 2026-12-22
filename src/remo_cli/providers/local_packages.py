"""What ``remo local`` may install, and how (spec 043).

The one catalog of local prerequisites per package manager. It is the single
source of truth for three things that used to be written out separately: the
install hint on each ``remo local check`` row, the one command remo offers to
run, and the prerequisites table in ``docs/local.md`` (rendered by
:func:`render_docs_table`, compared by ``tests/unit/test_docs_local_prereqs.py``).

remo installs only through the package manager the machine already has, and
only after an explicit yes (``providers/local.offer_install``). The command is
an argument list run in the foreground with the person's own terminal, so a
``sudo`` password prompt is theirs: nothing here reads, stores or forwards one.
No Click, no ``sys.exit``.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal

Manager = Literal["brew", "apt", "dnf", "pacman"]

#: A package name remo may pass to a package manager: plain, never an option.
PACKAGE_NAME = re.compile(r"^[a-z0-9][a-z0-9+._-]*$")

HOMEBREW_URL = "https://brew.sh"
TMUX_URL = "https://github.com/tmux/tmux/wiki/Installing"
CADDY_URL = "https://caddyserver.com/docs/install"
DEACON_URL = "https://github.com/get2knowio/deacon"
ENGINE_URL = "https://docs.docker.com/engine/install/"


@dataclass(frozen=True)
class ManagerSpec:
    name: Manager
    label: str
    #: The documented install command, before the package names.
    base: tuple[str, ...]
    #: The package manager's own "do not ask" flag, added only under ``--yes``.
    assume_yes: tuple[str, ...]


MANAGERS: dict[Manager, ManagerSpec] = {
    "brew": ManagerSpec("brew", "Homebrew", ("brew", "install"), ()),
    "apt": ManagerSpec("apt", "apt", ("sudo", "apt", "install"), ("-y",)),
    "dnf": ManagerSpec("dnf", "dnf", ("sudo", "dnf", "install"), ("-y",)),
    "pacman": ManagerSpec("pacman", "pacman", ("sudo", "pacman", "-S"), ("--noconfirm",)),
}

#: Docs table columns, in order.
DOCS_COLUMNS: tuple[tuple[Manager, str], ...] = (
    ("brew", "Homebrew (macOS; Linux when installed)"),
    ("apt", "Debian/Ubuntu (apt)"),
    ("dnf", "Fedora (dnf)"),
    ("pacman", "Arch (pacman)"),
)

#: Debian and Ubuntu releases whose own tmux is older than 3.4 (spec 033 FR-062),
#: by codename, for derivatives that carry one of these as their base.
OLD_TMUX_CODENAMES = frozenset(
    {
        # Debian 9 to 12.
        "stretch",
        "buster",
        "bullseye",
        "bookworm",
        # Ubuntu 16.04 to 23.10 (23.10 still ships 3.3a).
        "xenial",
        "bionic",
        "cosmic",
        "disco",
        "eoan",
        "focal",
        "groovy",
        "hirsute",
        "impish",
        "jammy",
        "kinetic",
        "lunar",
        "mantic",
    }
)


@dataclass(frozen=True)
class CatalogEntry:
    key: str
    #: The ``docs/local.md`` "Tool" and "Required" cells.
    label: str
    required: str
    #: Package per package manager; a manager left out does not offer it.
    packages: Mapping[Manager, str]
    #: Plain-text hint where a manager does not offer it (``remo local check``).
    advice: Mapping[Manager, str]
    #: Markdown docs cell where a manager does not offer it.
    docs_advice: Mapping[Manager, str]
    #: Hint when no package manager applies at all.
    fallback: str
    #: Extra Markdown after an offered command's docs cell.
    docs_note: Mapping[Manager, str] = field(default_factory=dict)
    #: Hint per operating system that overrides everything (the container engine).
    os_advice: Mapping[str, str] = field(default_factory=dict)
    #: tmux: apt's package is too old on Debian 12 / Ubuntu 22.04 and earlier.
    apt_needs_new_release: bool = False


def _same_name(name: str) -> dict[Manager, str]:
    return {"brew": name, "apt": name, "dnf": name, "pacman": name}


CATALOG: tuple[CatalogEntry, ...] = (
    CatalogEntry(
        key="bash",
        label="bash 4 or newer (macOS ships 3.2)",
        required="yes",
        packages=_same_name("bash"),
        advice={},
        docs_advice={},
        fallback="https://www.gnu.org/software/bash/",
    ),
    CatalogEntry(
        key="git",
        label="git",
        required="yes",
        packages=_same_name("git"),
        advice={},
        docs_advice={},
        fallback="https://git-scm.com/downloads",
    ),
    CatalogEntry(
        key="tmux",
        label="tmux 3.4 or newer",
        required="yes (for projects without a devcontainer)",
        packages=_same_name("tmux"),
        advice={
            "apt": (
                "a newer tmux than this release's package (Debian 12 and Ubuntu 22.04 "
                f"ship older): {TMUX_URL}"
            ),
        },
        docs_advice={},
        docs_note={
            "apt": (
                " (Debian 12 and Ubuntu 22.04 ship older: remo does not offer it there; "
                f"[install a newer one]({TMUX_URL}))"
            ),
        },
        fallback=TMUX_URL,
        apt_needs_new_release=True,
    ),
    CatalogEntry(
        key="fzf",
        label="fzf",
        required="yes",
        packages=_same_name("fzf"),
        advice={},
        docs_advice={},
        fallback="https://github.com/junegunn/fzf#installation",
    ),
    CatalogEntry(
        key="devcontainer",
        label="devcontainer runtime: `deacon` (preferred) or `devcontainer`",
        required="yes",
        # Advice only on every manager: deacon has no Homebrew formula yet
        # (its tap is unpublished and homebrew-core carries none), so a
        # `brew install deacon` would fail the whole batch. Revisit when the
        # tap is published (it then needs a tap-qualified name).
        packages={},
        advice={
            m: f"{DEACON_URL}  (or: npm install -g @devcontainers/cli)"
            for m in ("brew", "apt", "dnf", "pacman")
        },
        docs_advice={
            m: f"advice only: [deacon]({DEACON_URL}) or `npm install -g @devcontainers/cli`"
            for m in ("brew", "apt", "dnf", "pacman")
        },
        fallback=f"{DEACON_URL}  (or: npm install -g @devcontainers/cli)",
    ),
    CatalogEntry(
        key="engine",
        label="container engine (`docker` on PATH)",
        required="yes",
        packages={},
        advice={},
        docs_advice={
            "brew": "advice only: Docker Desktop, OrbStack or Colima (Linux: Docker Engine)",
            "apt": "advice only: Docker Engine",
            "dnf": "advice only: Docker Engine",
            "pacman": "advice only: Docker Engine",
        },
        os_advice={
            "Darwin": "install Docker Desktop, OrbStack or Colima",
            "Linux": f"install Docker Engine: {ENGINE_URL}",
        },
        fallback=f"install Docker Engine: {ENGINE_URL}",
    ),
    CatalogEntry(
        key="caddy",
        label="caddy 2.11 or newer (browser editor only)",
        required="no",
        packages={"brew": "caddy", "dnf": "caddy", "pacman": "caddy"},
        advice={
            "apt": (
                "the official Caddy packages (Debian's and Ubuntu's own are older than "
                f"2.11): {CADDY_URL}"
            ),
        },
        docs_advice={
            "apt": (
                f"advice only: [the official packages]({CADDY_URL}) "
                "(Debian's and Ubuntu's own `caddy` is older than 2.11)"
            ),
        },
        fallback=CADDY_URL,
    ),
    CatalogEntry(
        key="gh",
        label="gh",
        required="no",
        packages={"brew": "gh", "apt": "gh", "dnf": "gh", "pacman": "github-cli"},
        advice={},
        docs_advice={},
        fallback="https://cli.github.com",
    ),
)

_BY_KEY = {entry.key: entry for entry in CATALOG}


def entry(key: str) -> CatalogEntry:
    return _BY_KEY[key]


# ---------------------------------------------------------------------------
# Which package manager
# ---------------------------------------------------------------------------


def parse_os_release(text: str) -> dict[str, str]:
    """``KEY=value`` lines of ``/etc/os-release``, quotes stripped."""
    fields: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            fields[key.strip()] = value.strip().strip('"').strip("'")
    return fields


def linux_family(os_release: Mapping[str, str]) -> Manager | None:
    """``apt`` | ``dnf`` | ``pacman`` from ``ID``/``ID_LIKE``, or ``None``."""
    ids = (os_release.get("ID", "") + " " + os_release.get("ID_LIKE", "")).split()
    for ident in ids:
        if ident in ("debian", "ubuntu"):
            return "apt"
        if ident in ("fedora", "rhel", "centos"):
            return "dnf"
        if ident in ("arch", "manjaro"):
            return "pacman"
    return None


def detect_manager(
    system: str,
    os_release: Mapping[str, str],
    *,
    which: Callable[[str], str | None] = shutil.which,
) -> Manager | None:
    """The one package manager remo may run here (research R1).

    Homebrew when ``brew`` is on ``PATH`` (macOS, and Linux when present);
    otherwise, on Linux, the distribution's own when its program is on ``PATH``.
    """
    if system not in ("Darwin", "Linux"):
        return None
    if which("brew"):
        return "brew"
    if system != "Linux":
        return None
    family = linux_family(os_release)
    if family and which(family):
        return family
    return None


def hint_manager(
    system: str, os_release: Mapping[str, str], detected: Manager | None
) -> Manager | None:
    """The package manager a hint names: the detected one, else the platform's own
    (Homebrew on macOS, the distribution's on Linux) even when it is not installed."""
    if detected is not None:
        return detected
    if system == "Darwin":
        return "brew"
    if system == "Linux":
        return linux_family(os_release)
    return None


def _version_tuple(value: str) -> tuple[int, ...] | None:
    parts = value.split(".")
    if not all(p.isdigit() for p in parts if p) or not value:
        return None
    return tuple(int(p) for p in parts if p)


def apt_tmux_too_old(os_release: Mapping[str, str]) -> bool:
    """Whether this apt release's tmux is known to be older than 3.4.

    Debian 12 and earlier, Ubuntu 22.04 and earlier, and derivatives that name
    one of those as their base. An unknown release is not assumed old: the
    detection after an install is the backstop.
    """
    ident = os_release.get("ID", "")
    version = _version_tuple(os_release.get("VERSION_ID", ""))
    if version is not None:
        if ident == "debian" and version < (13,):
            return True
        if ident == "ubuntu" and version < (24, 4):
            return True
    codenames = {
        os_release.get(key, "").lower()
        for key in ("VERSION_CODENAME", "UBUNTU_CODENAME", "DEBIAN_CODENAME")
    }
    return bool(codenames & OLD_TMUX_CODENAMES)


def package_for(key: str, manager: Manager | None, os_release: Mapping[str, str]) -> str | None:
    """The package *manager* installs for prerequisite *key*, or ``None`` (advice)."""
    if manager is None:
        return None
    item = _BY_KEY[key]
    package = item.packages.get(manager)
    if package is None:
        return None
    if manager == "apt" and item.apt_needs_new_release and apt_tmux_too_old(os_release):
        return None
    return package


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def is_root() -> bool:
    geteuid = getattr(os, "geteuid", None)
    return bool(geteuid is not None and geteuid() == 0)


def install_argv(
    manager: Manager, packages: list[str], *, assume_yes: bool = False, root: bool = False
) -> list[str]:
    """The argument list to run: the documented command, plus the manager's own
    assume-yes flag only under ``--yes``; without ``sudo`` when already root."""
    for package in packages:
        if not PACKAGE_NAME.match(package):
            raise ValueError(f"not a plain package name: {package!r}")
    spec = MANAGERS[manager]
    base = list(spec.base)
    if root and base[0] == "sudo":
        base = base[1:]
    ordered: list[str] = []
    for package in packages:
        if package not in ordered:
            ordered.append(package)
    return base + (list(spec.assume_yes) if assume_yes else []) + ordered


#: A package manager's own "upgrade this installed package" command. Only
#: Homebrew's is needed: its ``install`` leaves an installed-but-outdated
#: formula alone (spec 043 T022), while apt, dnf and pacman install the newest
#: packaged version through ``install`` itself.
UPGRADE_BASE: dict[Manager, tuple[str, ...]] = {"brew": ("brew", "upgrade")}
BREW_LIST_TIMEOUT_S = 15


def upgrade_argv(manager: Manager, packages: list[str]) -> list[str]:
    """``brew upgrade NAME...``: for formulae Homebrew itself installed and that are
    too old. Refused for any other manager (their ``install`` already upgrades)."""
    base = UPGRADE_BASE.get(manager)
    if base is None:
        raise ValueError(f"{manager} has no separate upgrade command")
    return list(base) + install_argv(manager, packages)[len(MANAGERS[manager].base) :]


def brew_installed(
    formula: str,
    *,
    which: Callable[[str], str | None] = shutil.which,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> bool:
    """Whether Homebrew itself installed *formula* (``brew list --versions``
    prints it and exits 0). Read-only; any failure reads as no."""
    if not PACKAGE_NAME.match(formula):
        return False
    brew = which("brew")
    if not brew:
        return False
    try:
        done = run(
            [brew, "list", "--versions", formula],
            capture_output=True,
            text=True,
            timeout=BREW_LIST_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and bool(done.stdout.strip())


def display(argv: list[str]) -> str:
    return shlex.join(argv)


def hint_for(
    key: str,
    system: str,
    os_release: Mapping[str, str],
    manager: Manager | None,
    *,
    root: bool = False,
) -> str:
    """The one-line hint on a missing row: the single-package command when the
    manager carries it, else the advice (spec 043 FR-004)."""
    item = _BY_KEY[key]
    if item.os_advice:
        return item.os_advice.get(system, item.fallback)
    if manager is None:
        return item.fallback
    package = package_for(key, manager, os_release)
    if package is not None:
        return display(install_argv(manager, [package], root=root))
    return item.advice.get(manager, item.fallback)


def run_install(argv: list[str], *, stdout_to_stderr: bool = False) -> int:
    """Run *argv* in the foreground: stdin and stderr are the person's own, so a
    ``sudo`` prompt is answered in their terminal. No shell, no environment
    change, nothing captured. Returns the exit status (127 not found, 126 not
    executable).

    Ctrl-C goes to the package manager (it is in the terminal's foreground
    process group) and remo waits for it to finish its own cleanup instead of
    killing it mid-transaction; :class:`KeyboardInterrupt` is raised only after
    it has exited.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    interrupted: list[int] = []

    def _note(signum: int, frame: object) -> None:  # noqa: ARG001
        interrupted.append(signum)

    previous = None
    try:
        # A Python-level handler (unlike SIG_IGN) is reset to the default in the
        # child on exec, so the package manager still receives Ctrl-C itself.
        previous = signal.signal(signal.SIGINT, _note)
    except ValueError:  # not the main thread: keep the default behavior
        previous = None
    try:
        done = subprocess.run(argv, stdout=2 if stdout_to_stderr else None, check=False)
    except FileNotFoundError:
        return 127
    except PermissionError:
        return 126
    finally:
        if previous is not None:
            signal.signal(signal.SIGINT, previous)
    if interrupted:
        raise KeyboardInterrupt
    return done.returncode


# ---------------------------------------------------------------------------
# docs/local.md
# ---------------------------------------------------------------------------


def docs_cell(item: CatalogEntry, manager: Manager) -> str:
    package = item.packages.get(manager)
    if package is not None:
        return f"`{display(install_argv(manager, [package]))}`" + item.docs_note.get(manager, "")
    return item.docs_advice.get(manager, "advice only")


def render_docs_table() -> str:
    """The prerequisites table of ``docs/local.md``, rendered from :data:`CATALOG`."""
    header = ["Tool", "Required", *(title for _, title in DOCS_COLUMNS)]
    lines = [
        "| " + " | ".join(header) + " |",
        "|" + "|".join("------" for _ in header) + "|",
    ]
    for item in CATALOG:
        cells = [item.label, item.required, *(docs_cell(item, m) for m, _ in DOCS_COLUMNS)]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


__all__ = [
    "CATALOG",
    "HOMEBREW_URL",
    "MANAGERS",
    "PACKAGE_NAME",
    "CatalogEntry",
    "Manager",
    "apt_tmux_too_old",
    "brew_installed",
    "detect_manager",
    "display",
    "entry",
    "hint_for",
    "hint_manager",
    "install_argv",
    "is_root",
    "linux_family",
    "package_for",
    "parse_os_release",
    "render_docs_table",
    "run_install",
    "upgrade_argv",
]
