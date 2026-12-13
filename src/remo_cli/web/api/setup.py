"""Pairing-gated setup API router (`/api/v1/setup/*`).

011 gated this surface with a static `REMO_WEB_API_TOKEN` bearer. 012
(web-adopt-pairing) replaces that with an ephemeral **pairing code**: the
surface is **dormant** (`404`) unless a live pairing session exists, and it is
authenticated solely by the live code the CLI carries. Enforced for every route
on this router by the `require_pairing_code` dependency (contracts/setup-api.md,
FR-005/FR-006):

- no live pairing session -> ``404 {"detail": "Not Found"}`` on every setup
  route, byte-identical to an unknown route (dormant surface, fail closed).
- live session + correct ``Authorization: Bearer <code>`` -> the route handles
  the request and the session is touched (sliding idle TTL reset). Comparison
  is constant-time (`hmac.compare_digest`, inside the manager).
- live session + absent/wrong/expired-or-rotated code -> the SAME dormant
  ``404`` (never a distinguishable ``401`` that would reveal a session exists,
  FR-006). The presented code is NEVER logged (FR-016).

Business endpoints (contracts/setup-api.md is the normative wire contract;
T011/T012/T013), all inheriting the router-level token dependency:

- ``GET /status`` -- configuration state + identity presence; cheap, pollable.
  Also advertises ``payload_versions`` (specs/015-registry-v2/contracts/
  mirror-payload-v2.md §1) so the workstation can fail fast on version skew.
- ``GET /identity`` -- deployment id + public key; generates the service
  identity on first call when unconfigured (idempotent, FR-002); ``409
  {"reason": "mount_configured"}`` when the deployment is mount-configured.
- ``PUT /registry`` -- the `AdoptionPayload` mirror. Accepts payload v1 (legacy
  colon-shaped fields) AND v2 (registry-file-v2.md hostEntry shape); v1 entries
  are mapped through the same legacy->v2 mapper the CLI migration uses
  (specs/015-registry-v2/contracts/mirror-payload-v2.md §2). Validates
  EVERYTHING before writing anything (FR-019), then applies atomically:
  service known_hosts file first, registry.json (v2) second, any stale legacy
  mirror file removed last (research R9).
- ``POST /verify`` -- JSON wrapper around `web.check.run_checks()` with
  instance checks included (sync route: FastAPI runs it in a threadpool, so
  the ~5s-per-unreachable-instance round-trips never block the event loop).
  Repeatable: a flow may verify, repair, re-PUT and verify again.
- ``POST /end`` -- end the pairing session, returning the surface to dormant
  (FR-007). Explicit rather than a side effect of ``/verify``, which broke the
  push flow's self-heal re-PUT + re-verify (#158).
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from remo_cli.core import registry
from remo_cli.core.config import get_known_hosts_path
from remo_cli.core.web_adopt import known_hosts_lookup_key, ssm_host_key_id
from remo_cli.models.host import KnownHost
from remo_cli.web import check as web_check
from remo_cli.web.api.gating import dormant
from remo_cli.web.config import WebSettings
from remo_cli.web.mirror_meta import read_mirror_meta, record_change
from remo_cli.web.state import (
    ConfigurationState,
    ServiceIdentityError,
    detect_state,
    ensure_service_identity,
    load_service_identity,
)
from remo_cli.web.trust_store import (
    known_hosts_line_error as _known_hosts_line_error,
)
from remo_cli.web.trust_store import (
    line_matches_lookup_key as _line_matches_lookup_key,
)
from remo_cli.web.trust_store import (
    write_lines_atomically as _write_lines_atomically,
)

logger = logging.getLogger("remo_cli.web.setup")

SUPPORTED_PAYLOAD_VERSIONS: list[int] = [1, 2, 3]


def _get_settings(request: Request) -> WebSettings:
    """The app-wide `WebSettings` (set in `create_app()`), like health.py."""
    return getattr(request.app.state, "settings", None) or WebSettings()


# The dormant response (FR-005/FR-006) — the shared `web/api/gating.py` shape.
_dormant = dormant


async def require_pairing_code(request: Request) -> None:
    """Pairing-code gate shared by every setup route (FR-005/FR-006).

    Dormant ``404`` unless a live pairing session exists AND the bearer matches
    the live code. A missing/wrong/expired code is indistinguishable from a
    dormant surface (same ``404``, never a ``401``). On success the session's
    sliding idle TTL is reset. The presented code is never logged (FR-016).
    """
    manager = request.app.state.pairing_manager
    if not manager.is_live():
        raise _dormant()

    header = request.headers.get("authorization", "")
    scheme, _, presented = header.partition(" ")
    if scheme.lower() == "bearer" and manager.authenticate(presented.strip()) is not None:
        return

    # Log the failure with route/method context, never the presented credential.
    client = request.client.host if request.client else "unknown"
    logger.warning(
        "setup API request against no valid pairing code from %s: %s %s",
        client,
        request.method,
        request.url.path,
    )
    raise _dormant()


router = APIRouter(prefix="/setup", dependencies=[Depends(require_pairing_code)])


# ---------------------------------------------------------------------------
# Request/response models (contracts/setup-api.md, mirror-payload-v2.md shapes)
# ---------------------------------------------------------------------------


class LastPush(BaseModel):
    at: str
    workstation: str


class LastChange(BaseModel):
    """The mirror marker's `last_change` descriptor (023): which plane last
    mutated the service registry, and when. `workstation` is the untrusted
    display label a push carried; None for web-origin changes."""

    at: str
    origin: str
    workstation: str | None = None


class SetupStatusResponse(BaseModel):
    state: str
    deployment_id: str | None
    public_key_available: bool
    registry_instances: int
    payload_versions: list[int] = Field(default_factory=lambda: list(SUPPORTED_PAYLOAD_VERSIONS))
    #: Mirror-identity marker (017); omitted when no mirror has ever been applied.
    mirror_generation: int | None = None
    last_push: LastPush | None = None
    #: Which plane last changed the registry (023); omitted pre-023 markers.
    last_change: LastChange | None = None


class IdentityResponse(BaseModel):
    deployment_id: str
    public_key: str


class RegistryEntryV1In(BaseModel):
    """One v1 `AdoptionPayload.registry` entry -- the legacy colon-shaped fields."""

    type: str
    name: str
    host: str
    user: str
    instance_id: str = ""
    access_mode: str = ""
    region: str = ""


class AdoptionPayloadV1In(BaseModel):
    """v1 `PUT /registry` body (accepted for backward compatibility, FR-022)."""

    version: int
    registry: list[RegistryEntryV1In]
    host_keys: dict[str, list[str]] = Field(default_factory=dict)


class RegistryEntryV2In(BaseModel):
    """One v2 hostEntry -- exact schema from registry-file-v2.md.

    ``extra="allow"`` so the per-type nested object (``incus``/``proxmox``/
    ``aws``/``ssh``, keyed by ``type``) round-trips without a dedicated
    sub-model per type; shape is validated by :func:`registry.entry_to_known_host`.
    """

    model_config = ConfigDict(extra="allow")

    type: str
    name: str
    host: str
    user: str
    access: str


class AdoptionPayloadV2In(BaseModel):
    """v2 `PUT /registry` body (canonical; what an upgraded CLI sends)."""

    version: int
    registry: list[RegistryEntryV2In]
    host_keys: dict[str, list[str]] = Field(default_factory=dict)
    ssm_host_keys: dict[str, list[str]] = Field(default_factory=dict)


class AdoptionPayloadV3In(AdoptionPayloadV2In):
    """v3 `PUT /registry` body (023, `remo web sync`): v2 + an optimistic-
    concurrency precondition. `base_generation` is the mirror generation the
    workstation's merge was computed against; a mismatch is a 409
    `generation_conflict` with the prior mirror left fully intact.

    v1/v2 stay accepted unconditionally — that IS the deprecated
    `remo web push` force path (supersedes specs/017 research.md R4 for v3
    only)."""

    base_generation: int = Field(ge=0)


class RegistryReadResponse(BaseModel):
    """`GET /setup/registry` (023): the service's registry as a sync source.

    `registry` carries known-type entries in the registry-file-v2.md hostEntry
    shape; unknown-type raw entries are omitted (opaque to sync — each side
    preserves its own verbatim). `host_keys` regroups the flat service trust
    file by registered instance name (sound: every stored line is
    ssh-keyscan-sourced, never hashed); unmatched lines are omitted."""

    entry_version: int = 2
    registry: list[dict[str, Any]]
    host_keys: dict[str, list[str]]
    mirror_generation: int
    last_change: LastChange | None = None


class RegistryApplyResponse(BaseModel):
    applied: bool
    registry_instances: int
    host_key_instances: int
    #: Generation just written to the mirror-identity marker (017); omitted if
    #: the marker write failed (the registry apply still succeeded).
    mirror_generation: int | None = None


class VerifyCheckOut(BaseModel):
    name: str
    passed: bool
    detail: str
    remediation: str | None = None
    #: Machine-readable error code for instance checks (023); the CLI prefers
    #: this over string-matching `detail`, falling back for older services.
    code: str | None = None


class VerifyResponse(BaseModel):
    results: list[VerifyCheckOut]
    all_passed: bool


class SetupEndResponse(BaseModel):
    #: Always true — ending is idempotent, so "there was nothing to end" and
    #: "a live session was ended" are the same successful outcome.
    ended: bool = True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _last_change_from_meta(meta: dict[str, Any] | None) -> LastChange | None:
    """Parse the marker's `last_change` (023); None for pre-023/absent markers."""
    if meta is None:
        return None
    raw = meta.get("last_change")
    if not isinstance(raw, dict):
        return None
    workstation = raw.get("workstation")
    return LastChange(
        at=str(raw.get("at", "")),
        origin=str(raw.get("origin", "")),
        workstation=str(workstation) if isinstance(workstation, str) else None,
    )


