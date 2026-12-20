"""remo shell command - Connect to a remote environment."""

from __future__ import annotations

import functools
from typing import TYPE_CHECKING, Any

import click

from remo_cli.cli.inventory import complete_host_names, complete_project_names

if TYPE_CHECKING:
    from collections.abc import Callable


@click.command()
@click.argument("name", required=False, default=None, shell_complete=complete_host_names)
@click.option(
    "-L",
    "tunnels",
    multiple=True,
    help="Forward a local port (loopback only) to the host: PORT or LOCAL:REMOTE",
)
@click.option(
    "--no-open",
    is_flag=True,
    default=False,
    help="Skip auto-opening browser for tunneled ports",
)
@click.option(
    "--no-update-check",
    is_flag=True,
    default=False,
    help="Skip remote version check before connecting",
)
@click.option(
    "-p",
    "--project",
    "project",
    default=None,
    shell_complete=complete_project_names,
    help="Skip the menu and jump straight to PROJECT under ~/projects",
)
@click.option(
    "--exec",
    "exec_cmd",
    default=None,
    help="Run COMMAND inside the project's devcontainer instead of opening a shell (requires -p)",
    metavar="COMMAND",
)
@click.option(
    "--detach",
    is_flag=True,
    default=False,
    help="Run --exec COMMAND detached on the remote and return immediately",
)
@click.option("--new", is_flag=True, help="Open a new terminal in the project (requires -p).")
@click.option("--terminal", metavar="N|NAME", help="Open an existing project terminal (requires -p).")
def shell(
    name: str | None,
    tunnels: tuple[str, ...],
    no_open: bool,
    no_update_check: bool,
    project: str | None,
    exec_cmd: str | None,
    detach: bool,
    new: bool,
    terminal: str | None,
) -> None:
    """Connect to a remo environment (auto-detects or picker).

    With -p PROJECT, skip the server-side picker and jump straight into that
    project's session (devcontainer auto-launches if .devcontainer exists).

    With --exec COMMAND, run COMMAND inside the project's devcontainer instead
    of dropping into an interactive shell. Add --detach to fire-and-forget.

    Examples:

      remo shell -p my-app
      remo shell -p my-app --exec 'claude --remote-control'
      remo shell -p my-app --detach --exec 'claude remote-control --name my-rc'
    """
    from remo_cli.core.output import print_error  # noqa: PLC0415

    selecting_terminal = new or terminal is not None
    if selecting_terminal:
        if not project:
            raise click.UsageError("--new and --terminal require -p/--project")
        if exec_cmd is not None or detach:
            raise click.UsageError("--new and --terminal cannot be used with --exec or --detach")
        if new and terminal is not None:
            raise click.UsageError("--new and --terminal are mutually exclusive")
        if terminal == "":
            raise click.BadParameter("provide a terminal number or name", param_hint="--terminal")
    if detach and not exec_cmd:
        print_error(
            "--detach requires --exec COMMAND (e.g., "
            "'remo shell -p X --detach --exec \"claude remote-control\"')"
        )
        raise SystemExit(2)
    if exec_cmd and not project:
        print_error("--exec requires -p/--project to know where to run the command")
        raise SystemExit(2)
    if detach and tunnels:
        print_error(
            "-L port forwarding cannot be combined with --detach — the SSH "
            "session exits immediately, so the tunnel would die before you "
            "could use it. Drop one or the other."
        )
        raise SystemExit(2)
    from remo_cli.core.ssh import resolve_remo_host  # noqa: PLC0415

    host = resolve_remo_host(name)
    # --detach is not an interactive attach, so it neither records nor
    # forwards a tab key (spec 028 R11).
    tab_key = None if detach else this_tab_key()
    record_tab = tab_recorder(tab_key, host.name, project)
    returncode = connect_to_host(
        host,
        tunnels=tunnels,
        no_open=no_open,
        no_update_check=no_update_check,
        project=project,
        exec_cmd=exec_cmd,
        detach=detach,
        tab_key=tab_key,
        new=new,
        terminal=terminal,
        # Terminal selections gate this callback on the attachment receipt.
        on_connect=record_tab,
    )
    if (exec_cmd or selecting_terminal) and isinstance(returncode, int) and returncode != 0:
        # Explicit commands report their status. Esc leaving the project
        # menu still ends project-menu with 1 without failing `remo shell`.
        raise SystemExit(returncode)
    if detach and returncode == 0:
        import shlex  # noqa: PLC0415

        from remo_cli.core.output import print_hint  # noqa: PLC0415

        # stderr: the host's own "Launched detached ... (job: ID ...)" line is
        # the result (spec 039 FR-050). Hosts without job support print no id.
        # Quoted, so a project name with a space pastes back as one argument.
        print_hint(
            f"Follow it with: remo jobs list {shlex.quote(name or host.name)} -p {shlex.quote(project or '')}"
        )


