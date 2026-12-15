"""SSH option building, terminal reset, timezone detection, and host resolution for remo."""

from __future__ import annotations

import os
import secrets
import shlex
import shutil
import subprocess
import sys
import termios
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from remo_cli.core.config import DEFAULT_SSH_PORT
from remo_cli.core.known_hosts import (
    get_known_hosts,
    no_hosts_message,
    resolve_remo_host_by_name,
)
from remo_cli.core.errors import PreconditionError
from remo_cli.core.host_access import SSH_MENU_COMMAND, TUNNEL_REFUSAL, get_host_access
from remo_cli.core.output import print_info, print_warning
from remo_cli.core.tab_records import TabAttachmentBusyError, TabRecordError, attachment_lock
from remo_cli.core.picker import pick_environment
from remo_cli.core.validation import validate_port, validate_project_name
from remo_cli.models.host import KnownHost
from remo_cli.models.host_info import HostInfo

if TYPE_CHECKING:
    from collections.abc import Callable

    from remo_cli.core.provider_registry import SshProxyPlan


def _connection_hook(host: KnownHost, field: str) -> Callable[[KnownHost], Any] | None:
    """Import *host*'s provider-declared ``ConnectionSpec.<field>`` hook.

    ``None`` for the ``ssh`` pseudo-type (short-circuits before any registry
    lookup), an unregistered/unknown type, or a provider with no such hook.
    """
    if host.type == "ssh":
        return None

    import importlib

    from remo_cli.core.provider_registry import get_descriptor, is_provider_type

    if not is_provider_type(host.type):
        return None

    hook_path = getattr(get_descriptor(host.type).connection, field)
    if not hook_path:
        return None

    module_path, _, func_name = hook_path.rpartition(".")
    return getattr(importlib.import_module(module_path), func_name)  # type: ignore[no-any-return]


def _resolve_ssh_proxy_plan(host: KnownHost) -> SshProxyPlan | None:
    """Resolve *host*'s provider-declared ``ConnectionSpec.proxy_hook`` (018
    T046). ``None`` when there is no hook, or the hook itself returns ``None``
    (e.g. an AWS host in direct rather than SSM access mode)."""
    hook = _connection_hook(host, "proxy_hook")
    return hook(host) if hook is not None else None


def run_pre_connect_hook(host: KnownHost) -> KnownHost:
    """Run *host*'s ``ConnectionSpec.pre_connect_hook`` and return the entry
    to connect to (the provider may have started the instance and refreshed
    its address). *host* unchanged when its provider declares no hook.
    Provider errors propagate (core/errors.py taxonomy)."""
    hook = _connection_hook(host, "pre_connect_hook")
    return hook(host) if hook is not None else host


def resolve_ssh_control_dir(control_dir: str | None = None) -> str:
    """Resolve the directory that holds SSH ControlMaster sockets.

    Resolution order:

    1. *control_dir* argument, when given explicitly by the caller.
    2. The ``$REMO_SSH_CONTROL_DIR`` environment variable, when set.
    3. ``~/.ssh`` (today's hard-coded default), otherwise.

    This lets CLI call sites keep working with zero changes (they never pass
    *control_dir* and, ordinarily, never set the env var either) while giving
    the web service a single hook — set ``$REMO_SSH_CONTROL_DIR`` once — to
    point ControlPath sockets at a writable tmpfs (e.g. ``/run/remo-ssh``)
    instead of a read-only-mounted ``~/.ssh``.
    """
    if control_dir:
        return control_dir
    env_dir = os.environ.get("REMO_SSH_CONTROL_DIR")
    if env_dir:
        return env_dir
    return "~/.ssh"