def _registry_write_lock(request: Request) -> threading.Lock:
    """The app-wide lock making the v3 generation check atomic with the apply.

    Setup routes are sync (threadpool), so a plain `threading.Lock` is the
    right primitive. Shared with the registry-admin mutators via `app.state`
    (created in `create_app`; lazily here for bare test apps).
    """
    lock = getattr(request.app.state, "registry_write_lock", None)
    if lock is None:
        lock = threading.Lock()
        request.app.state.registry_write_lock = lock
    return lock


def _mount_configured_response() -> JSONResponse:
    return JSONResponse(status_code=409, content={"reason": "mount_configured"})


def _invalid_payload(detail: str) -> JSONResponse:
    """422 with an actionable *detail* (contracts/setup-api.md).

    The detail is deliberately specific -- the CLI surfaces it verbatim as
    ``PayloadRejectedError``, and it is the only thing telling the operator
    which entry of their own registry the service refused.

    CodeQL flags this as ``py/stack-trace-exposure`` because two of the four
    call sites derive *detail* from a caught exception. That reading fails on
    both prongs, so the alert is dismissed rather than coded around:

    * It is not a stack trace. The ``ValidationError`` branch joins only
      ``loc`` and ``msg`` from :meth:`pydantic.ValidationError.errors` -- never
      ``input``, ``__traceback__``, or ``repr`` -- and
      ``RegistryValidationError`` carries a hand-written message. Both describe
      the caller's own submitted fields ("control characters", "fewer than 3
      fields"); neither can reach a path or any service-side internal.
    * There is no external user. Every route on this router sits behind
      ``Depends(require_pairing_code)``; without a live code the whole surface
      is a uniform 404, so reaching this response already requires the
      operator's own single-use pairing secret.

    Degrading the message to satisfy the query would cost the operator the one
    diagnostic that makes a rejected push fixable. ``test_setup_api.py``'s
    ``test_put_registry_invalid_payload_writes_nothing`` pins the shape.
    """
    return JSONResponse(
        status_code=422, content={"reason": "invalid_payload", "detail": detail}
    )


