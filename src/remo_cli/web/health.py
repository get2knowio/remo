"""Liveness and readiness checks for the web service.

Implements the two endpoints from `contracts/rest-api.md`:

- ``GET /health`` — liveness. Always ``200`` while the process is up,
  independent of configuration validity (FR-045).
- ``GET /ready`` — readiness. ``200`` when the service is configured and its
  prerequisites hold (registry readable, an SSH identity available, the SSH
  ControlMaster runtime dir writable, required executables present), and
  *also* ``200`` with ``"status": "unconfigured"`` when the service is
  healthy-awaiting-adoption (011-web-adopt research R11 / FR-001/FR-003: an
  unconfigured deployment must pass compose healthchecks, never crash-loop).
  ``broken`` keeps the ``503`` semantics with per-check detail
  (FR-045/FR-046).

These are best-effort checks appropriate for process-level health probing.
The full `remo web check` CLI diagnostic (reachability + protocol
compatibility against actual registered hosts) is implemented in T051.
"""

from __future__ import annotations

import os
import shutil
import stat
from enum import Enum
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from remo_cli import __version__
from remo_cli.core.config import get_known_hosts_path_readonly
from remo_cli.web.config import WebSettings
from remo_cli.web.mirror_meta import read_mirror_meta
from remo_cli.web.state import ConfigurationState, detect_state

router = APIRouter()


class FeaturesOut(BaseModel):
    """Optional service surfaces the console should (not) render UI for.

    ``host_admin``: whether the gated host-maintenance API + host-shell
    terminal path are enabled (``REMO_WEB_HOST_ADMIN=enabled``). Advertising
    the flag here discloses only a config bit — the gated routes themselves
    stay dormant-404 (and operator-auth-gated when configured) regardless.
    """

    host_admin: bool
    #: EFFECTIVE availability of the registry-admin surface (023): the flag is
    #: on AND the deployment is not mount-configured (whose registry is a
    #: read-only mirror — every mutating route would 409, so the console
    #: should not render the affordances at all).
    registry_admin: bool = False


class ChangeOrigin(str, Enum):
    """Which plane last wrote the registry (contracts/mirror-meta.md): a
    workstation push/sync, or the web console's registry-admin surface."""

    PUSH = "push"
    WEB = "web"


class RegistryChangeOut(BaseModel):
    """Last registry change (023): generation + when + which plane. Discloses
    no names/hosts/keys — just enough for the console's unsynced-changes badge
    and a workstation glancing at whether a sync is due."""

    generation: int
    at: str
    origin: ChangeOrigin


class HealthResponse(BaseModel):
    status: str
    #: The running service's package version, so a bug report can name the
    #: build that produced it (the browser console reads this for its
    #: diagnostics snapshot; the SPA ships inside the same wheel, so one
    #: version covers both halves). Disclosing it on this unauthenticated LAN
    #: surface is accepted for a home-lab tool: the endpoint already announces
    #: that a remo-web is here, and the version is what makes a pasted
    #: diagnostics blob actionable.
    version: str
    #: Feature toggles the console gates whole UI sections on.
    features: FeaturesOut
    #: Last registry change, when a mirror marker exists (023); else null.
    registry_change: RegistryChangeOut | None = None


class ReadinessResponse(BaseModel):
    status: str
    checks: dict[str, str]
    detail: str | None = None

_SSH_IDENTITY_CANDIDATES = ("id_ed25519", "id_ecdsa", "id_rsa", "id_dsa")

_UNCONFIGURED_DETAIL = (
    "Awaiting adoption. Run `remo web adopt <service-url>` from a workstation "
    "to push a registry and authorize this service's identity."
)

#: Broken-state detail used when the four per-check probes all pass but the
#: configuration is still unusable (e.g. a half-generated service keypair).
_BROKEN_DETAIL = (
    "Configuration is present but unusable. If the service identity is "
    "damaged (half-generated keypair), reset the state volume; otherwise "
    "check that the mounted registry/key files are readable."
)