def build_ssh_opts(
    host: KnownHost,
    multiplex: bool = False,
    control_dir: str | None = None,
    identity_file: str | None = None,
    known_hosts_file: str | None = None,
    use_registry_identity: bool = True,
) -> tuple[list[str], str]:
    """Build SSH option flags and target string for the given host.

    Parameters
    ----------
    host:
        The registered host to connect to.
    multiplex:
        When ``True``, add ControlMaster/ControlPath/ControlPersist options so
        that subsequent SSH connections to the same host reuse the existing
        master socket.
    control_dir:
        Directory for the ControlMaster socket (the ``ControlPath`` becomes
        ``f"{control_dir}/remo-%r@%h-%p"``). When ``None`` (the default for
        every existing CLI call site), falls back to ``$REMO_SSH_CONTROL_DIR``
        and finally to ``~/.ssh`` — see :func:`resolve_ssh_control_dir`.
    identity_file:
        When set, emit ``-o IdentityFile=<path>`` plus ``-o
        IdentitiesOnly=yes`` so SSH uses exactly this key and never falls back
        to ambient ``~/.ssh`` identities or agent keys (adopted-mode web
        service identity, R6). ``None`` (the default) emits nothing, leaving
        the argv byte-identical to before this parameter existed.
    use_registry_identity:
        When ``True`` (the default) and *identity_file* is ``None``, fall back
        to an added host's stored ``ssh_identity``. Set ``False`` when the
        caller cannot assume that path resolves in *its* filesystem — the
        registry records a **workstation** path, so the web service running in
        a container may not have it. Emitting it anyway is not a harmless
        no-op: it comes with ``IdentitiesOnly=yes``, which suppresses every
        key that *would* have worked, turning a missing file into a guaranteed
        auth failure.
    known_hosts_file:
        When set, emit ``-o UserKnownHostsFile=<path>``. An adopted CLI job
        can set ``REMO_SSH_KNOWN_HOSTS_FILE`` as a fallback. Otherwise leave
        OpenSSH's configured trust store in effect.

    Returns
    -------
    tuple[list[str], str]
        A two-element tuple of ``(ssh_opts, ssh_target)`` where *ssh_opts* is a
        flat list of option strings (each ``-o`` flag is a separate element
        followed by its value) and *ssh_target* is the ``user@host`` string to
        pass to SSH.
    """
    ssh_opts: list[str] = []

    # ------------------------------------------------------------------
    # Multiplexing
    # ------------------------------------------------------------------
    if multiplex:
        resolved_control_dir = resolve_ssh_control_dir(control_dir)
        ssh_opts += [
            "-o", "ControlMaster=auto",
            "-o", f"ControlPath={resolved_control_dir}/remo-%r@%h-%p",
            "-o", "ControlPersist=60s",
        ]

    # ------------------------------------------------------------------
    # Access-mode-specific options and target (descriptor-declared
    # ConnectionSpec.proxy_hook, 018 T046 — absorbs the SSM ProxyCommand
    # construction that used to be hardcoded here; direct-target hosts and
    # every provider without a hook fall through to the `else` unchanged)
    # ------------------------------------------------------------------
    proxy_plan = _resolve_ssh_proxy_plan(host)
    if proxy_plan is not None:
        ssh_opts += list(proxy_plan.extra_opts)
        ssh_opts += ["-o", f"ProxyCommand={proxy_plan.proxy_command}"]
        ssh_target = proxy_plan.ssh_target
    else:
        ssh_target = f"{host.user}@{host.host}"
        # Manually-added SSH host (feature 014, type=ssh): apply a non-default
        # port stored in KnownHost.instance_id. Gated on the ssh type so a
        # provider's numeric instance_id (e.g. a Proxmox vmid) is never read
        # as a port and every other provider's argv is unchanged.
        if host.type == "ssh" and host.ssh_port != DEFAULT_SSH_PORT:
            ssh_opts += ["-o", f"Port={host.ssh_port}"]

    # ------------------------------------------------------------------
    # Explicit identity / known-hosts (adopted-mode web service R6; added-host
    # stored identity, feature 014). An explicit identity_file argument always
    # wins; otherwise an added (ssh-type) host's stored identity is used
    # (``ssh_identity`` is None for every other type, so their argv is unchanged).
    # ------------------------------------------------------------------
    effective_identity = identity_file
    if effective_identity is None and use_registry_identity:
        effective_identity = host.ssh_identity
    if effective_identity is None:
        # Deployment-level fallback (023): the web service's CLI job runner
        # exports $REMO_SSH_IDENTITY_FILE so `remo` subprocesses authenticate
        # with the service identity when the entry stores none. Unset in every
        # workstation shell, so ordinary CLI argv is byte-identical. Mirrors
        # the $REMO_SSH_CONTROL_DIR precedent in resolve_ssh_control_dir().
        effective_identity = os.environ.get("REMO_SSH_IDENTITY_FILE") or None
    if effective_identity is not None:
        ssh_opts += [
            "-o", f"IdentityFile={effective_identity}",
            "-o", "IdentitiesOnly=yes",
        ]
    effective_known_hosts = known_hosts_file or os.environ.get("REMO_SSH_KNOWN_HOSTS_FILE")
    if effective_known_hosts:
        # OpenSSH treats this value as configuration, so preserve spaces in a path.
        if any(character.isspace() for character in effective_known_hosts):
            effective_known_hosts = '"' + effective_known_hosts.replace('"', '\\"') + '"'
        ssh_opts += ["-o", f"UserKnownHostsFile={effective_known_hosts}"]

    # ------------------------------------------------------------------
    # Timezone forwarding
    # ------------------------------------------------------------------
    tz = detect_timezone()
    if tz:
        os.environ["TZ"] = tz
        ssh_opts += ["-o", "SendEnv=TZ"]

    return ssh_opts, ssh_target