def _unsupported_payload_version(version: Any) -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={
            "error": {
                "code": "unsupported_payload_version",
                "supported": list(SUPPORTED_PAYLOAD_VERSIONS),
                "received": version,
            }
        },
    )


def _map_v1_entries(entries: list[RegistryEntryV1In]) -> tuple[list[KnownHost], str | None]:
    """Map v1 entries through the shared legacy->v2 mapper (data-model.md §4)."""
    hosts: list[KnownHost] = []
    for index, entry in enumerate(entries):
        for field_name in ("type", "name", "host", "user"):
            if not getattr(entry, field_name).strip():
                return [], f"registry[{index}]: field {field_name!r} must be non-empty"
        v2_entry = registry.legacy_fields_to_entry(
            entry.type,
            entry.name,
            entry.host,
            entry.user,
            entry.instance_id,
            entry.access_mode,
            entry.region,
        )
        known_host = registry.entry_to_known_host(v2_entry)
        if known_host is None:
            return [], f"registry[{index}]: unrecognized type {entry.type!r}"
        hosts.append(known_host)
    return hosts, None


def _map_v2_entries(entries: list[RegistryEntryV2In]) -> tuple[list[KnownHost], str | None]:
    hosts: list[KnownHost] = []
    for index, entry in enumerate(entries):
        raw = entry.model_dump()
        known_host = registry.entry_to_known_host(raw)
        if known_host is None:
            return [], f"registry[{index}]: does not match the expected hostEntry shape"
        hosts.append(known_host)
    return hosts, None


