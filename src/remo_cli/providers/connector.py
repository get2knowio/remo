"""SSM connector business logic: launcher (`attach`), the shipped document
(`document`/`document_name`), enrollment lifecycle (`enroll`/`status`/
`unenroll`), and the pure helpers enrollment needs
(specs/025-ssm-connector, contracts/cli.md).

No Click, no `sys.exit` (Constitution I/III) — every refusal is a
`core.errors` exception (enrollment/status/unenroll) or a printed
`remo-connector-error:` line + `int` return (the launcher, per contracts/
cli.md's own contract, which IS this feature's error-line surface — see
research R3 for why the launcher does not raise through `provider_command`
like every other command here). No `remo_cli.web` import.
"""

from __future__ import annotations

import importlib.resources
import json
import os
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from enum import StrEnum

import remo_cli
from remo_cli.core.ansible_runner import run_playbook
from remo_cli.core.connector import (
    DOCUMENT_NAME,
    DOCUMENT_VERSION,
    FIRST_RELEASE_WITH_CONNECTOR_INSTALL_CONTRACT,
    LAST_RELEASE_WITHOUT_CONNECTOR_INSTALL_CONTRACT,
    LAUNCHER_PATH,
    RUN_AS_USER_DEFAULT,
    SSH_HOST_KEY_POLICY,
    STATE_DIR_DEFAULT,
    ConnectorRefusal,
    ErrorCode,
    connector_attach_argv,
    decode_target,
    format_error_line,
    load_document_text,
    load_exposure,
    release_predates_contract,
    state_dir,
)
from remo_cli.core.errors import OperationFailedError, PreconditionError, UserAbortedError
from remo_cli.core.host_access import get_host_access
from remo_cli.core.install_record import InstallOrigin, detect_origin, load_record
from remo_cli.core.known_hosts import get_known_hosts
from remo_cli.core.registry import RegistryError, known_host_to_entry
from remo_cli.core.ssh import build_ssh_base_cmd, build_ssh_opts
from remo_cli.core.validation import validate_project_name, validate_region
from remo_cli.core.version import ReleaseLookupError, ReleaseWheel, get_release_cli_wheel
from remo_cli.models.host import KnownHost

#: The Session-Manager-assigned user a session runs as when the account
#: owner has NOT configured Run As — the backstop the launcher refuses
#: under (FR-007, research R10).
_SSM_UNCONFIGURED_RUN_AS_USER = "ssm-user"

# NOTE: exposure.json is deliberately NOT in this list. Its absence is a
# valid, expected "nothing exposed yet" state handled by load_exposure()
# itself (default deny -> not-exposed, matching data-model.md E2 and the
# spec's "empty or missing exposure file" acceptance scenario) — these three
# are enrollment artifacts that must always exist post-enrollment, so their
# absence really does mean a broken/incomplete install.
_REQUIRED_STATE_FILES = ("registry.json", "id_ed25519", "known_hosts")


# ---------------------------------------------------------------------------
# US1/US2: the launcher
# ---------------------------------------------------------------------------


def attach(raw_target: str) -> int:
    """Launcher entry point invoked by the `remo-attach` session document.

    Order (contracts/cli.md): run-as -> ssh on PATH -> decode/validate the
    target -> state dir readable -> host in the connector registry ->
    pair exposed -> exec. Any failure before exec prints exactly one
    `remo-connector-error: <code> <message>` line to stdout and returns 1;
    on success this function `os.execvp`s and never returns.
    """
    try:
        argv = _prepare_attach_argv(raw_target)
    except ConnectorRefusal as refusal:
        print(format_error_line(refusal.code, refusal.message), flush=True)
        return 1
    except Exception as exc:  # noqa: BLE001 - FR-011: one error line, never a traceback
        # Anything unforeseen while reading the connector's own state must
        # still honor the one-line contract on the caller's PTY; the message
        # names the state dir (what to fix) and the exception type only.
        print(
            format_error_line(
                ErrorCode.CONFIG_UNREADABLE,
                f"unexpected {type(exc).__name__} while reading connector state at "
                f"{state_dir()}; re-run 'remo connector enroll'",
            ),
            flush=True,
        )
        return 1

    os.execvp(argv[0], argv)
    return 1  # pragma: no cover - os.execvp never returns on success