def build_ssh_base_cmd(
    host: KnownHost,
    *,
    tty: bool = False,
    multiplex: bool = False,
    control_dir: str | None = None,
    identity_file: str | None = None,
    known_hosts_file: str | None = None,
    use_registry_identity: bool = True,
    extra_opts: list[str] | None = None,
) -> list[str]:
    """Build the full ``ssh`` argv for connecting to *host*.

    This is the single shared builder for both the CLI (:func:`shell_connect`)
    and the web terminal service: it delegates all option construction (SSM
    ``ProxyCommand``, direct-target selection, timezone ``SendEnv``,
    ControlMaster/ControlPath) to :func:`build_ssh_opts` so that logic is
    never duplicated, then assembles the final argv as a plain list — never a
    shell string — so hostnames/usernames/proxy commands can't be
    reinterpreted by a shell.

    Parameters
    ----------
    host:
        The registered host to connect to.
    tty:
        When ``True``, force remote TTY allocation with ``-tt`` (used for
        attaching to an interactive remote session, e.g. a tmux viewer). When
        ``False`` (the default), no TTY flag is added, matching a plain
        ``ssh <opts> <target>`` invocation.
    multiplex:
        Forwarded to :func:`build_ssh_opts`.
    control_dir:
        Forwarded to :func:`build_ssh_opts`.
    identity_file:
        Forwarded to :func:`build_ssh_opts` — emits ``-o IdentityFile=<path>``
        and ``-o IdentitiesOnly=yes`` when set; ``None`` (the default) leaves
        the argv unchanged.
    known_hosts_file:
        Forwarded to :func:`build_ssh_opts` — emits ``-o
        UserKnownHostsFile=<path>`` when set; ``None`` (the default) leaves
        the argv unchanged.
    use_registry_identity:
        Forwarded to :func:`build_ssh_opts`. Leave ``True`` on the CLI, whose
        filesystem is the one the registry path was recorded against.
    extra_opts:
        Extra argv elements inserted after *ssh_opts* but before the
        ``-tt``/target elements — e.g. ``["-L", "8080:localhost:8080"]``
        port-tunnel flags for :func:`shell_connect`. ``None``/empty (the
        default for both existing call sites) leaves today's argv shape
        unchanged.

    Returns
    -------
    list[str]
        ``["ssh", *ssh_opts, *extra_opts, "-tt"?, ssh_target]`` ready to pass
        to ``subprocess``/``asyncio.create_subprocess_exec`` without
        ``shell=True``.
    """
    ssh_opts, ssh_target = build_ssh_opts(
        host,
        multiplex=multiplex,
        control_dir=control_dir,
        identity_file=identity_file,
        known_hosts_file=known_hosts_file,
        use_registry_identity=use_registry_identity,
    )

    cmd: list[str] = ["ssh"] + ssh_opts
    if extra_opts:
        cmd += extra_opts
    if tty:
        cmd.append("-tt")
    cmd.append(ssh_target)
    return cmd