@router.get("/health", response_model=HealthResponse)
def health(request: Request) -> HealthResponse:
    """Liveness probe: the process is up.

    Reads the mirror marker (and, when registry admin is enabled, the
    configuration state) from disk, so it is a sync ``def`` route: FastAPI
    runs it in the threadpool, keeping the file I/O off the event loop that
    is pumping every live terminal WebSocket — the console polls this route
    every 10s per open tab.
    """
    settings: WebSettings = getattr(request.app.state, "settings", None) or WebSettings()
    registry_change: RegistryChangeOut | None = None
    meta = read_mirror_meta(settings)
    if meta is not None and isinstance(meta.get("generation"), int):
        raw_change = meta.get("last_change")
        # `origin` is a closed enum on the wire; a marker written by some
        # future/foreign version with an unknown origin simply doesn't drive
        # the badge (liveness must never 500 over a state file).
        if isinstance(raw_change, dict) and str(raw_change.get("origin", "")) in (
            ChangeOrigin.PUSH,
            ChangeOrigin.WEB,
        ):
            registry_change = RegistryChangeOut(
                generation=meta["generation"],
                at=str(raw_change.get("at", "")),
                origin=ChangeOrigin(str(raw_change.get("origin", ""))),
            )
    return HealthResponse(
        status="alive",
        version=__version__,
        features=FeaturesOut(
            host_admin=settings.host_admin_enabled,
            registry_admin=(
                settings.registry_admin_enabled
                and detect_state(settings) is not ConfigurationState.MOUNT_CONFIGURED
            ),
        ),
        registry_change=registry_change,
    )


@router.get(
    "/ready",
    responses={200: {"model": ReadinessResponse}, 503: {"model": ReadinessResponse}},
)
async def ready(request: Request) -> JSONResponse:
    """Readiness probe: configuration state + registry/identity/runtime/executables."""
    settings: WebSettings = getattr(request.app.state, "settings", None) or WebSettings()
    state = detect_state(settings)

    registry_status = _check_registry()
    ssh_identity_status = _check_ssh_identity(settings)
    runtime_dir_status = _check_runtime_dir(settings.ssh_control_dir)
    ssh_status = "ok" if shutil.which("ssh") else "missing"
    aws_cli_status = "ok" if shutil.which("aws") else "missing"
    ssm_plugin_status = "ok" if shutil.which("session-manager-plugin") else "missing"

    checks = {
        "registry": registry_status,
        "ssh_identity": ssh_identity_status,
        "runtime_dir": runtime_dir_status,
        "ssh": ssh_status,
        "aws_cli": aws_cli_status,
        "ssm_plugin": ssm_plugin_status,
        # Additive operator-auth posture (012-web-adopt-pairing, FR-013): a
        # constant diagnostic that surfaces the weaker network-restricted mode.
        # It is independent of pairing-session state (dormant/live/post-adoption)
        # so readiness output stays byte-stable across those states (SC-008),
        # and it never gates readiness (not read by required_ok below).
        "operator_auth": _operator_auth_posture(settings),
    }

    # Unconfigured is a *healthy* 200 state (research R11): the container is
    # doing its job — awaiting adoption — and must pass compose healthchecks
    # (SC-006 no-crash-loop). Registry/identity absence is expected here and
    # never gates readiness; missing runtime prerequisites (runtime dir, ssh
    # executable) are still "broken", not "unconfigured" (US2 scenario 5),
    # and fall through to the 503 path below.
    if (
        state is ConfigurationState.UNCONFIGURED
        and runtime_dir_status == "ok"
        and ssh_status == "ok"
    ):
        return JSONResponse(
            status_code=200,
            content={
                "status": "unconfigured",
                "checks": checks,
                "detail": _UNCONFIGURED_DETAIL,
            },
        )

    # aws_cli/ssm_plugin only gate readiness when SSM targets are actually
    # registered; that requires reading the registry contents (deferred to
    # `remo web check`, T051). Here they gate liveness-of-config only via
    # the four checks explicitly required by FR-045: registry, ssh_identity,
    # runtime_dir, ssh.
    required_ok = (
        registry_status == "ok"
        and ssh_identity_status == "ok"
        and runtime_dir_status == "ok"
        and ssh_status == "ok"
    )

    # `broken` keeps today's 503 even when the four probes above happen to
    # pass (e.g. a half-generated service keypair alongside a mounted user
    # identity): unusable configuration is never "ready".
    if required_ok and state is not ConfigurationState.BROKEN:
        return JSONResponse(status_code=200, content={"status": "ready", "checks": checks})

    if state is ConfigurationState.UNCONFIGURED:
        # Only reachable when a runtime prerequisite failed; mask the
        # (expected, non-gating) registry/identity statuses so the detail
        # names the actual problem.
        detail = _not_ready_detail({**checks, "registry": "ok", "ssh_identity": "ok"})
    else:
        detail = _not_ready_detail(checks)
        if detail == "Not ready." and state is ConfigurationState.BROKEN:
            detail = _BROKEN_DETAIL

    return JSONResponse(
        status_code=503,
        content={
            "status": "not_ready",
            "checks": checks,
            "detail": detail,
        },
    )


