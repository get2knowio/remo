"""remo shell command - Connect to a remote environment."""

from __future__ import annotations

from typing import TYPE_CHECKING

import click

from remo_cli.cli.inventory import complete_host_names, complete_project_names
from remo_cli.cli.preconnect import exit_on_provider_error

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
@click.option(
    "--terminal", metavar="N|NAME", help="Open an existing project terminal (requires -p)."
)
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

    host = exit_on_provider_error(resolve_remo_host)(name)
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


@exit_on_provider_error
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
    FR-014) — one code path, no drift; the steps themselves live in
    ``cli/preconnect.py``, shared with `remo ide` (#372). ``auto_started``
    says the caller has already run
    :func:`~remo_cli.cli.preconnect.pre_connect` on *host* (resume does,
    before its lookup), so the instance-state query is not repeated. ``on_connect`` is
    passed through to :func:`shell_connect`, which calls it only once every
    pre-connect check and prompt has passed (issue #248).
    """
    from remo_cli.cli.preconnect import check_host_tools, pre_connect  # noqa: PLC0415
    from remo_cli.core.ssh import shell_connect  # noqa: PLC0415

    # Refuse a bad or taken -L, then start a stopped instance (spec 037
    # FR-004, spec 028 FR-014); then the tools check and its upgrade offer.
    host = pre_connect(host, tunnels=tunnels, auto_started=auto_started)
    menu_command = check_host_tools(
        host,
        no_update_check=no_update_check,
        terminal_selection=new or terminal is not None,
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