def _validate_host_keys(
    hosts: list[KnownHost], host_keys: dict[str, list[str]]
) -> str | None:
    names = {h.name for h in hosts}
    ssm_names = {h.name for h in hosts if h.access_mode == "ssm"}
    for name, lines in host_keys.items():
        if name not in names:
            return f"host_keys entry {name!r} does not reference any registry entry"
        if name in ssm_names:
            return f"host_keys entry {name!r} references an SSM-access instance (FR-012)"
        for line_index, line in enumerate(lines):
            error = _known_hosts_line_error(line)
            if error is not None:
                return f"host_keys[{name!r}][{line_index}]: {error}"
    return None


def _validate_ssm_host_keys(
    hosts: list[KnownHost], pins: dict[str, list[str]]
) -> str | None:
    identities = {ssm_host_key_id(host) for host in hosts}
    for identity, lines in pins.items():
        if identity not in identities:
            return "ssm_host_keys must reference an SSM instance ID in the registry"
        for line in lines:
            fields = line.split()
            if (
                "\n" in line
                or "\r" in line
                or not fields
                or fields[0] != identity
                or _known_hosts_line_error(line) is not None
            ):
                return "ssm_host_keys must contain a plain known_hosts line for its instance ID"
    return None


def _apply_payload(
    hosts: list[KnownHost],
    host_keys: dict[str, list[str]],
    settings: WebSettings,
    workstation: str,
    *,
    ssm_host_keys: dict[str, list[str]],
) -> int | None:
    """Ordered, crash-convergent apply (contracts/mirror-payload-v2.md §3):

    1. service trust file (``web-identity/known_hosts``) -- unchanged from today.
    2. ``registry.json`` (v2) via :func:`core.registry.replace_registry`.
    3. remove any legacy ``known_hosts`` mirror file left from a pre-upgrade
       push (service-owned replaceable state, not user data).
    4. write the mirror-identity marker (017): ``generation + 1``, best-effort.

    A crash mid-sequence leaves a readable superset; re-push converges.

    Returns the newly-written mirror generation, or ``None`` when only the
    marker write failed (the registry apply already succeeded; the marker is
    advisory, so its failure must not fail the request -- contracts/
    setup-status-marker.md "Failure & precedence").
    """
    known_hosts_lines: list[str] = []
    for host in hosts:
        for line in host_keys.get(host.name, []):
            known_hosts_lines.append(line.strip())

    identity_dir = settings.web_identity_dir
    identity_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    incoming_ids = {identity for host in hosts if (identity := ssm_host_key_id(host))}
    if incoming_ids.difference(ssm_host_keys):
        previous_ids = {
            ssm_host_key_id(host) for host in registry.read_registry(readonly=True).hosts
        }
        preserve = incoming_ids.intersection(previous_ids).difference(ssm_host_keys)
        try:
            previous_lines = settings.service_known_hosts_path.read_text().splitlines()
        except FileNotFoundError:
            previous_lines = []
        for line in previous_lines:
            fields = line.split()
            if fields and fields[0] in preserve and _known_hosts_line_error(line) is None:
                known_hosts_lines.append(line)
    for lines in ssm_host_keys.values():
        known_hosts_lines.extend(line.strip() for line in lines)
    _write_lines_atomically(settings.service_known_hosts_path, known_hosts_lines)

    registry.replace_registry(hosts, allow_empty=True)

    get_known_hosts_path().unlink(missing_ok=True)

    # The mirror-identity marker is the strictly-final, advisory step: it runs
    # only after a successful registry write, and its own failure is swallowed
    # (inside record_change).
    return record_change(settings, origin="push", workstation=workstation)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get("/status", response_model=SetupStatusResponse, response_model_exclude_none=True)
