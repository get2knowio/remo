"""``remo doctor`` checks: the workstation, and any registered host (spec 039 US2).

Read-only by construction: nothing here configures, upgrades, starts, stops or
registers anything, writes the registry, or runs a provider's pre-connect hook.
Host checks reach a host only through :func:`remo_cli.core.host_access.get_host_access`
in BatchMode, each bounded by a timeout. Every string that leaves this module
passes :func:`sanitize` (FR-014). No provider names (Principle II).

Every external effect is an injectable seam (``which``, ``run``, ``probe``,
``capabilities``, ``stats``) so each induced fault is table-testable.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from remo_cli.models.host import KnownHost

#: Default per-host bound for doctor's host checks.
DEFAULT_HOST_TIMEOUT_S = 10.0

#: Below either, a host disk is reported as nearly full.
LOW_DISK_FRACTION = 0.10
LOW_DISK_BYTES = 5 * 1024**3

GETTING_STARTED = "docs/getting-started.md"
HOST_TRUST_DOC = "docs/ssh-host-trust.md"


class CheckStatus(str, Enum):
    OK = "ok"
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"


@dataclass(frozen=True)
class DoctorCheck:
    id: str
    scope: str
    status: CheckStatus
    summary: str
    remedy: str | None = None
    details: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        return data


@dataclass
class DoctorReport:
    remo_version: str
    checks: list[DoctorCheck] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        out = {s.value: 0 for s in CheckStatus}
        for check in self.checks:
            out[check.status.value] += 1
        return out

    @property
    def failed(self) -> bool:
        return any(c.status is CheckStatus.FAIL for c in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "remo_version": self.remo_version,
            "summary": self.counts(),
            "checks": [c.to_dict() for c in self.checks],
        }


# ---------------------------------------------------------------------------
# Sanitizing (FR-014)
# ---------------------------------------------------------------------------

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    # A private key block, whole.
    re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.S
    ),
    # Cloud and forge access keys / tokens by shape.
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    # key=value / key: value where the key names a secret.
    re.compile(
        r"(?i)\b([A-Za-z0-9_]*(?:token|secret|password|passwd|api[_-]?key|activation[_-]?code)[A-Za-z0-9_]*)"
        r"(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|\S+)"
    ),
)


def sanitize(text: str, *, home: str | None = None) -> str:
    """Remove secret material from *text* and spell the home directory ``~``."""
    out = text
    for pattern in _SECRET_PATTERNS:
        if pattern.groups >= 3:
            out = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", out)
        else:
            out = pattern.sub("[redacted]", out)
    home = home if home is not None else os.path.expanduser("~")
    if home and home != "/" and home != "~":
        out = out.replace(home, "~")
    return out


def _check(
    id: str,
    scope: str,
    status: CheckStatus,
    summary: str,
    remedy: str | None = None,
    details: dict[str, str] | None = None,
) -> DoctorCheck:
    return DoctorCheck(
        id=id,
        scope=scope,
        status=status,
        summary=sanitize(summary),
        remedy=sanitize(remedy) if remedy else None,
        details={k: sanitize(v) for k, v in (details or {}).items()},
    )


# ---------------------------------------------------------------------------
# Workstation checks (FR-010)
# ---------------------------------------------------------------------------

Which = Callable[[str], str | None]
Run = Callable[[Sequence[str]], tuple[int, str]]


def _default_run(argv: Sequence[str]) -> tuple[int, str]:
    try:
        result = subprocess.run(list(argv), capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return result.returncode, (result.stdout or "") + (result.stderr or "")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    version_argv: tuple[str, ...]
    required: bool
    why: str
    install: str


#: External programs remo runs. A missing required one is a failure.
TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec("ssh", ("ssh", "-V"), True, "every remote host", "install the OpenSSH client"),
    ToolSpec(
        "ansible-playbook",
        ("ansible-playbook", "--version"),
        True,
        "create, configure, upgrade and local setup",
        "reinstall remo (it ships ansible-core): see docs/install.md",
    ),
    ToolSpec("rsync", ("rsync", "--version"), False, "remo cp", "install rsync"),
    ToolSpec("git", ("git", "--version"), False, "cloning and local projects", "install git"),
)


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


def check_tools(which: Which = shutil.which, run: Run = _default_run) -> list[DoctorCheck]:
    checks = []
    for tool in TOOLS:
        cid = f"workstation.tool.{tool.name}"
        if which(tool.name) is None:
            status = CheckStatus.FAIL if tool.required else CheckStatus.WARN
            checks.append(
                _check(
                    cid,
                    "workstation",
                    status,
                    f"{tool.name} not found (needed for {tool.why})",
                    tool.install,
                )
            )
            continue
        rc, out = run(tool.version_argv)
        version = _first_line(out) or "version unknown"
        if rc != 0:
            checks.append(
                _check(
                    cid,
                    "workstation",
                    CheckStatus.WARN,
                    f"{tool.name} did not report a version",
                    tool.install,
                )
            )
            continue
        checks.append(_check(cid, "workstation", CheckStatus.OK, f"{tool.name}: {version}"))
    return checks


def check_platform() -> list[DoctorCheck]:
    from remo_cli.core.platform import is_supported_platform

    system = f"{platform.system()} {platform.release()}".strip()
    if not is_supported_platform():
        return [
            _check(
                "workstation.platform",
                "workstation",
                CheckStatus.FAIL,
                f"{system} is not supported",
                "use Linux, macOS or WSL2",
            )
        ]
    checks = [_check("workstation.platform", "workstation", CheckStatus.OK, system)]
    py = sys.version_info
    py_text = f"Python {py.major}.{py.minor}.{py.micro}"
    if py < (3, 11):
        checks.append(
            _check(
                "workstation.python",
                "workstation",
                CheckStatus.FAIL,
                f"{py_text} is too old",
                "install Python 3.11 or newer",
            )
        )
    else:
        checks.append(_check("workstation.python", "workstation", CheckStatus.OK, py_text))
    return checks


def check_install(version: str) -> list[DoctorCheck]:
    from remo_cli.core.install_record import InstallOrigin, detect_origin

    try:
        origin = detect_origin()
    except Exception as e:  # noqa: BLE001 — diagnostics never crash
        return [
            _check(
                "workstation.install",
                "workstation",
                CheckStatus.WARN,
                f"remo {version}; origin unknown ({e})",
            )
        ]
    if origin is InstallOrigin.PYPI:
        return [
            _check(
                "workstation.install",
                "workstation",
                CheckStatus.WARN,
                f"remo {version} installed from a package index, which no longer receives releases",
                "reinstall with install.sh: see docs/install.md",
            )
        ]
    return [
        _check(
            "workstation.install",
            "workstation",
            CheckStatus.OK,
            f"remo {version} ({origin.value} install)",
        )
    ]


def check_collections(remo_home: Path, ansible_dir: Path) -> list[DoctorCheck]:
    import hashlib

    requirements = ansible_dir / "requirements.yml"
    if not requirements.is_file():
        return [
            _check(
                "workstation.collections",
                "workstation",
                CheckStatus.SKIP,
                "no collection requirements shipped",
            )
        ]
    marker = remo_home / "collections.lock"
    current = hashlib.sha256(requirements.read_bytes()).hexdigest()
    try:
        recorded = marker.read_text().strip() if marker.is_file() else ""
    except OSError:
        recorded = ""
    if recorded == current:
        return [
            _check(
                "workstation.collections",
                "workstation",
                CheckStatus.OK,
                "Ansible collections installed",
            )
        ]
    return [
        _check(
            "workstation.collections",
            "workstation",
            CheckStatus.WARN,
            "Ansible collections not installed yet (or out of date)",
            "they install automatically on the next create/configure run, which needs network access",
        )
    ]


def check_plugins() -> list[DoctorCheck]:
    from remo_cli.core.provider_plugins import plugin_load_records
    from remo_cli.core.provider_registry import all_descriptors

    all_descriptors()  # ensure discovery ran
    skipped = [r for r in plugin_load_records() if r.status != "loaded"]
    if not skipped:
        loaded = sum(1 for r in plugin_load_records() if r.status == "loaded")
        return [
            _check(
                "workstation.plugins",
                "workstation",
                CheckStatus.OK,
                f"{loaded} provider plugin(s) loaded",
            )
        ]
    return [
        _check(
            "workstation.plugins",
            "workstation",
            CheckStatus.WARN,
            f"provider plugin {r.entry_point!r} from {r.distribution} skipped: {r.reason}",
            "run `remo providers` for details; reinstall or remove the plugin",
        )
        for r in skipped
    ]


def check_registry() -> tuple[list[DoctorCheck], list[KnownHost]]:
    from remo_cli.core.config import get_registry_path_readonly
    from remo_cli.core.registry import RegistryError, read_registry

    try:
        view = read_registry(readonly=True)
    except RegistryError as e:
        return (
            [
                _check(
                    "workstation.registry",
                    "workstation",
                    CheckStatus.FAIL,
                    f"host registry unreadable: {e}",
                    f"inspect {get_registry_path_readonly()} (a backup sits beside it); see docs/providers.md",
                )
            ],
            [],
        )
    checks = []
    if view.hosts:
        checks.append(
            _check(
                "workstation.registry",
                "workstation",
                CheckStatus.OK,
                f"{len(view.hosts)} host(s) registered",
            )
        )
    else:
        checks.append(
            _check(
                "workstation.registry",
                "workstation",
                CheckStatus.WARN,
                "no hosts registered",
                f"set up this machine (remo local setup) or add an SSH host (remo add NAME HOST); see {GETTING_STARTED}",
            )
        )
    if view.unknown_entries:
        checks.append(
            _check(
                "workstation.registry.unknown_types",
                "workstation",
                CheckStatus.WARN,
                f"{view.unknown_entries} registered host(s) belong to provider types that are not installed",
                "install the provider plugin they need; `remo providers` lists what is installed",
            )
        )
    for warning in view.warnings:
        checks.append(
            _check("workstation.registry.warning", "workstation", CheckStatus.WARN, warning)
        )
    return checks, list(view.hosts)


def _mode_problem(path: Path, *, private: bool) -> str | None:
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return None
    if private and mode & 0o077:
        return f"{path} is mode {mode:o}; expected 600"
    if not private and mode & 0o022:
        return f"{path} is writable by other users (mode {mode:o})"
    return None


def check_state_dir(remo_home: Path) -> list[DoctorCheck]:
    if not remo_home.exists():
        return [
            _check(
                "workstation.state_dir",
                "workstation",
                CheckStatus.OK,
                "state directory not created yet",
            )
        ]
    problems = [p for p in (_mode_problem(remo_home, private=False),) if p]
    for name in ("tab-secret",):
        candidate = remo_home / name
        if candidate.exists():
            problem = _mode_problem(candidate, private=True)
            if problem:
                problems.append(problem)
    if problems:
        return [
            _check(
                "workstation.state_dir",
                "workstation",
                CheckStatus.WARN,
                "; ".join(problems),
                f"chmod go-w {remo_home}; chmod 600 {remo_home}/tab-secret",
            )
        ]
    return [
        _check(
            "workstation.state_dir",
            "workstation",
            CheckStatus.OK,
            "state directory permissions look right",
        )
    ]


def check_completion(version: str) -> list[DoctorCheck]:
    from remo_cli.core.completion import stale_shells

    try:
        stale = stale_shells(version)
    except OSError:
        stale = []
    if not stale:
        return [
            _check(
                "workstation.completion",
                "workstation",
                CheckStatus.OK,
                "shell completion current or not installed",
            )
        ]
    return [
        _check(
            "workstation.completion",
            "workstation",
            CheckStatus.WARN,
            f"{', '.join(stale)} completion script was generated by an older remo",
            f"remo completion install {stale[0]}",
        )
    ]


def run_workstation_checks(
    *,
    version: str,
    remo_home: Path,
    ansible_dir: Path,
    which: Which = shutil.which,
    run: Run = _default_run,
) -> tuple[list[DoctorCheck], list[KnownHost]]:
    checks: list[DoctorCheck] = []
    checks += check_platform()
    checks += check_install(version)
    checks += check_tools(which, run)
    checks += check_collections(remo_home, ansible_dir)
    checks += check_plugins()
    registry_checks, hosts = check_registry()
    checks += registry_checks
    checks += check_state_dir(remo_home)
    checks += check_completion(version)
    return checks, hosts


# ---------------------------------------------------------------------------
# Host checks (FR-011)
# ---------------------------------------------------------------------------

#: ssh's own failure text → (summary, remedy). First match wins.
_SSH_FAILURES: tuple[tuple[str, str, str], ...] = (
    (
        "REMOTE HOST IDENTIFICATION HAS CHANGED",
        "the host's SSH key changed since it was trusted",
        f"confirm the change is expected, then re-enroll the key: see {HOST_TRUST_DOC}",
    ),
    (
        "Host key verification failed",
        "the host's SSH key is not trusted on this workstation",
        f"enroll the host key: see {HOST_TRUST_DOC}",
    ),
    (
        "Permission denied",
        "SSH authentication failed",
        "check the registered user and your SSH key or agent",
    ),
    (
        "Could not resolve hostname",
        "the host name does not resolve",
        "check the registered address (remo list)",
    ),
    (
        "Connection refused",
        "SSH connection refused",
        "check that sshd runs and the registered port is right",
    ),
    (
        "timed out",
        "the host did not answer in time",
        "check that the host is running and reachable",
    ),
    (
        "No route to host",
        "no network route to the host",
        "check the network path and that the host is running",
    ),
)


def classify_ssh_error(text: str) -> tuple[str, str]:
    for needle, summary, remedy in _SSH_FAILURES:
        if needle.lower() in text.lower():
            return summary, remedy
    return "the host could not be reached", "check that the host is running and reachable"


@dataclass
class HostSeams:
    """Injectable host-side calls; defaults reach the real host."""

    probe: Callable[[KnownHost, float], Any] | None = None
    capabilities: Callable[[KnownHost, float], Any] | None = None
    stats: Callable[[KnownHost, float], Any] | None = None


def _default_probe(host: KnownHost, timeout: float) -> Any:
    from remo_cli.core.ssh import probe_host_tools

    return probe_host_tools(host, timeout=timeout)


def _prefix(host: KnownHost) -> list[str]:
    from remo_cli.core.host_access import get_host_access

    return get_host_access(host).command_prefix(host, batch=True)


def _default_capabilities(host: KnownHost, timeout: float) -> Any:
    from remo_cli.core.remo_host_client import get_capabilities

    return get_capabilities(_prefix(host), timeout=timeout)


def _default_stats(host: KnownHost, timeout: float) -> Any:
    from remo_cli.core.remo_host_client import get_host_stats

    return get_host_stats(_prefix(host), timeout=timeout)


def _human_bytes(n: int) -> str:
    value = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{n} B"


def run_host_checks(
    host: KnownHost,
    *,
    local_version: str,
    timeout: float = DEFAULT_HOST_TIMEOUT_S,
    seams: HostSeams | None = None,
) -> list[DoctorCheck]:
    """Check one host. Never configures it, never starts it, never prompts."""
    from remo_cli.core.config import LOCAL_HOST_TYPE
    from remo_cli.core.errors import ProviderError
    from remo_cli.core.known_hosts import upgrade_command_for
    from remo_cli.core.remo_host_client import IncompatibleProtocolError, RemoHostClientError
    from remo_cli.core.version import version_is_newer

    seams = seams or HostSeams()
    probe_fn = seams.probe or _default_probe
    caps_fn = seams.capabilities or _default_capabilities
    stats_fn = seams.stats or _default_stats

    # The registry name: what `remo shell NAME` / `remo doctor NAME` accept.
    name = host.name
    scope = name
    prefix = f"host.{name}"
    checks: list[DoctorCheck] = []

    def skip_rest(reason: str) -> None:
        for suffix in ("tools", "protocol", "terminals", "runtime", "ide", "disk"):
            checks.append(_check(f"{prefix}.{suffix}", scope, CheckStatus.SKIP, reason))

    try:
        probe = probe_fn(host, timeout)
    except ProviderError as e:
        # The transport refused before reaching the host (the local host
        # before `remo local setup` has finished, say): its message is the
        # remedy.
        checks.append(
            _check(
                f"{prefix}.reachable",
                scope,
                CheckStatus.FAIL,
                "this host cannot be reached yet",
                str(e),
            )
        )
        skip_rest("host not reachable")
        return checks
    if probe.error is not None:
        summary, remedy = classify_ssh_error(probe.error)
        checks.append(
            _check(
                f"{prefix}.reachable",
                scope,
                CheckStatus.FAIL,
                summary,
                remedy,
                details={"error": _first_line(probe.error)},
            )
        )
        skip_rest("host not reachable")
        return checks
    checks.append(_check(f"{prefix}.reachable", scope, CheckStatus.OK, f"reachable ({host.type})"))

    upgrade = upgrade_command_for(host, host_kind=getattr(probe.info, "host_kind", None))
    if probe.version is None:
        if host.type == LOCAL_HOST_TYPE:
            checks.append(
                _check(
                    f"{prefix}.tools",
                    scope,
                    CheckStatus.FAIL,
                    "remo local setup has not completed",
                    "remo local setup",
                )
            )
        else:
            checks.append(
                _check(
                    f"{prefix}.tools",
                    scope,
                    CheckStatus.FAIL,
                    "remo's host tools are not installed",
                    upgrade,
                )
            )
        for suffix in ("protocol", "terminals", "runtime", "ide", "disk"):
            checks.append(
                _check(f"{prefix}.{suffix}", scope, CheckStatus.SKIP, "host tools not installed")
            )
        return checks

    host_version = probe.version
    details = {"host": host_version, "workstation": local_version}
    if local_version != "unknown" and version_is_newer(local_version, host_version):
        checks.append(
            _check(
                f"{prefix}.tools",
                scope,
                CheckStatus.WARN,
                f"host tools v{host_version} are older than this remo (v{local_version})",
                f"{upgrade} (preview first with --dry-run)",
                details,
            )
        )
    elif local_version != "unknown" and version_is_newer(host_version, local_version):
        checks.append(
            _check(
                f"{prefix}.tools",
                scope,
                CheckStatus.WARN,
                f"host tools v{host_version} are newer than this remo (v{local_version})",
                "remo self-update",
                details,
            )
        )
    else:
        checks.append(
            _check(
                f"{prefix}.tools",
                scope,
                CheckStatus.OK,
                f"host tools v{host_version}",
                details=details,
            )
        )

    try:
        caps = caps_fn(host, timeout)
    except IncompatibleProtocolError as e:
        checks.append(
            _check(
                f"{prefix}.protocol",
                scope,
                CheckStatus.FAIL,
                f"unsupported host protocol: {e}",
                upgrade,
            )
        )
        for suffix in ("terminals", "runtime", "ide", "disk"):
            checks.append(
                _check(f"{prefix}.{suffix}", scope, CheckStatus.SKIP, "host protocol unsupported")
            )
        return checks
    except (RemoHostClientError, ProviderError) as e:
        checks.append(
            _check(
                f"{prefix}.protocol",
                scope,
                CheckStatus.FAIL,
                f"host tools did not answer: {_first_line(str(e))}",
                upgrade,
            )
        )
        for suffix in ("terminals", "runtime", "ide", "disk"):
            checks.append(
                _check(f"{prefix}.{suffix}", scope, CheckStatus.SKIP, "host tools did not answer")
            )
        return checks
    checks.append(
        _check(
            f"{prefix}.protocol", scope, CheckStatus.OK, f"host protocol v{caps.protocol_version}"
        )
    )

    if caps.tmux:
        checks.append(
            _check(f"{prefix}.terminals", scope, CheckStatus.OK, "tmux terminals available")
        )
    else:
        checks.append(
            _check(
                f"{prefix}.terminals",
                scope,
                CheckStatus.WARN,
                "this host has not switched to tmux terminals yet",
                f"end live sessions, then: {upgrade}",
            )
        )

    if caps.docker:
        checks.append(
            _check(f"{prefix}.runtime", scope, CheckStatus.OK, "container engine available")
        )
    else:
        checks.append(
            _check(
                f"{prefix}.runtime",
                scope,
                CheckStatus.WARN,
                "no container engine: projects with a dev container cannot start here",
                upgrade
                if host.type != LOCAL_HOST_TYPE
                else "install Docker or Podman, then: remo local setup",
            )
        )

    if any(op.startswith("ide.") for op in caps.operations):
        checks.append(_check(f"{prefix}.ide", scope, CheckStatus.OK, "browser IDE available"))
    else:
        checks.append(
            _check(
                f"{prefix}.ide", scope, CheckStatus.SKIP, "browser IDE not available on this host"
            )
        )

    if "host.stats" not in caps.operations:
        checks.append(
            _check(f"{prefix}.disk", scope, CheckStatus.SKIP, "host does not report disk usage")
        )
        return checks
    try:
        stats = stats_fn(host, timeout)
    except (RemoHostClientError, ProviderError) as e:
        checks.append(
            _check(
                f"{prefix}.disk",
                scope,
                CheckStatus.WARN,
                f"disk usage unavailable: {_first_line(str(e))}",
            )
        )
        return checks
    low = [
        d
        for d in stats.disks
        if d.size_bytes > 0
        and (d.avail_bytes < LOW_DISK_BYTES or d.avail_bytes / d.size_bytes < LOW_DISK_FRACTION)
    ]
    if low:
        checks.append(
            _check(
                f"{prefix}.disk",
                scope,
                CheckStatus.WARN,
                "; ".join(f"{d.mount}: {_human_bytes(d.avail_bytes)} free" for d in low),
                "free space (old images: docker image prune) or grow the disk",
            )
        )
    elif stats.disks:
        checks.append(
            _check(
                f"{prefix}.disk",
                scope,
                CheckStatus.OK,
                ", ".join(f"{d.mount}: {_human_bytes(d.avail_bytes)} free" for d in stats.disks),
            )
        )
    else:
        checks.append(_check(f"{prefix}.disk", scope, CheckStatus.SKIP, "host reported no disks"))
    return checks


def run_hosts_checks(
    hosts: Iterable[KnownHost],
    *,
    local_version: str,
    timeout: float = DEFAULT_HOST_TIMEOUT_S,
    seams: HostSeams | None = None,
) -> list[DoctorCheck]:
    """Check several hosts concurrently; output keeps the given order."""
    host_list = list(hosts)
    if not host_list:
        return []

    def one(host: KnownHost) -> list[DoctorCheck]:
        # One host's unexpected failure is that host's failed check, never
        # the loss of every other host's report.
        try:
            return run_host_checks(host, local_version=local_version, timeout=timeout, seams=seams)
        except Exception as e:  # noqa: BLE001 — diagnostics never crash
            return [
                _check(
                    f"host.{host.name}.reachable",
                    host.name,
                    CheckStatus.FAIL,
                    f"could not check this host: {_first_line(str(e)) or type(e).__name__}",
                    f"run `remo doctor {host.name}` again; if it persists, report it with this message",
                )
            ]

    with ThreadPoolExecutor(max_workers=min(8, len(host_list))) as pool:
        futures = [pool.submit(one, h) for h in host_list]
        results: list[DoctorCheck] = []
        for future in futures:
            results += future.result()
    return results


def render_text(report: DoctorReport) -> str:
    marks = {
        CheckStatus.OK: "ok  ",
        CheckStatus.WARN: "warn",
        CheckStatus.FAIL: "FAIL",
        CheckStatus.SKIP: "skip",
    }
    lines: list[str] = []
    scope = None
    for check in report.checks:
        if check.scope != scope:
            scope = check.scope
            if lines:
                lines.append("")
            lines.append("Workstation" if scope == "workstation" else f"Host {scope}")
        lines.append(f"  [{marks[check.status]}] {check.summary}")
        if check.remedy and check.status is not CheckStatus.OK:
            lines.append(f"         → {check.remedy}")
    counts = report.counts()
    lines.append("")
    lines.append(
        f"{counts['ok']} ok, {counts['warn']} warning(s), {counts['fail']} failure(s), {counts['skip']} skipped"
    )
    return "\n".join(lines)