def _prepare_attach_argv(raw_target: str) -> list[str]:
    _check_run_as()
    if shutil.which("ssh") is None:
        raise ConnectorRefusal(
            ErrorCode.SSH_MISSING,
            "no 'ssh' executable found on PATH; install openssh-client on the connector",
        )

    target = decode_target(raw_target)

    state = state_dir()
    os.environ["REMO_HOME"] = str(state)

    for filename in _REQUIRED_STATE_FILES:
        path = state / filename
        if not path.is_file() or not os.access(path, os.R_OK):
            raise ConnectorRefusal(
                ErrorCode.CONFIG_UNREADABLE,
                f"{path} is missing or unreadable; re-run 'remo connector enroll'",
            )

    try:
        host = next((h for h in get_known_hosts() if h.name == target.host), None)
    except RegistryError as exc:
        raise ConnectorRefusal(
            ErrorCode.CONFIG_UNREADABLE,
            f"connector registry at {state / 'registry.json'} is unreadable: {exc}",
        ) from exc

    exposure = load_exposure(state / "exposure.json")
    if host is None or not exposure.is_exposed(target.host, target.project):
        # Deliberately does not name the host/project (spec edge case): the
        # only thing a caller may learn is exposed-or-not, never whether the
        # host exists in the registry.
        raise ConnectorRefusal(
            ErrorCode.NOT_EXPOSED,
            "that host/project pair is not exposed on this connector; the operator can "
            "add it with: remo connector expose <connector> HOST/PROJECT",
        )

    return connector_attach_argv(host, target.project, state)


def _effective_user() -> str:
    """Name of the EFFECTIVE uid — never ``$USER``/``$LOGNAME`` (which
    `getpass.getuser` prefers), since a session's environment may be
    inherited from the agent rather than reflect the uid it runs as."""
    try:
        return pwd.getpwuid(os.geteuid()).pw_name
    except KeyError:
        return str(os.geteuid())


def _check_run_as() -> None:
    user = _effective_user()
    if os.geteuid() == 0 or user == _SSM_UNCONFIGURED_RUN_AS_USER:
        raise ConnectorRefusal(
            ErrorCode.RUN_AS_NOT_IN_EFFECT,
            f"session is running as '{user}'; enable Session Manager Run As for user "
            f"'{RUN_AS_USER_DEFAULT}' (preference or SSMSessionRunAs tag)",
        )


# ---------------------------------------------------------------------------
# US4: the shipped document
# ---------------------------------------------------------------------------


def document() -> int:
    """Print the shipped `remo-attach` document byte-for-byte and return 0."""
    sys.stdout.write(load_document_text())
    return 0


def document_name() -> str:
    return DOCUMENT_NAME


# ---------------------------------------------------------------------------
# US3: enrollment lifecycle — pure helpers
# ---------------------------------------------------------------------------


def parse_expose(values: tuple[str, ...], *, what: str = "--expose") -> dict[str, list[str]]:
    """Parse repeated ``--expose HOST/PROJECT`` values into ``{host: [project, ...]}``.

    Splits on the LAST ``/`` (a project name never contains one, but a
    host name may, e.g. ``proxmox-1/dev`` — data-model.md E7). Raises
    :class:`PreconditionError` for a malformed value or an invalid project
    name; never calls the playbook (pre-flight, contracts/cli.md). *what*
    names the value in those messages (``remo connector expose`` passes
    ``HOST/PROJECT``, its positional argument).
    """
    exposed: dict[str, list[str]] = {}
    for value in values:
        if "/" not in value:
            raise PreconditionError(f"invalid {what} value '{value}': expected HOST/PROJECT")
        host, _, project = value.rpartition("/")
        if not host or not project:
            raise PreconditionError(
                f"invalid {what} value '{value}': both HOST and PROJECT are required"
            )
        try:
            validate_project_name(project)
        except ValueError as exc:
            raise PreconditionError(f"invalid project in {what} '{value}': {exc}") from exc
        projects = exposed.setdefault(host, [])
        if project not in projects:
            projects.append(project)
    return exposed