def _operator_auth_posture(settings: WebSettings) -> str:
    """Label the operator-auth posture for readiness diagnostics (FR-013).

    Derived directly from config (never raises) so readiness is robust: the
    fail-fast for forward-auth-without-a-header lives in app startup, so a
    running service is always in a valid posture.
    """
    mode = settings.operator_auth.strip().lower()
    if mode == "forward":
        return "forward"
    if mode == "none":
        return "network-restricted"
    if mode == "":
        return "unconfigured"
    return "unknown"


def _check_registry() -> str:
    """Registry is "readable" when its containing directory exists.

    Uses the read-only-safe accessor (no ``mkdir`` side effect) so this
    check is safe to run against a read-only-mounted (or entirely absent)
    ``~/.config/remo``. A missing registry *file* with a present directory
    is treated as "ok" (an empty/not-yet-populated registry, not a broken
    mount); a missing *directory* means nothing was mounted at all.
    """
    path = get_known_hosts_path_readonly()
    # `Path.is_dir()`/`Path.exists()` swallow only ENOENT-ish errors and
    # *raise* on EACCES, so probing a registry this process cannot traverse
    # escapes as a PermissionError traceback and the os.access() branch
    # below is never reached. That is a real deployment case, not a corner:
    # bind mounts keep their host ownership, so a host user whose uid isn't
    # 1000 mounting a 0700 ~/.config/remo produces exactly this. Report it
    # as "unreadable" (callers turn that into a 503 / a [FAIL] line with
    # remediation) rather than crashing.
    # os.stat, not Path.exists(): from Python 3.15 `exists()` returns False
    # on EACCES instead of raising, which would read an unreadable registry
    # as an absent one ("ok", zero hosts). stat() tells the two apart on
    # every version: FileNotFoundError is absent, any other OSError is
    # "cannot look".
    try:
        if not stat.S_ISDIR(os.stat(path.parent).st_mode):
            return "missing"
    except (FileNotFoundError, NotADirectoryError):
        return "missing"
    except OSError:
        return "unreadable"
    try:
        os.stat(path)
    except FileNotFoundError:
        return "ok"
    except OSError:
        return "unreadable"
    if not os.access(path, os.R_OK):
        return "unreadable"
    return "ok"


def _check_ssh_identity(settings: WebSettings | None = None) -> str:
    """Best-effort check for a readable SSH private key.

    Checks ``$REMO_WEB_SSH_IDENTITY_FILE`` (explicit override), the service
    keypair under ``<REMO_HOME>/web-identity/`` (011-web-adopt T028 — an
    *adopted* deployment authenticates with its own generated identity, so it
    must pass this probe), and the conventional ``~/.ssh/id_*`` filenames.
    The registry is metadata, not authentication material (see the 503 detail
    message below) — this is a deliberately separate check.
    """
    settings = settings or WebSettings()
    explicit = os.environ.get("REMO_WEB_SSH_IDENTITY_FILE")
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    candidates.append(settings.service_private_key_path)
    ssh_dir = Path.home() / ".ssh"
    candidates.extend(ssh_dir / name for name in _SSH_IDENTITY_CANDIDATES)

    for candidate in candidates:
        try:
            if candidate.is_file() and os.access(candidate, os.R_OK):
                return "ok"
        except OSError:
            continue
    return "missing"


def _check_runtime_dir(control_dir: str) -> str:
    """The SSH ControlMaster socket directory must exist and be writable."""
    path = Path(control_dir)
    if not path.exists():
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            return "not_writable"
    if path.is_dir() and os.access(path, os.W_OK):
        return "ok"
    return "not_writable"


def _not_ready_detail(checks: dict[str, str]) -> str:
    if checks["registry"] != "ok":
        return (
            "Registry is not readable. Mount the Remo registry read-only "
            "(see docs) at the configured REMO_HOME / XDG_CONFIG_HOME path."
        )
    if checks["ssh_identity"] != "ok":
        return (
            "Registry is readable but no SSH identity is mounted. The "
            "registry is metadata, not authentication material. Mount a "
            "private key read-only (see docs)."
        )
    if checks["runtime_dir"] != "ok":
        return (
            "The SSH ControlMaster runtime directory is not writable. "
            "Mount a writable tmpfs at the configured path (default "
            "/run/remo-ssh; see docs)."
        )
    if checks["ssh"] != "ok":
        return "The 'ssh' executable was not found on PATH inside the container."
    return "Not ready."