def resolve_remo_host(name: str | None = None) -> KnownHost:
    """Resolve which registered host to connect to.

    Parameters
    ----------
    name:
        When given, look up the host by name via
        :func:`~remo.core.known_hosts.resolve_remo_host_by_name`.
        When ``None``, automatically selects the sole registered host or
        presents an interactive picker if there are multiple.

    Returns
    -------
    KnownHost
        The resolved host entry.

    Raises
    ------
    SystemExit
        If no hosts are registered.
    """
    if name is not None:
        return resolve_remo_host_by_name(name)

    hosts = get_known_hosts()

    if not hosts:
        raise SystemExit(f"Error: {no_hosts_message()}")

    if len(hosts) == 1:
        return hosts[0]

    return pick_environment(hosts)


def require_session_manager_plugin() -> None:
    """Ensure session-manager-plugin is available on PATH.

    Raises
    ------
    SystemExit
        If the plugin binary cannot be found.
    """
    if shutil.which("session-manager-plugin") is None:
        raise SystemExit(
            "Error: session-manager-plugin is not installed.\n"
            "\n"
            "Install it from:\n"
            "  https://docs.aws.amazon.com/systems-manager/latest/userguide/"
            "session-manager-working-with-install-plugin.html\n"
            "\n"
            "On macOS:  brew install --cask session-manager-plugin\n"
            "On Ubuntu: see AWS docs for .deb package"
        )


def reset_terminal(saved_attrs: list | None = None) -> None:
    """Restore the terminal to a sane state after an SSH session.

    Sends escape sequences that disable mouse tracking, the alternate screen
    buffer, bracketed paste mode, application cursor keys, and then restores
    cursor visibility.  If ``saved_attrs`` is provided (from
    ``termios.tcgetattr`` before the session), restores the exact pre-session
    tty settings; otherwise falls back to ``stty sane``.
    """
    sys.stdout.write(
        "\033[?1000l"   # disable X10 mouse tracking
        "\033[?1002l"   # disable button-event mouse tracking
        "\033[?1003l"   # disable any-event mouse tracking
        "\033[?1006l"   # disable SGR mouse mode
        "\033[?1049l"   # exit alternate screen buffer
        "\033[?2004l"   # disable bracketed paste
        "\033[?1l"      # reset application cursor keys
        "\033[?25h"     # show cursor
    )
    sys.stdout.flush()
    if saved_attrs is not None:
        try:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, saved_attrs)
        except termios.error:
            pass
    else:
        subprocess.run(["stty", "sane"], stderr=subprocess.DEVNULL)


def detect_timezone() -> str:
    """Detect the local timezone in IANA format (e.g. ``"America/New_York"``).

    Detection order mirrors the remo bash implementation:

    1. ``TZ`` environment variable (accepted when non-empty, not ``"UTC"``,
       and contains a ``/`` so it looks like an IANA name).
    2. ``timedatectl show -p Timezone --value`` (systemd systems).
    3. ``/etc/timezone`` plain-text file (Debian/Ubuntu).
    4. ``/etc/localtime`` symlink target (macOS and other Linux distros).
    5. ``systemsetup -gettimezone`` (macOS).

    Returns an empty string when the timezone cannot be determined.
    """
    # 1. TZ environment variable
    tz_env = os.environ.get("TZ", "")
    if tz_env and tz_env != "UTC" and "/" in tz_env:
        return tz_env

    # 2. timedatectl (systemd)
    try:
        result = subprocess.run(
            ["timedatectl", "show", "-p", "Timezone", "--value"],
            capture_output=True,
            text=True,
        )
        tz = result.stdout.strip()
        if tz and "/" in tz:
            return tz
    except FileNotFoundError:
        pass

    # 3. /etc/timezone (Debian/Ubuntu)
    etc_timezone = Path("/etc/timezone")
    if etc_timezone.is_file():
        tz = etc_timezone.read_text().strip()
        if tz and "/" in tz:
            return tz

    # 4. /etc/localtime symlink target
    etc_localtime = Path("/etc/localtime")
    if etc_localtime.is_symlink():
        try:
            target = etc_localtime.resolve()
            # Extract the IANA name from the resolved path, e.g.
            # /usr/share/zoneinfo/America/New_York -> America/New_York
            parts = target.parts
            try:
                zi_index = parts.index("zoneinfo")
                tz = "/".join(parts[zi_index + 1 :])
                if tz and "/" in tz:
                    return tz
            except ValueError:
                pass
        except OSError:
            pass

    # 5. systemsetup (macOS)
    try:
        result = subprocess.run(
            ["systemsetup", "-gettimezone"],
            capture_output=True,
            text=True,
        )
        # Output looks like: "Time Zone: America/New_York"
        output = result.stdout.strip()
        if ":" in output:
            tz = output.split(":", 1)[1].strip()
            if tz and "/" in tz:
                return tz
    except FileNotFoundError:
        pass

    return ""