def this_tab_key() -> str | None:
    """Return this terminal tab's forwardable resume key, without recording.

    ``None`` when the terminal exposes no tab identity (FR-003), or when the
    tab secret cannot be read — that degrades to one warning line and never
    blocks the connection (R5).
    """
    import os  # noqa: PLC0415

    from remo_cli.core import tab_records  # noqa: PLC0415
    from remo_cli.core.output import print_warning  # noqa: PLC0415
    from remo_cli.core.tab_identity import derive_tab_key, detect_tab_identity  # noqa: PLC0415

    identity = detect_tab_identity(os.environ)
    if identity is None:
        return None
    try:
        return derive_tab_key(identity, tab_records.get_secret())
    except tab_records.TabRecordError as e:
        print_warning(f"Could not remember this tab for 'remo resume': {e}")
        return None


def tab_recorder(
    key: str | None,
    host_name: str,
    project: str | None,
    *,
    quiet: bool = False,
) -> Callable[[], None] | None:
    """Build the callback that records this tab's host/project (FR-004).

    It is handed to :func:`connect_to_host` as ``on_connect`` rather than
    run up front: the record must describe a connection that was actually
    attempted, so an invalid ``-L``, a failed auto-start or a declined
    "Connect anyway?" leaves the previous record intact (issue #248). A store
    that cannot be written prints one warning (none when ``quiet``, for
    `remo resume`, whose one line is already printed — FR-013) and never
    blocks the connection; the key is still forwarded (R5).
    """
    if key is None:
        return None

    def _record() -> None:
        from remo_cli.core import tab_records  # noqa: PLC0415
        from remo_cli.core.output import print_warning  # noqa: PLC0415

        try:
            tab_records.record(key, host_name, project)
        except tab_records.TabRecordError as e:
            if not quiet:
                print_warning(f"Could not remember this tab for 'remo resume': {e}")

    return _record


def auto_start_host(host):  # noqa: ANN001, ANN201
    """Start a stopped instance before anything talks to it; return the
    refreshed host (new IP). The provider decides, through its
    ``ConnectionSpec.pre_connect_hook``; a no-op for a provider without one.

    Shared by ``connect_to_host``, ``remo ide`` and ``remo resume``, which must
    start the instance *before* its host lookup or the lookup hits a stopped
    box / stale IP and falls back instead of resuming (spec 028 FR-014).

    The decision goes through ``core.start_consent``, the gate ``remo home``
    uses too (#379). The command names the host, which is the person's request
    to connect and so to start it: ``confirmed=True``, no prompt, as before.
    """
    from remo_cli.core import start_consent  # noqa: PLC0415
    from remo_cli.core.errors import ProviderError  # noqa: PLC0415
    from remo_cli.core.output import print_error  # noqa: PLC0415
    from remo_cli.core.ssh import run_pre_connect_hook  # noqa: PLC0415

    try:
        start_consent.gate_start(host, confirmed=True)
        return run_pre_connect_hook(host)
    except ProviderError as e:
        print_error(str(e))
        raise SystemExit(e.exit_code) from e