def get_status(request: Request) -> SetupStatusResponse:
    """`GET /api/v1/setup/status` -- service mode + identity presence. Cheap.

    Also surfaces the mirror-identity marker (017) when a mirror has ever been
    applied; a missing/unreadable marker omits both fields (``exclude_none``),
    so a never-pushed service stays byte-identical to a pre-017 response.
    """
    settings = _get_settings(request)
    identity = load_service_identity(settings)  # no side effects
    registry_instances = len(registry.read_registry(readonly=True).hosts)

    mirror_generation: int | None = None
    last_push: LastPush | None = None
    meta = read_mirror_meta(settings)
    if meta is not None and isinstance(meta.get("generation"), int):
        mirror_generation = meta["generation"]
        raw_last = meta.get("last_push")
        if isinstance(raw_last, dict):
            last_push = LastPush(
                at=str(raw_last.get("at", "")),
                workstation=str(raw_last.get("workstation", "unknown")),
            )

    return SetupStatusResponse(
        state=detect_state(settings).value,
        deployment_id=(identity.deployment_id or None) if identity else None,
        public_key_available=identity is not None,
        registry_instances=registry_instances,
        payload_versions=list(SUPPORTED_PAYLOAD_VERSIONS),
        mirror_generation=mirror_generation,
        last_push=last_push,
        last_change=_last_change_from_meta(meta),
    )


@router.get("/identity", response_model=IdentityResponse)
def get_identity(request: Request) -> IdentityResponse | JSONResponse:
    """`GET /api/v1/setup/identity` -- deployment id + public key.

    A mount-configured service has no service identity to authorize -> 409
    (FR-017). Otherwise the identity is generated on first call when absent
    (idempotent: an existing keypair is loaded, NEVER regenerated, FR-002).
    """
    settings = _get_settings(request)
    if detect_state(settings) is ConfigurationState.MOUNT_CONFIGURED:
        return _mount_configured_response()
    try:
        identity = ensure_service_identity(settings)
    except ServiceIdentityError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return IdentityResponse(deployment_id=identity.deployment_id, public_key=identity.public_key)


@router.get(
    "/registry", response_model=RegistryReadResponse, response_model_exclude_none=True
)
def get_registry_route(request: Request) -> RegistryReadResponse | JSONResponse:
    """`GET /api/v1/setup/registry` (023) -- the sync source for `remo web sync`.

    Known-type entries in hostEntry (v2) shape, plus the service trust file
    regrouped per instance name, plus the mirror generation the workstation
    must echo back as `PUT` v3's `base_generation`. Advertising payload
    version 3 on `/setup/status` is the capability signal for this route --
    the CLI never probes it (an old service's 404 is indistinguishable from a
    dormant surface).
    """
    settings = _get_settings(request)
    if detect_state(settings) is ConfigurationState.MOUNT_CONFIGURED:
        return _mount_configured_response()

    # The whole read runs under the shared write lock so the response is a
    # CONSISTENT snapshot: reading the entries before the marker without it
    # could pair pre-mutation entries with a post-mutation generation, and a
    # sync built on that GET would pass the v3 base_generation check while
    # merging against stale state — the exact lost update the generation
    # mechanism exists to prevent. (Reads are fast; writers hold this lock
    # only for sub-second mutations.)
    with _registry_write_lock(request):
        view = registry.read_registry(readonly=True)
        entries = [registry.known_host_to_entry(h) for h in view.hosts]

        # Regroup the flat trust file: each line's hosts field is matched
        # against every direct-access entry's lookup key (bare host for :22,
        # [host]:port otherwise -- exactly what ssh-keyscan wrote). Unmatched
        # lines omitted.
        lookup_to_name = {
            known_hosts_lookup_key(h.host, h.ssh_port): h.name
            for h in view.hosts
            if h.access_mode != "ssm"
        }
        host_keys: dict[str, list[str]] = {}
        try:
            trust_lines = settings.service_known_hosts_path.read_text().splitlines()
        except OSError:
            trust_lines = []
        for line in trust_lines:
            for lookup_key, name in lookup_to_name.items():
                if _line_matches_lookup_key(line, lookup_key):
                    host_keys.setdefault(name, []).append(line)
                    break

        meta = read_mirror_meta(settings)
        mirror_generation = 0
        if meta is not None and isinstance(meta.get("generation"), int):
            mirror_generation = meta["generation"]

    return RegistryReadResponse(
        entry_version=2,
        registry=entries,
        host_keys=host_keys,
        mirror_generation=mirror_generation,
        last_change=_last_change_from_meta(meta),
    )