#: Separator line the probe prints between the version marker and the
#: host-info record. Everything before it is the version (older hosts have no
#: separator and parse entirely as the version).
HOST_INFO_SEPARATOR = "#remo-host-info"

#: Spec 030 R1: the existing marker read, extended in the same round trip with
#: the host-info record. A missing marker still exits non-zero (the trailing
#: ``test -f`` fails), so "no marker" keeps meaning exactly what it did; a
#: missing host-info alone exits 0. The remote login shell runs this, so it
#: sticks to syntax fish parses too (no ``{ …; }`` grouping) — a Mac reached
#: with ``remo add`` often has fish as its login shell.
PROBE_COMMAND = (
    "cat ~/.remo-version 2>/dev/null && "
    "printf '\\n#remo-host-info\\n' && "
    "cat ~/.local/state/remo/host-info 2>/dev/null || "
    "test -f ~/.remo-version"
)


@dataclass(frozen=True)
class HostToolsProbe:
    version: str | None = None
    error: str | None = None
    info: HostInfo = field(default_factory=HostInfo)


def probe_host_tools(host: KnownHost) -> HostToolsProbe:
    """Read the remo version marker and host-info record from *host*.

    Error semantics are those ``check_remote_version`` always had:

    * ``version`` set        — marker present and readable.
    * both ``None``          — the transport worked but the marker is missing/empty.
    * ``error`` set          — the transport itself failed (DNS, host key,
      network, timeout, ...); *error* is the underlying message.
    """
    access = get_host_access(host)
    cmd = access.probe_argv(host, PROBE_COMMAND)

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    except subprocess.TimeoutExpired:
        return HostToolsProbe(error="SSH timed out after 15s")
    except OSError as e:
        return HostToolsProbe(error=f"SSH failed: {e}")

    # ssh exits with 255 for its own failures (auth, host key, DNS,
    # connection refused, ...). Any other non-zero exit code comes from
    # the remote command — here, `cat` failing because the marker is
    # absent — which we treat as "no marker" rather than an SSH error.
    if access.remote and result.returncode == 255:
        stderr = result.stderr.strip()
        return HostToolsProbe(error=stderr or "SSH connection failed (exit code 255)")

    if result.returncode != 0:
        return HostToolsProbe()

    lines = result.stdout.splitlines()
    if HOST_INFO_SEPARATOR in (ln.strip() for ln in lines):
        idx = [ln.strip() for ln in lines].index(HOST_INFO_SEPARATOR)
        version_text = "\n".join(lines[:idx])
        info_text = "\n".join(lines[idx + 1 :])
    else:
        version_text, info_text = result.stdout, ""

    version = version_text.strip()
    if not version:
        return HostToolsProbe()
    return HostToolsProbe(version=version, info=HostInfo.parse(info_text))


def check_remote_version(host: KnownHost) -> tuple[str | None, str | None]:
    """``(version, error)`` view of :func:`probe_host_tools` (see there)."""
    probe = probe_host_tools(host)
    return probe.version, probe.error