def _exit_on_provider_error(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Print a ``ProviderError`` and exit with its code.

    ``remo shell`` / ``remo resume`` are not provider commands, so they have no
    ``provider_command`` wrapper; the typed refusals the local host raises
    (setup not completed, ``-L`` on the local host) must still end as one
    actionable line, never a traceback.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        from remo_cli.core.errors import ProviderError  # noqa: PLC0415
        from remo_cli.core.output import print_error  # noqa: PLC0415

        try:
            return fn(*args, **kwargs)
        except ProviderError as e:
            print_error(str(e))
            raise SystemExit(e.exit_code) from e

    return wrapper


@_exit_on_provider_error
def connect_to_host(
    host,  # noqa: ANN001
    *,
    tunnels: tuple[str, ...] | list[str],
    no_open: bool,
    no_update_check: bool,
    project: str | None = None,
    exec_cmd: str | None = None,
    detach: bool = False,
    tab_key: str | None = None,
    auto_started: bool = False,
    on_connect: Callable[[], None] | None = None,
    new: bool = False,
    terminal: str | None = None,
) -> int | None:
    """Everything `remo shell` does once the host is resolved.

    Extracted so `remo resume` makes the *same* pre-connect checks (instance
    auto-start, version check / upgrade offer) before it connects (spec 028
    FR-014) — one code path, no drift. ``auto_started`` says the caller has
    already run :func:`auto_start_host` on *host* (resume does, before its
    lookup), so the instance-state query is not repeated. ``on_connect`` is
    passed through to :func:`shell_connect`, which calls it only once every
    pre-connect check and prompt has passed (issue #248).
    """
    from remo_cli.core.config import LOCAL_HOST_TYPE  # noqa: PLC0415
    from remo_cli.core.errors import OperationFailedError, PreconditionError  # noqa: PLC0415
    from remo_cli.core.ssh import probe_host_tools, shell_connect  # noqa: PLC0415
    from remo_cli.core.output import confirm, print_error, print_warning  # noqa: PLC0415
    from remo_cli.core.version import get_current_version, version_is_newer  # noqa: PLC0415

    if tunnels:
        from remo_cli.core.ssh import preflight_tunnels  # noqa: PLC0415

        # Refuse a bad or taken -L before anything connects: no instance
        # auto-start, version probe or upgrade offer first (spec 037 FR-004).
        preflight_tunnels(host, tunnels)

    if not auto_started:
        host = auto_start_host(host)

    # Pre-shell remote version check.
    #
    # Applies to every host type, added SSH hosts included. Feature 014 skipped
    # type="ssh" outright on the premise that such hosts "have no remo-managed
    # tooling" — true then, false since 022 gave them `remo configure`, which
    # runs the same shared `tasks/configure_dev_tools.yml` role list every
    # provider upgrade runs and writes the very `~/.remo-version` marker this
    # check reads. A configured added host is version-managed like any other,
    # and skipping it meant an arbitrarily stale one was never surfaced.
    #
    # What survives from FR-011 is narrower and lives in the no-marker branch
    # below: an added host that was never configured is a plain SSH box by the
    # operator's choice, and still drops straight into a login shell.
    menu_command = False
    pending_switch = False
    pending_host_kind: str | None = None
    if new or terminal is not None:
        probe = probe_host_tools(host)
        if probe.error is not None:
            raise OperationFailedError(f"Could not check terminal selection on '{host.name}': {probe.error}")
        if probe.info.multiplexer != "tmux" or not probe.info.terminal_selection:
            command = upgrade_command_hint(host, host_kind=probe.info.host_kind)
            raise PreconditionError(
                f"Host '{host.name}' does not support terminal selection yet. Run: {command}"
            )
    elif not no_update_check:
        local_version = get_current_version()
        # The probe also carries the host-info record (spec 030), so it runs
        # even when the local version is unknown; only the comparison is skipped.
        probe = probe_host_tools(host)
        menu_command = probe.info.menu_command
        # A configured host (it has a version marker) that has not switched from
        # Zellij to tmux yet (spec 033, FR-082): said once below, no new SSH call.
        pending_host_kind = "local" if probe.info.is_local_managed and host.type != LOCAL_HOST_TYPE else None
        pending_switch = (
            probe.error is None
            and probe.version is not None
            and probe.info.multiplexer != "tmux"
        )
        if local_version != "unknown":
            remote_version, remote_err = probe.version, probe.error
            # A host set up by `remo local setup` is upgraded by running that
            # on the host itself; remo configure/upgrade would fight it.
            locally_managed = (
                probe.info.is_local_managed and host.type != LOCAL_HOST_TYPE
            )

            should_update = False
            if remote_err is not None:
                # SSH itself failed — we can't tell whether the marker exists
                # or what version is on the box. Don't prompt to update from
                # an unknown baseline; surface the error so the user can fix
                # it (DNS, host key, auth, ...) and re-run.
                print_warning(
                    f"Could not check tools version on '{host.name}':\n"
                    f"  {remote_err}\n"
                    f"  Skipping update check; proceeding with connection."
                )
            elif remote_version is None and host.type == LOCAL_HOST_TYPE:
                # Unlike an added SSH host (a plain box by choice), the local
                # host's scripts ARE remo's: no marker means setup never
                # completed, and `remo shell` cannot work without them.
                raise PreconditionError(
                    "remo local setup has not completed on this machine — "
                    "run: remo local setup"
                )
            elif remote_version is None and host.type == "ssh":
                # An added host with no marker was never `remo configure`d.
                # Prompting to configure a box the operator deliberately left
                # unmanaged would nag on every single connect, so stay silent
                # (FR-011). Once configured it has a marker and takes the
                # ordinary comparison branches below.
                pass
            elif remote_version is None and locally_managed:
                _warn_locally_managed(host, "has no version info")
            elif remote_version is None:
                # No marker file on remote
                should_update = confirm(
                    f"Instance '{host.name}' has no version info. "
                    f"Run `{upgrade_command_hint(host)}`?",
                    default=True,
                )
            elif version_is_newer(local_version, remote_version) and locally_managed:
                _warn_locally_managed(
                    host, f"tools are v{remote_version}, local is v{local_version}"
                )
            elif version_is_newer(local_version, remote_version):
                # Remote is behind local
                should_update = confirm(
                    f"Instance '{host.name}' tools are v{remote_version}, "
                    f"local is v{local_version}. Run `{upgrade_command_hint(host)}`?",
                    default=True,
                )
            elif version_is_newer(remote_version, local_version):
                # Remote is ahead of local
                print_warning(
                    f"Instance '{host.name}' has newer tools (v{remote_version}) "
                    f"than your client (v{local_version}). "
                    f"Consider: remo self-update"
                )

            if should_update:
                from remo_cli.core.errors import ProviderError  # noqa: PLC0415

                try:
                    _run_tools_upgrade(host)
                    pending_switch = False  # the upgrade says what happened itself
                except ProviderError as e:
                    # The playbook log has already been dumped, but the SSH
                    # connection (and any remote project picker) would scroll
                    # it offscreen immediately. Pause so the user can read it.
                    print_error(f"Tools upgrade for '{host.name}' failed: {e}")
                    if not confirm(
                        "Connect anyway?",
                        default=False,
                    ):
                        raise SystemExit(e.exit_code) from e

    if pending_switch:
        print_warning(
            f"This host still uses Zellij: its switch to tmux is pending (live "
            f"sessions: run `{upgrade_command_hint(host, host_kind=pending_host_kind)}` "
            f"after ending them)."
        )

    return shell_connect(
        host,
        list(tunnels),
        no_open,
        project=project,
        detach=detach,
        exec_cmd=exec_cmd,
        tab_key=tab_key,
        on_connect=on_connect,
        menu_command=menu_command,
        new=new,
        terminal=terminal,
    )


def _warn_locally_managed(host, what: str) -> None:  # noqa: ANN001
    """Advice for a host that `remo local setup` manages (spec 030 FR-011)."""
    from remo_cli.core.output import print_warning  # noqa: PLC0415

    print_warning(
        f"Instance '{host.name}' {what}. It is managed from its own machine: "
        f"run `{upgrade_command_hint(host, host_kind='local')}` to update it."
    )


def upgrade_command_hint(host, *, host_kind: str | None = None) -> str:  # noqa: ANN001
    """Render the exact command that accepting the prompt will run (SC-003).

    Kept under this name because ``cli/resume.py`` imports it; the spelling
    itself lives in :func:`remo_cli.core.known_hosts.upgrade_command_for` so
    the web console and the configure guard name the same command (#243).
    """
    from remo_cli.core.known_hosts import upgrade_command_for  # noqa: PLC0415

    return upgrade_command_for(host, host_kind=host_kind)


def _run_tools_upgrade(host) -> None:  # noqa: ANN001
    """Refresh remo's tooling on *host*, whichever kind of host it is.

    Two paths onto the same shared ``tasks/configure_dev_tools.yml`` role list:
    ``providers.added.configure()`` for an added (type="ssh") host, and the
    provider's own ``update_entry()`` for a managed one. Must stay in step with
    :func:`upgrade_command_hint`, which promises the user exactly one of them.

    Raises :class:`~remo_cli.core.errors.ProviderError` on failure (including
    an unrecognized provider type — no more silent no-op).
    """
    from remo_cli.core.errors import PreconditionError  # noqa: PLC0415
    from remo_cli.core.output import print_info  # noqa: PLC0415
    from remo_cli.core.provider_registry import get_provider, is_provider_type  # noqa: PLC0415

    print_info(f"Upgrading instance '{host.name}'...")

    from remo_cli.core.config import LOCAL_HOST_TYPE  # noqa: PLC0415

    if host.type == LOCAL_HOST_TYPE:
        from remo_cli.providers import local  # noqa: PLC0415

        # `remo local setup` is idempotent and never escalates, so the
        # confirmed prompt is all the consent it needs.
        local.setup(assume_yes=True)
        return

    if host.type == "ssh":
        from remo_cli.providers import added  # noqa: PLC0415

        # assume_yes: the caller already confirmed the named `remo configure`
        # command. configure()'s own prompt warns about apt-upgrade and
        # passwordless sudo — consent the operator necessarily gave when this
        # host was first configured, which is what put the marker there that
        # brought us here. Provider upgrades don't re-prompt either.
        added.configure(name=host.name, assume_yes=True)
        return

    if not is_provider_type(host.type):
        raise PreconditionError(
            f"Unknown provider type '{host.type}' for '{host.name}'; cannot upgrade tools."
        )

    module = get_provider(host.type)
    module.update_entry(host)