@router.put(
    "/registry", response_model=RegistryApplyResponse, response_model_exclude_none=True
)
def put_registry(
    request: Request, body: dict[str, Any], allow_empty: bool = False
) -> RegistryApplyResponse | JSONResponse:
    """`PUT /api/v1/setup/registry` -- apply the adoption mirror atomically.

    Accepts payload v1 (legacy fields, mapped through the shared legacy->v2
    mapper) and v2 (registry-file-v2.md hostEntry shape); always stores v2
    (FR-020/FR-022). Validates the FULL payload before writing anything
    (FR-019); a mount-configured deployment is read-only via this API (409,
    FR-017); an empty registry requires the explicit ``allow_empty=true``
    opt-out (defense-in-depth for the CLI-side FR-016 guard); an unsupported
    ``version`` is rejected with the prior mirror left completely intact
    (400 ``unsupported_payload_version``, FR-021).
    """
    settings = _get_settings(request)
    if detect_state(settings) is ConfigurationState.MOUNT_CONFIGURED:
        return _mount_configured_response()

    version = body.get("version")
    if version not in SUPPORTED_PAYLOAD_VERSIONS:
        return _unsupported_payload_version(version)

    base_generation: int | None = None
    ssm_host_keys: dict[str, list[str]] = {}
    try:
        if version == 1:
            payload_v1 = AdoptionPayloadV1In.model_validate(body)
            hosts, error = _map_v1_entries(payload_v1.registry)
            host_keys = payload_v1.host_keys
        elif version == 2:
            payload_v2 = AdoptionPayloadV2In.model_validate(body)
            hosts, error = _map_v2_entries(payload_v2.registry)
            host_keys = payload_v2.host_keys
            ssm_host_keys = payload_v2.ssm_host_keys
        else:
            payload_v3 = AdoptionPayloadV3In.model_validate(body)
            hosts, error = _map_v2_entries(payload_v3.registry)
            host_keys = payload_v3.host_keys
            ssm_host_keys = payload_v3.ssm_host_keys
            base_generation = payload_v3.base_generation
    except ValidationError as exc:
        detail = "; ".join(
            f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}"
            for err in exc.errors()
        )
        return _invalid_payload(detail or "malformed payload")

    if error is not None:
        return _invalid_payload(error)

    if not hosts and not allow_empty:
        return JSONResponse(status_code=422, content={"reason": "empty_registry"})

    try:
        registry.validate_hosts(hosts)
    except registry.RegistryValidationError as exc:
        return _invalid_payload(str(exc))

    host_keys_error = _validate_host_keys(hosts, host_keys) or _validate_ssm_host_keys(
        hosts, ssm_host_keys
    )
    if host_keys_error is not None:
        return _invalid_payload(host_keys_error)

    # Optional untrusted display label read from the RAW body (the pydantic
    # payload models drop extra fields). Stored verbatim, never acted on.
    raw_workstation = body.get("workstation")
    workstation = raw_workstation if isinstance(raw_workstation, str) else "unknown"

    # v3's generation check must be atomic with the apply (two concurrent
    # syncs, or a sync racing a console-side change). v1/v2 take the lock too
    # so an unconditional force-push serializes with a checked sync instead of
    # interleaving with it.
    with _registry_write_lock(request):
        if base_generation is not None:
            meta = read_mirror_meta(settings)
            current_generation = 0
            if meta is not None and isinstance(meta.get("generation"), int):
                current_generation = meta["generation"]
            if base_generation != current_generation:
                conflict_change = _last_change_from_meta(meta)
                return JSONResponse(
                    status_code=409,
                    content={
                        "reason": "generation_conflict",
                        "current_generation": current_generation,
                        "last_change": (
                            conflict_change.model_dump() if conflict_change else None
                        ),
                    },
                )
        try:
            mirror_generation = _apply_payload(
                hosts, host_keys, settings, workstation, ssm_host_keys=ssm_host_keys
            )
        except (OSError, registry.RegistryError) as exc:
            # OSError: a filesystem write failed. RegistryError: a lock timeout
            # (RegistryBusyError) or an unreadable/newer-version registry.json on
            # the service volume -- either way a clean 500, never an uncaught
            # traceback (the hosts themselves were already validated above).
            logger.error("registry apply failed: %s", exc)
            raise HTTPException(status_code=500, detail="failed to apply registry") from exc

    uploaded_key_count = len(host_keys) + sum(bool(lines) for lines in ssm_host_keys.values())
    logger.info(
        "adoption mirror applied (payload v%d): %d registry entries, %d instances with host keys",
        version,
        len(hosts),
        uploaded_key_count,
    )
    return RegistryApplyResponse(
        applied=True,
        registry_instances=len(hosts),
        host_key_instances=uploaded_key_count,
        mirror_generation=mirror_generation,
    )