def build_project_launch_remote_cmd(
    project: str,
    detach: bool,
    exec_cmd: str | None,
    *,
    new: bool = False,
    terminal: str | None = None,
    receipt: str | None = None,
) -> str:
    """Build the remote command string passed to ``ssh`` for project-launch.

    Returns a single shell-quoted string suitable for ``ssh <opts> <target>
    <cmd>``. ``exec_cmd`` is treated as one opaque shell command (the user
    typed it after ``--exec``) and forwarded as a single shell-quoted arg
    to ``--exec`` on the remote. The remote runs it via ``bash -lc`` so
    variable expansion, pipes, ``&&`` etc. all work as the user wrote them.

    *project* is checked against :func:`~remo_cli.core.validation.
    validate_project_name` (T059) BEFORE ``shlex.quote()`` — an additional,
    client-side safety check on top of (not a replacement for) shell
    quoting: today's ``project-launch`` direct-invocation CLI path has no
    upfront validation at all, relying solely on the remote script's own
    ``[[ ! -d "$PROJECT_DIR" ]]`` existence check. This runs the SAME
    validator the web attach path runs (:func:`~remo_cli.web.terminal.
    build_attach_argv`), so both surfaces identify/reject a given project
    name identically (US5 scenario 3).
    """
    try:
        validate_project_name(project)
    except ValueError as e:
        raise SystemExit(f"Error: invalid project name: {e}")

    # Absolute path: SSH non-interactive commands don't source .bashrc, so
    # ~/.local/bin isn't in PATH. The remote login shell expands ~ for us.
    parts = ["~/.local/bin/project-launch", "--project", shlex.quote(project)]
    if detach:
        parts.append("--detach")
    if exec_cmd:
        parts.append("--exec")
        parts.append(shlex.quote(exec_cmd))
    if new:
        parts.append("--new")
    if terminal is not None:
        parts.extend(("--terminal", shlex.quote(terminal)))
    if receipt is not None:
        parts.extend(("--receipt", shlex.quote(receipt)))
    return " ".join(parts)