def _exposable_hosts(
    exposures: dict[str, list[str]], all_hosts: list[KnownHost], *, what: str = "--expose"
) -> list[KnownHost]:
    """The registry entries behind *exposures*' hosts, refusing any host a
    connector cannot reach directly (unknown, SSM-only, or this machine)."""
    exposed_hosts: list[KnownHost] = []
    for host_name in exposures:
        entry = next((h for h in all_hosts if h.name == host_name), None)
        if entry is None:
            raise PreconditionError(
                f"{what} names unknown host '{host_name}'; register it first with 'remo add' "
                "(or a provider create/sync)"
            )
        if entry.access_mode == "ssm":
            raise PreconditionError(
                f"{what} host '{host_name}' is reachable only via AWS SSM; exposed hosts must "
                "be directly reachable from the connector"
            )
        if not get_host_access(entry).remote:
            # The local host: its address is `localhost` — from the connector
            # that is the connector itself (spec 029: it is never reached over
            # SSH). Asked of the access seam, not a type literal (Principle II).
            raise PreconditionError(
                f"{what} host '{host_name}' is this machine's local host; it cannot be "
                "reached from a connector"
            )
        exposed_hosts.append(entry)
    return exposed_hosts


def _connection_vars(host: KnownHost) -> dict[str, str]:
    """Derive ``host``/``user``/``port``/``identity``/``common_args`` from
    :func:`core.ssh.build_ssh_opts`, so a connector reaches an exposed host
    (or reaches the connector itself, from the operator's workstation)
    exactly as `remo shell` would — no `host.type` branching (Constitution II).
    """
    import shlex as _shlex

    ssh_opts, ssh_target = build_ssh_opts(host)
    user, _, address = ssh_target.partition("@")

    port = str(host.ssh_port)
    identity = ""
    common_args: list[str] = []
    i = 0
    while i < len(ssh_opts):
        opt, value = ssh_opts[i], ssh_opts[i + 1] if i + 1 < len(ssh_opts) else ""
        if opt == "-o" and value.startswith("Port="):
            port = value.split("=", 1)[1]
        elif opt == "-o" and value.startswith("IdentityFile="):
            # Surfaced separately (ansible_ssh_private_key_file) so the
            # operator's workstation reaches the host with exactly the key
            # `remo shell` would use — including the $REMO_SSH_IDENTITY_FILE
            # fallback build_ssh_opts applies, not just the registry value.
            identity = value.split("=", 1)[1]
        elif opt == "-o" and (
            value.startswith("IdentitiesOnly=") or value.startswith("UserKnownHostsFile=")
        ):
            # The connector uses its OWN identity/known-hosts (R9/E5).
            pass
        else:
            common_args.extend([opt, value] if value else [opt])
        i += 2

    return {
        "host": address,
        "user": user,
        "port": port,
        "identity": identity,
        "common_args": _shlex.join(common_args),
    }


def _connection_extra_vars(conn: dict[str, str]) -> dict[str, str]:
    """The ``remo_ssh_*`` extra-vars both connector playbooks take, as a dict
    for a JSON ``-e @file`` (never ``-e key=value`` — see :func:`enroll`)."""
    extra = {
        "remo_ssh_host": conn["host"],
        "remo_ssh_user": conn["user"],
        "remo_ssh_port": conn["port"],
    }
    if conn["identity"]:
        extra["remo_ssh_identity"] = conn["identity"]
    if conn["common_args"]:
        extra["remo_ssh_common_args"] = conn["common_args"]
    return extra


def build_connector_registry_json(exposed: list[KnownHost], connector_name: str) -> str:
    """Serialize *exposed* hosts as a v2 registry document for the connector
    (data-model.md E5): every exposed host becomes a ``type: ssh`` entry
    addressed directly, using the connector's own identity. The connector
    itself (self-target) is addressed at ``localhost``.
    """
    entries = []
    for host in exposed:
        conn = _connection_vars(host)
        address = "localhost" if host.name == connector_name else conn["host"]
        entry_host = KnownHost(
            type="ssh",
            name=host.name,
            host=address,
            user=conn["user"],
            instance_id=conn["port"],
            access_mode="direct",
            region="/var/lib/remo-connector/id_ed25519",
        )
        entries.append(known_host_to_entry(entry_host))
    entries.sort(key=lambda e: (str(e.get("type", "")), str(e.get("name", ""))))
    doc = {"version": 2, "hosts": entries}
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------------------
# US3: enrollment lifecycle — enroll / status / unenroll
# ---------------------------------------------------------------------------


#: Fixed remote command for the registration probe (spec 037 contracts/
#: connector-enroll.md): exactly one token on stdout, nothing interpolated.
REGISTRATION_PROBE_COMMAND = (
    "if sudo -n true 2>/dev/null; then "
    "if sudo -n test -e /var/lib/amazon/ssm/registration; "
    "then echo REGISTERED; else echo UNREGISTERED; fi; "
    "else echo NOSUDO; fi"
)
REGISTRATION_PROBE_TIMEOUT_S = 30.0