@router.post("/verify", response_model=VerifyResponse)
def post_verify(request: Request) -> VerifyResponse:
    """`POST /api/v1/setup/verify` -- the existing check pass, as JSON.

    Thin wrapper over `web.check.run_checks()` (research R4: verify reuses
    the check module, never duplicates it), instance round-trips included.
    Deliberately a sync route: FastAPI executes it in a threadpool, so the
    up-to-~5s-per-unreachable-instance runtime never blocks the event loop.

    Verify is repeatable and does NOT end the pairing session. It used to
    (it was the flow's last authenticated step), but the push flow's
    self-heal pass re-PUTs the mirror and re-verifies *after* that first
    verify, and both calls hit the now-dormant surface as a 404 — the repair
    never landed and the local push cache was never written (#158). Ending is
    now the client's explicit call: `POST /setup/end`.
    """
    settings = _get_settings(request)
    results = web_check.run_checks(settings, include_instances=True)

    return VerifyResponse(
        results=[
            VerifyCheckOut(
                name=result.name,
                passed=result.passed,
                detail=result.detail,
                remediation=result.remediation,
                code=result.code,
            )
            for result in results
        ],
        all_passed=web_check.all_passed(results),
    )


@router.post("/end", response_model=SetupEndResponse)
def post_end(request: Request) -> SetupEndResponse:
    """`POST /api/v1/setup/end` -- end the pairing session (FR-007).

    The explicit close the CLI calls once its flow has succeeded, returning the
    setup surface to dormant. Previously `POST /verify` ended the session as a
    side effect, which broke the push flow's self-heal re-PUT + re-verify
    (#158); ending is now a step of its own, so any number of setup calls may
    precede it.

    Idempotent: ending an already-ended session is a no-op — though a second
    call from the *same* client sees the dormant 404 from the router gate, since
    its code is no longer live. The CLI treats that as success.

    This lives on the setup router (not the browser-only `/api/v1/pairing/*`
    control plane) deliberately: it is pairing-code-authenticated like the rest
    of the flow, and only `/api/v1/setup/*` is exempt from the Origin allowlist,
    which every Origin-less CLI request needs.
    """
    request.app.state.pairing_manager.end()
    return SetupEndResponse(ended=True)