def shell_connect(
    host: KnownHost,
    tunnels: list[str],
    no_open: bool,
    project: str | None = None,
    detach: bool = False,
    exec_cmd: str | None = None,
    tab_key: str | None = None,
    on_connect: Callable[[], None] | None = None,
    menu_command: bool = False,
    *,
    new: bool = False,
    terminal: str | None = None,
) -> int | None:
    """Open an SSH session to *host* with optional port tunnels.

    Returns ``None`` for an SSH host (exit status deliberately unchanged from
    before spec 029) and the session's exit status for the local host, so
    ``remo shell local -p X --exec CMD`` reports CMD's own failure.

    Parameters
    ----------
    host:
        The resolved host to connect to.
    tunnels:
        Port forwarding specifications.  Each entry is either ``"PORT"``
        (same local and remote port) or ``"LOCAL:REMOTE"``.
    no_open:
        When ``True``, skip auto-opening the browser for the first tunnel.
    project:
        When set, skip the server-side picker and hand off to the
        ``project-launch`` helper for this project name.
    detach:
        When ``True``, ask ``project-launch`` to run *exec_cmd* detached and
        return immediately. Requires *exec_cmd* to be non-empty.
    exec_cmd:
        Single-string command to run via ``project-launch -- ...`` inside the
        project's devcontainer (or in the host project dir if no
        ``.devcontainer``).
    tab_key:
        The per-tab resume key (spec 028). When set it is forwarded to the
        host as ``REMO_TAB_KEY`` via ``SendEnv`` — the same mechanism as the
        timezone — for this one connection only.
    on_connect:
        Called once, after every check that can refuse the connection (tunnel
        specs, local port availability, project name) has passed and
        immediately before ssh runs. The CLI records the tab's resume record
        here, so a connection that never happened cannot overwrite a good
        record (issue #248). Never called when this function raises first.
    menu_command:
        The pre-connect probe saw ``menu_command=1`` in the host's host-info
        record (spec 030). Only then — and only for a bare ``remo shell`` over
        SSH — is the project menu started as the explicit remote command;
        otherwise the argv is exactly what it always was.
    """
    use_project_launch = bool(project)
    access = get_host_access(host)
    if tunnels and not access.supports_tunnels():
        raise PreconditionError(TUNNEL_REFUSAL)

    print_info(f"Connecting to {host.type}: {host.name} ({host.host})...")

    # ------------------------------------------------------------------
    # Parse and validate tunnel specifications
    # ------------------------------------------------------------------
    parsed_tunnels: list[tuple[int, int]] = []
    tunnel_opts: list[str] = []
    for spec in tunnels:
        if ":" in spec:
            parts = spec.split(":", 1)
            try:
                local_port = int(parts[0])
                remote_port = int(parts[1])
            except ValueError:
                raise SystemExit(f"Error: Invalid tunnel specification: '{spec}'")
        else:
            try:
                local_port = int(spec)
                remote_port = local_port
            except ValueError:
                raise SystemExit(f"Error: Invalid tunnel specification: '{spec}'")

        validate_port(local_port)
        validate_port(remote_port)

        # Check if local port is already in use
        if access.supports_tunnels() and shutil.which("ss"):
            result = subprocess.run(
                ["ss", "-tlnH", f"sport = :{local_port}"],
                capture_output=True,
                text=True,
            )
            if result.stdout.strip():
                raise SystemExit(f"Error: Local port {local_port} is already in use.")

        tunnel_opts += ["-L", f"{local_port}:localhost:{remote_port}"]
        print_info(f"Tunnel: localhost:{local_port} -> remote :{remote_port}")
        parsed_tunnels.append((local_port, remote_port))

    # ------------------------------------------------------------------
    # Build the SSH argv via the shared builder (T058): the same
    # build_ssh_opts()-backed option construction the web terminal service
    # uses (build_attach_argv), so both paths share one SSH-argv-construction
    # layer. `-L` tunnel flags (extra_opts) land before any `-tt`/target,
    # matching today's flag ordering; `-tt` is added only for the
    # *interactive* project-launch flow, so the tmux viewer and devcontainer reach the
    # user's terminal.
    #
    # Detaching must NOT allocate a pty. sshd kills the pty session's
    # process group when the channel closes, and project-launch's detach
    # branch does `nohup setsid ... &` then `exit 0` -- returning
    # immediately, by design. The child is killed mid-exec before setsid(2)
    # can move it to a new session, so its command never runs and the log
    # gets its header and nothing else. nohup's ignored SIGHUP does not save
    # it; the process group is torn down regardless. Without a pty there is
    # no such teardown and the child survives (verified over real ssh, with
    # and without -tt). The detach branch needs no tty of its own: it sends
    # `devcontainer up` output to /dev/null, and its only terminal output is
    # a plain echo that reaches the client over ordinary stdout.
    #
    # `control_dir=None` preserves the CLI's default `~/.ssh` ControlPath.
    # ------------------------------------------------------------------
    # Serialize both mappings across interactive attach and receipt check.
    with ExitStack() as stack:
        disabled_resume = False
        if tab_key is not None:
            try:
                stack.enter_context(attachment_lock(tab_key))
            except TabAttachmentBusyError as error:
                raise PreconditionError(str(error)) from error
            except TabRecordError as error:
                # Resume is optional. When unavailable do not send a tab key
                # or perform either write outside the serialization boundary.
                print_warning(f"Could not remember this tab for 'remo resume': {error}")
                disabled_resume = True
                tab_key = None
                on_connect = None
        extra_opts = list(tunnel_opts)
        if tab_key is not None and access.remote:
            # A host without `AcceptEnv REMO_TAB_KEY` drops this silently (FR-005).
            extra_opts += ["-o", "SendEnv=REMO_TAB_KEY"]

        receipt = secrets.token_hex(16) if terminal is not None and on_connect is not None else None
        remote_cmd: str | None = None
        if use_project_launch:
            assert project is not None  # narrowed by use_project_launch
            # build_project_launch_remote_cmd() runs validate_project_name()
            # (T059) before shlex.quote(), so a malicious/malformed name is
            # rejected here with a clear SystemExit rather than reaching ssh.
            remote_cmd = build_project_launch_remote_cmd(
                project, detach, exec_cmd, new=new, terminal=terminal, receipt=receipt
            )
        explicit_menu = (
            remote_cmd is None and access.remote and menu_command and not use_project_launch
        )
        if explicit_menu:
            remote_cmd = SSH_MENU_COMMAND
        ssh_cmd = access.interactive_argv(
            host,
            remote_cmd,
            tty=explicit_menu or (use_project_launch and not detach),
            extra_opts=extra_opts,
        )
        run_env = access.env(host, tab_key=tab_key)

        if disabled_resume:
            run_env = dict(os.environ) if run_env is None else run_env.copy()
            run_env.pop("REMO_TAB_KEY", None)

        # Every refusal above has had its chance; the connection is now being
        # attempted (issue #248).
        if on_connect is not None and terminal is None:
            on_connect()

        # ------------------------------------------------------------------
        # Auto-open browser for first tunnel
        # ------------------------------------------------------------------
        if parsed_tunnels and not no_open:
            first_local = parsed_tunnels[0][0]
            opener = shutil.which("xdg-open") or shutil.which("open")
            if opener:
                subprocess.Popen(
                    [opener, f"http://localhost:{first_local}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )

        # ------------------------------------------------------------------
        # Execute SSH session with terminal reset on exit
        # ------------------------------------------------------------------
        saved_attrs = None
        try:
            saved_attrs = termios.tcgetattr(sys.stdin.fileno())
        except termios.error:
            pass

        returncode: int | None = None
        try:
            if run_env is None:
                completed = subprocess.run(ssh_cmd)
            else:
                # Per-call env, never a mutation of os.environ.
                completed = subprocess.run(ssh_cmd, env=run_env)
            # Returned for every host; the caller (cli/shell.py) acts on it only
            # for --exec, where it is the command's own status (#279) — over ssh
            # that is the remote project-launch's exit, or 255 for ssh itself.
            status = getattr(completed, "returncode", None)
            if isinstance(status, int):
                returncode = status
        except KeyboardInterrupt:
            pass
        except FileNotFoundError as e:
            if access.remote:
                raise
            # The bash recorded by `remo local setup` can vanish (uninstalled, a
            # moved Homebrew prefix): say what to run, never a traceback.
            raise PreconditionError(
                f"the bash recorded by remo local setup ({ssh_cmd[0]}) is no longer "
                "available — re-run: remo local setup"
            ) from e
        finally:
            reset_terminal(saved_attrs)
        if receipt is not None and returncode != 4 and on_connect is not None:
            assert project is not None
            command = (
                f"~/.local/bin/project-launch --project {shlex.quote(project)} "
                f"--check-receipt {receipt}"
            )
            control_opts = ["-o", "BatchMode=yes", "-o", "SendEnv=REMO_TAB_KEY"] if access.remote else []
            control = access.interactive_argv(host, command, tty=False, extra_opts=control_opts)
            try:
                proof = subprocess.run(
                    control, env=run_env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=5,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass  # Preserve the preceding confirmed route if the host is unavailable.
            else:
                if proof.returncode == 0:
                    on_connect()
        return returncode


# ---------------------------------------------------------------------------
# TCP readiness (spec 036, #10)
# ---------------------------------------------------------------------------


def wait_for_tcp_port(
    host: str,
    port: int = DEFAULT_SSH_PORT,
    timeout: float = 120.0,
    *,
    interval: float = 2.0,
    connect: Callable[..., Any] | None = None,
    sleep: Callable[[float], Any] | None = None,
    clock: Callable[[], float] | None = None,
) -> bool:
    """Return True once *host*:*port* accepts a TCP connection, False after
    *timeout* seconds without one.

    Provider-neutral: used after a provider starts a stopped host so the first
    SSH attempt does not race sshd. Connection errors (``OSError``) retry every
    *interval* seconds; no sleep ever extends past the deadline. The seams
    (*connect*, *sleep*, *clock*) are injectable for tests and resolved at call
    time, so patching ``socket``/``time`` also works.
    """
    import socket
    import time

    connect = connect if connect is not None else socket.create_connection
    sleep = sleep if sleep is not None else time.sleep
    clock = clock if clock is not None else time.monotonic

    deadline = clock() + max(0.0, timeout)
    while True:
        remaining = deadline - clock()
        try:
            conn = connect((host, port), timeout=max(0.1, min(interval, remaining)))
        except OSError:
            pass
        else:
            conn.close()
            return True
        remaining = deadline - clock()
        if remaining <= 0:
            return False
        sleep(min(interval, remaining))