_SOURCE_PIN_EXAMPLE = "'remo-cli @ git+https://github.com/get2knowio/remo@<ref>'"


class RegistrationState(StrEnum):
    """Whether the connector already holds an SSM registration (data-model.md)."""

    REGISTERED = "REGISTERED"
    UNREGISTERED = "UNREGISTERED"


@dataclass(frozen=True)
class EnrollPlan:
    """Everything `enroll` validated and resolved before any input is read
    or any automation runs (spec 037 research R11)."""

    name: str
    activation_id: str
    region: str
    run_as_user: str
    remo_version: str | None
    remo_source: str | None
    release_wheel: ReleaseWheel | None
    connector_host: KnownHost
    exposures: dict[str, list[str]]
    exposed_hosts: list[KnownHost]
    registration: RegistrationState

    @property
    def needs_code(self) -> bool:
        """An activation code is single-use: only an unregistered node needs one."""
        return self.registration is RegistrationState.UNREGISTERED


def registration_state(host: KnownHost) -> RegistrationState:
    """Ask the connector host whether it is already registered.

    Anything but one of the two state tokens — passwordless sudo missing,
    other output, an ssh failure or a timeout — is a refusal, so enrollment
    never guesses whether to ask for a secret.
    """
    argv = get_host_access(host).probe_argv(host, REGISTRATION_PROBE_COMMAND)
    try:
        result = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=REGISTRATION_PROBE_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        raise PreconditionError(
            f"Cannot determine whether '{host.name}' is registered: no answer within "
            f"{REGISTRATION_PROBE_TIMEOUT_S:.0f}s. Check that 'remo shell {host.name}' works."
        ) from exc
    except OSError as exc:
        raise PreconditionError(
            f"Cannot determine whether '{host.name}' is registered: {exc}"
        ) from exc
    token = result.stdout.strip() if result.returncode == 0 else ""
    if token == "NOSUDO":
        raise PreconditionError(
            f"Enrollment needs passwordless sudo on '{host.name}' for its SSH user; "
            "configure it and re-run"
        )
    try:
        return RegistrationState(token)
    except ValueError:
        detail = (result.stderr or result.stdout).strip().splitlines()
        reason = detail[-1] if detail else f"ssh exited {result.returncode}"
        raise PreconditionError(
            f"Cannot determine whether '{host.name}' is registered ({reason}). "
            f"Check that 'remo shell {host.name}' works."
        ) from None


#: An exact final or release-candidate version (FR-023): the only versions
#: an installed CLI can pin by default. A dev, alpha/beta or local-labelled
#: build is not a published release, whatever its origin.
_RELEASE_PIN_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:rc[0-9]+)?")


def _default_pin() -> str:
    """The release to install when neither --remo-version nor --remo-source
    was given: this CLI's own version, but only when this CLI IS that
    release (spec 037 FR-023)."""
    version = remo_cli.__version__
    origin = detect_origin() if _RELEASE_PIN_RE.fullmatch(version) else None
    if origin is InstallOrigin.RECORDED:
        record, _ = load_record()
        if record is not None and record.version == version:
            return version
    elif origin is InstallOrigin.PYPI:
        return version
    raise PreconditionError(
        f"This remo ({version}) is not an installed release (a source checkout, or an "
        "install whose release cannot be determined), so there is no release to pin. "
        "Choose one: --remo-version X.Y.Z (a GitHub release that carries the connector: "
        f"{FIRST_RELEASE_WITH_CONNECTOR_INSTALL_CONTRACT} or newer) or "
        f"--remo-source {_SOURCE_PIN_EXAMPLE}"
    )


def _resolve_release(version: str) -> ReleaseWheel:
    try:
        predates = release_predates_contract(version)
    except ValueError as exc:
        raise PreconditionError(f"--remo-version: {exc}") from exc
    if predates:
        raise PreconditionError(
            f"Remo {version} predates the connector's verified install contract (releases "
            f"up to {LAST_RELEASE_WITHOUT_CONNECTOR_INSTALL_CONTRACT} lack 'remo connector "
            "host-key-policy'). Use a newer GitHub release, e.g. --remo-version "
            f"{FIRST_RELEASE_WITH_CONNECTOR_INSTALL_CONTRACT}, or --remo-source {_SOURCE_PIN_EXAMPLE}"
        )
    try:
        return get_release_cli_wheel(version)
    except ReleaseLookupError as exc:
        raise PreconditionError(
            f"Cannot verify the connector's Remo {version} release. "
            f"{exc}. Choose a manifest-backed release or use --remo-source for testing."
        ) from exc


def prepare_enroll(
    name: str,
    *,
    activation_id: str,
    region: str,
    expose: tuple[str, ...],
    run_as_user: str,
    remo_version: str | None,
    remo_source: str | None,
) -> EnrollPlan:
    """Validate an enrollment and decide whether it needs an activation code.

    Order (contracts/connector-enroll.md): arguments -> install pin ->
    registration probe over SSH, so a wrong command line never costs a round
    trip and no secret is asked for before every refusal has had its chance.
    """
    if not activation_id or not activation_id.strip():
        raise PreconditionError("--activation-id is required")

    validate_region(region)

    if run_as_user in ("root", _SSM_UNCONFIGURED_RUN_AS_USER):
        raise PreconditionError(
            f"--run-as-user must not be 'root' or '{_SSM_UNCONFIGURED_RUN_AS_USER}'"
        )

    if remo_version and remo_source:
        raise PreconditionError("--remo-version and --remo-source are mutually exclusive")

    all_hosts = get_known_hosts()
    connector_host = next((h for h in all_hosts if h.name == name), None)
    if connector_host is None:
        raise PreconditionError(
            f"No environment named '{name}' is registered. Add it first: remo add {name} <host>"
        )

    exposures = parse_expose(expose)
    exposed_hosts = _exposable_hosts(exposures, all_hosts)

    resolved_remo_version: str | None = None
    release_wheel: ReleaseWheel | None = None
    if not remo_source:
        resolved_remo_version = remo_version or _default_pin()
        release_wheel = _resolve_release(resolved_remo_version)

    return EnrollPlan(
        name=name,
        activation_id=activation_id,
        region=region,
        run_as_user=run_as_user,
        remo_version=resolved_remo_version,
        remo_source=remo_source,
        release_wheel=release_wheel,
        connector_host=connector_host,
        exposures=exposures,
        exposed_hosts=exposed_hosts,
        registration=registration_state(connector_host),
    )


def enroll(
    name: str,
    *,
    activation_id: str,
    region: str,
    expose: tuple[str, ...],
    run_as_user: str,
    remo_version: str | None,
    remo_source: str | None,
    code: str | None,
    verbose: bool,
) -> int:
    """Enroll `name` as an SSM connector (idempotent; contracts/cli.md):
    :func:`prepare_enroll` then :func:`run_enroll`."""
    plan = prepare_enroll(
        name,
        activation_id=activation_id,
        region=region,
        expose=expose,
        run_as_user=run_as_user,
        remo_version=remo_version,
        remo_source=remo_source,
    )
    return run_enroll(plan, code=code, verbose=verbose)


def run_enroll(plan: EnrollPlan, *, code: str | None, verbose: bool) -> int:
    """Run the enrollment automation for a prepared *plan*.

    *code* is the activation code, already read by the CLI layer (prompt or
    stdin) — this function never reads input itself. It is required only
    when the node is unregistered; for a registered node it is ignored and
    never written anywhere (spec 037 FR-025/FR-026). A missing code for an
    unregistered node is a :class:`PreconditionError` raised BEFORE the
    playbook runs.
    """
    activation_code: str | None = None
    if plan.needs_code:
        if not code or not code.strip():
            raise PreconditionError(
                "Activation code is required: this connector is not registered yet. Create a "
                "fresh activation (codes are single-use) and paste its code at the prompt or "
                "pipe it on stdin"
            )
        activation_code = code.strip()

    name = plan.name
    connector_host = plan.connector_host
    exposures = plan.exposures
    exposed_hosts = plan.exposed_hosts
    release_wheel = plan.release_wheel
    remo_source = plan.remo_source

    conn = _connection_vars(connector_host)
    registry_json = build_connector_registry_json(exposed_hosts, name)

    exposures_payload = [
        {"host": host_name, "projects": sorted(projects)}
        for host_name, projects in sorted(exposures.items())
    ]
    exposed_hosts_payload = []
    for host in exposed_hosts:
        host_conn = _connection_vars(host)
        exposed_hosts_payload.append(
            {
                "name": host.name,
                "address": "localhost" if host.name == name else host_conn["host"],
                "user": host_conn["user"],
                "port": host_conn["port"],
                "identity": host_conn["identity"],
                "common_args": host_conn["common_args"],
            }
        )

    fd, path = tempfile.mkstemp(prefix="remo-connector-", suffix=".json")
    try:
        os.fchmod(fd, 0o600)
        # Free-form values (ssh common args with spaces/quotes, identity
        # paths, a PEP 508 `remo_source`) travel in this JSON file, never as
        # `-e key=value`: ansible-playbook splits a key=value extra-var on
        # whitespace, so `remo_ssh_common_args=-o SendEnv=TZ` would arrive as
        # just "-o".
        payload: dict[str, object] = {
            "connector_exposures": exposures_payload,
            "connector_registry_json": registry_json,
            "connector_exposed_hosts": exposed_hosts_payload,
            "remo_required_host_key_policy": SSH_HOST_KEY_POLICY,
        }
        if activation_code is not None:
            payload["ssm_activation_code"] = activation_code
        payload.update(_connection_extra_vars(conn))
        if remo_source:
            payload["remo_source"] = remo_source
        elif release_wheel is not None:
            payload["remo_release_wheel"] = asdict(release_wheel)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)

        extra: list[str] = [
            "-e",
            f"@{path}",
            "-e",
            f"ssm_activation_id={plan.activation_id}",
            "-e",
            f"ssm_region={plan.region}",
            "-e",
            f"connector_name={name}",
            "-e",
            f"connector_run_as_user={plan.run_as_user}",
        ]
        if plan.remo_version is not None:
            extra += ["-e", f"remo_version={plan.remo_version}"]

        rc = run_playbook("ssm_connector_enroll.yml", extra, verbose=verbose)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

    if rc != 0:
        raise OperationFailedError(
            f"Enrollment failed (ansible-playbook rc={rc}). Re-run with --verbose for details."
        )

    return status(name)


# ---------------------------------------------------------------------------
# Issue #210: change one exposed pair without re-enrolling
# ---------------------------------------------------------------------------

#: The connector-side script `expose`/`unexpose` pipe over SSH (stdlib only;
#: see its module docstring for the contract).
_EXPOSURE_EDIT_SCRIPT = "connector_exposure_edit.py"
EXPOSURE_EDIT_TIMEOUT_S = 30.0


class ExposureOutcome(StrEnum):
    """What `remo connector expose`/`unexpose` did (the JSON `outcome`)."""

    EXPOSED = "exposed"
    ALREADY_EXPOSED = "already-exposed"
    UNEXPOSED = "unexposed"
    NOT_EXPOSED = "not-exposed"


@dataclass(frozen=True)
class ExposureChange:
    connector: str
    host: str
    project: str
    outcome: ExposureOutcome
    exposures: list[dict[str, object]]

    @property
    def changed(self) -> bool:
        return self.outcome in (ExposureOutcome.EXPOSED, ExposureOutcome.UNEXPOSED)

    def to_dict(self) -> dict[str, object]:
        return {
            "connector": self.connector,
            "host": self.host,
            "project": self.project,
            "outcome": str(self.outcome),
            "changed": self.changed,
            "exposures": self.exposures,
        }

    def message(self) -> str:
        pair = f"{self.host}/{self.project}"
        return {
            ExposureOutcome.EXPOSED: f"Exposed {pair} on connector {self.connector}.",
            ExposureOutcome.ALREADY_EXPOSED: (
                f"{pair} is already exposed on connector {self.connector}; nothing changed."
            ),
            ExposureOutcome.UNEXPOSED: (
                f"Unexposed {pair} on connector {self.connector}. Sessions already "
                "attached keep running until they end."
            ),
            ExposureOutcome.NOT_EXPOSED: (
                f"{pair} is not exposed on connector {self.connector}; nothing changed."
            ),
        }[self.outcome]


def exposure_edit_script() -> str:
    """The text of the connector-side exposure editor."""
    return (
        importlib.resources.files("remo_cli.core")
        .joinpath(_EXPOSURE_EDIT_SCRIPT)
        .read_text(encoding="utf-8")
    )


def exposure_edit_command(op: str, host: str, project: str) -> str:
    """The remote command line: the script arrives on stdin, every value is
    one shell-quoted argument (never spliced into code)."""
    return shlex.join(["sudo", "-n", "python3", "-I", "-", op, STATE_DIR_DEFAULT, host, project])


def _enroll_hint(name: str) -> str:
    return (
        f"remo connector enroll {name} --activation-id ID --region REGION "
        "--expose HOST/PROJECT ... (the full set)"
    )


def _refusal_error(name: str, code: str, detail: str) -> PreconditionError:
    if code == "not-enrolled":
        return PreconditionError(
            f"'{name}' is not an enrolled connector ({detail}). Enroll it first: "
            + _enroll_hint(name)
        )
    if code == "host-not-in-registry":
        return PreconditionError(
            f"Connector '{name}' cannot reach that host yet ({detail}). Exposing a new host "
            "also authorizes the connector on it and pins its host key, which only "
            f"enrollment does: {_enroll_hint(name)}"
        )
    if code in ("exposure-missing", "exposure-unreadable", "exposure-invalid"):
        return PreconditionError(
            f"Connector '{name}' has no usable exposure file ({detail}); nothing was "
            f"changed. Re-run enrollment to rewrite it: {_enroll_hint(name)}"
        )
    if code == "registry-unreadable":
        return PreconditionError(
            f"Connector '{name}' has no usable registry ({detail}); nothing was changed. "
            f"Re-run enrollment: {_enroll_hint(name)}"
        )
    return PreconditionError(f"Connector '{name}' refused the change ({code}: {detail}).")


def change_exposure(name: str, pair: str, *, expose: bool) -> ExposureChange:
    """Expose (or unexpose) one HOST/PROJECT on connector *name* by editing
    its ``exposure.json`` in place over SSH — no automation, no agent or
    identity change (issue #210). ``enroll --expose`` stays the
    full-convergence path.

    HOST/PROJECT is validated as ``enroll --expose`` validates it; exposing
    also requires HOST to be a host a connector can reach. Unexposing only
    checks the syntax, so a pair whose host has since left this machine's
    registry can still be withdrawn.
    """
    all_hosts = get_known_hosts()
    connector_host = next((h for h in all_hosts if h.name == name), None)
    if connector_host is None:
        raise PreconditionError(f"No environment named '{name}' is registered.")

    parsed = parse_expose((pair,), what="HOST/PROJECT")
    host, projects = next(iter(parsed.items()))
    project = projects[0]
    if expose:
        _exposable_hosts(parsed, all_hosts, what="HOST/PROJECT")

    op = "expose" if expose else "unexpose"
    argv = get_host_access(connector_host).probe_argv(
        connector_host, exposure_edit_command(op, host, project)
    )
    try:
        result = subprocess.run(
            argv,
            input=exposure_edit_script(),
            capture_output=True,
            text=True,
            timeout=EXPOSURE_EDIT_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        raise OperationFailedError(
            f"Could not change the exposure on '{name}': no answer within "
            f"{EXPOSURE_EDIT_TIMEOUT_S:.0f}s. Check that 'remo shell {name}' works."
        ) from exc
    except OSError as exc:
        raise OperationFailedError(f"Could not reach '{name}': {exc}") from exc

    doc: object = None
    lines = result.stdout.strip().splitlines()
    if lines:
        try:
            doc = json.loads(lines[-1])
        except json.JSONDecodeError:
            doc = None

    if isinstance(doc, dict) and result.returncode == 0:
        try:
            outcome = ExposureOutcome(str(doc.get("outcome")))
        except ValueError:
            outcome = None
        exposures = doc.get("exposures")
        if outcome is not None and isinstance(exposures, list):
            return ExposureChange(
                connector=name, host=host, project=project, outcome=outcome, exposures=exposures
            )

    refused = doc.get("refused") if isinstance(doc, dict) else None
    if isinstance(refused, dict):
        code = str(refused.get("code", ""))
        detail = str(refused.get("message", ""))
        if result.returncode == 3:
            raise _refusal_error(name, code, detail)
        raise OperationFailedError(f"Could not change the exposure on '{name}': {detail}")

    stderr_lines = result.stderr.strip().splitlines()
    reason = stderr_lines[-1] if stderr_lines else f"exit status {result.returncode}"
    raise OperationFailedError(
        f"Could not change the exposure on '{name}' ({reason}). Check that "
        f"'remo shell {name}' works, that its SSH user has passwordless sudo, and that "
        "python3 is installed there."
    )


def status(name: str) -> int:
    """Print the connector's agent state, managed-node id, region, and
    exposed host/project pairs (contracts/cli.md). Reads over SSH via
    `sudo -n`; never touches AWS."""
    host = next((h for h in get_known_hosts() if h.name == name), None)
    if host is None:
        raise PreconditionError(
            f"No environment named '{name}' is registered. Enroll it first: "
            f"remo connector enroll {name} --activation-id ID --region REGION "
            "--expose HOST/PROJECT"
        )

    remote_cmd = (
        "sudo -n sh -c '"
        "cat /var/lib/remo-connector/connector.json; echo ---; "
        "cat /var/lib/remo-connector/exposure.json; echo ---; "
        "systemctl is-active amazon-ssm-agent; "
        "/opt/remo-connector/bin/remo --version'"
    )
    cmd = build_ssh_base_cmd(host, extra_opts=["-o", "BatchMode=yes", "-o", "ConnectTimeout=10"])
    cmd.append(remote_cmd)

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise OperationFailedError(f"Could not reach '{name}': {exc}") from exc

    if result.returncode != 0:
        raise PreconditionError(
            f"'{name}' is not enrolled, or its state could not be read; run: "
            f"remo connector enroll {name} --activation-id ID --region REGION "
            "--expose HOST/PROJECT"
        )

    sections = result.stdout.split("---\n")
    if len(sections) != 3:
        raise OperationFailedError(f"Unexpected status output from '{name}': {result.stdout!r}")
    connector_text, exposure_text, remainder = sections

    try:
        connector_doc = json.loads(connector_text)
    except json.JSONDecodeError as exc:
        raise PreconditionError(
            f"'{name}' is not enrolled; run: remo connector enroll {name} ..."
        ) from exc

    try:
        exposure_doc = json.loads(exposure_text)
    except json.JSONDecodeError:
        exposure_doc = {"exposures": []}

    lines = remainder.strip().splitlines()
    agent_state = lines[0].strip() if lines else "unknown"
    remo_version_line = lines[1].strip() if len(lines) > 1 else "unknown"

    exposures = exposure_doc.get("exposures", []) if isinstance(exposure_doc, dict) else []
    if exposures:
        exposed_block = "\n".join(
            f"               {e.get('host')}: {', '.join(e.get('projects', []))}" for e in exposures
        )
    else:
        exposed_block = "               (none)"

    print(f"Connector:     {connector_doc.get('name', name)} ({host.host})")
    print(f"Agent:         {agent_state} (amazon-ssm-agent)")
    print(f"Managed node:  {connector_doc.get('node_id', '?')}")
    print(f"Region:        {connector_doc.get('region', '?')}")
    print(f"Run-as user:   {connector_doc.get('run_as_user', '?')}")
    print(
        f"Document:      {DOCUMENT_NAME} v{connector_doc.get('document_version', DOCUMENT_VERSION)}"
    )
    print(f"remo:          {remo_version_line} at {LAUNCHER_PATH}")
    print(f"Exposed:       {exposed_block.strip()}")
    return 0


def unenroll(
    name: str,
    *,
    purge: bool,
    assume_yes: bool,
    confirm: Callable[[str], bool],
) -> int:
    """Stop and disable the agent and remove local registration material
    (contracts/cli.md). Confirms unless `assume_yes` (Constitution VII)."""
    host = next((h for h in get_known_hosts() if h.name == name), None)
    if host is None:
        raise PreconditionError(f"No environment named '{name}' is registered.")

    if not assume_yes and not confirm(f"Unenroll connector '{name}'?"):
        raise UserAbortedError("Aborted.")

    node_id = "?"
    region = "?"
    try:
        probe_cmd = build_ssh_base_cmd(
            host, extra_opts=["-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
        )
        probe_cmd.append("sudo -n cat /var/lib/remo-connector/connector.json")
        probe = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=20)
        if probe.returncode == 0:
            doc = json.loads(probe.stdout)
            node_id = doc.get("node_id", node_id)
            region = doc.get("region", region)
    except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError):
        pass  # best-effort: unenroll proceeds even if the pre-read fails.

    conn = _connection_vars(host)
    # Connection vars via a JSON vars file for the same whitespace-splitting
    # reason as enroll() (no secret here, but mkstemp is 0600 regardless).
    fd, path = tempfile.mkstemp(prefix="remo-connector-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(_connection_extra_vars(conn), fh)
        extra: list[str] = [
            "-e",
            f"@{path}",
            "-e",
            f"connector_purge={'true' if purge else 'false'}",
        ]
        rc = run_playbook("ssm_connector_unenroll.yml", extra)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if rc != 0:
        raise OperationFailedError(f"Unenroll failed (playbook rc={rc}).")

    print(
        "Local registration removed. The managed node still exists in your AWS account "
        "until you run:"
    )
    print(f"  aws ssm deregister-managed-instance --region {region} --instance-id {node_id}")
    print(
        "Note: an expired activation does not disconnect a node that already registered; "
        "deregister it explicitly."
    )
    return 0
