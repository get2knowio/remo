"""``remo ide`` — open a project's browser editor (spec 032).

Click wiring and the person-facing flow only; the host's work is
``providers/ide.py`` (``remo-host ide ...``) and the workstation's is
``core/ide.py`` (the forward, the address, the browser).

    remo ide [HOST] [-p PROJECT] [--no-open] [--port N]
    remo ide HOST --stop
    remo ide HOST --logout

The command stays in the foreground while the forward is open. Ctrl-C closes
the forward only (FR-005): the editor and the door keep running on the host
until ``--stop``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import click

from remo_cli.cli._json import json_command
from remo_cli.cli.inventory import complete_host_names, complete_project_names

if TYPE_CHECKING:
    from remo_cli.models.host import KnownHost


def _ask(prompt: str, yes: bool) -> bool:
    """One question, answered by ``--yes``; end of input declines (spec 035 FR-002)."""
    from remo_cli.core.output import confirm  # noqa: PLC0415

    return yes or confirm(prompt, yes_flag="--yes")


def _ensure_capable(host: KnownHost, yes: bool) -> None:
    """FR-002: a host that does not offer the editor needs an upgrade.

    The upgrade is the one `remo shell` offers (same command, same code), and
    is only offered where remo itself manages the host's tools."""
    from remo_cli.cli.shell import _run_tools_upgrade, upgrade_command_hint  # noqa: PLC0415
    from remo_cli.core.config import LOCAL_HOST_TYPE  # noqa: PLC0415
    from remo_cli.core.errors import PreconditionError, ProviderError  # noqa: PLC0415
    from remo_cli.core.output import print_error  # noqa: PLC0415
    from remo_cli.providers import ide as provider  # noqa: PLC0415

    reason = provider.ide_unavailable_reason(host)
    if reason is None:
        return
    if host.type == LOCAL_HOST_TYPE:
        raise PreconditionError(
            f"The browser editor is unavailable on this machine: {reason}. Run: remo local setup "
            "(it needs Caddy 2.11 or later on PATH; remo never installs it)"
        )
    command = upgrade_command_hint(host)
    if not _ask(
        f"Host '{host.name}' cannot run the browser editor: {reason}. Run `{command}`?", yes
    ):
        raise PreconditionError(
            f"Host '{host.name}' cannot run the browser editor: {reason}. Run: {command}"
        )
    try:
        _run_tools_upgrade(host)
    except ProviderError as e:
        print_error(f"Tools upgrade for '{host.name}' failed: {e}")
        raise
    again = provider.ide_unavailable_reason(host)
    if again is not None:
        raise PreconditionError(
            f"Host '{host.name}' still cannot run the browser editor: {again}. Run: {command}"
        )


def _choose_project(host: KnownHost, project: str | None) -> str:
    """FR-001: the named project, or the one the person picks from the enabled ones."""
    from remo_cli.core.errors import PreconditionError, UserAbortedError  # noqa: PLC0415
    from remo_cli.providers import ide as provider  # noqa: PLC0415

    if project:
        return project
    names = provider.list_enabled(host)
    if not names:
        raise PreconditionError(
            f"No project on '{host.name}' has the browser editor enabled. "
            f"Enable one: remo ide {host.name} -p PROJECT"
        )
    if len(names) == 1:
        return names[0]
    click.echo("Projects with the browser editor:", err=True)
    for index, name in enumerate(names, 1):
        click.echo(f"  {index}) {name}", err=True)
    try:
        choice = click.prompt("Open which project?", type=click.IntRange(1, len(names)), err=True)
    except click.Abort as e:
        raise UserAbortedError(
            "No project chosen. Choose one with: remo ide HOST -p PROJECT"
        ) from e
    return names[choice - 1]


def _prepare(host: KnownHost, project: str, yes: bool) -> tuple[bool, int | None]:
    """Ask what must be asked before the host changes anything.

    Returns ``recreate`` and the port of a loopback door already running on
    the host (local hosts), if any."""
    from remo_cli.core.errors import PreconditionError, UserAbortedError  # noqa: PLC0415
    from remo_cli.core.output import print_info, print_warning  # noqa: PLC0415
    from remo_cli.providers import ide as provider  # noqa: PLC0415

    st = provider.status(host, project)
    if not st.enabled:
        if not _ask(
            f"Enable the browser editor for '{project}'? This creates an empty .remo-ide "
            "file in the project (kept out of git where it is a repository).",
            yes,
        ):
            raise UserAbortedError(
                f"The browser editor is not enabled for '{project}'. Enable it: remo ide {host.name} -p {project}"
            )
        excluded = provider.enable(host, project)
        print_info(f"Enabled the browser editor for '{project}'.")
        if not excluded:
            print_warning(
                "The project is not a git repository, or its exclude file could not be written; add .remo-ide to its ignore list."
            )
    if st.devcontainer and not st.runtime_supported:
        raise PreconditionError(
            f"'{host.name}' runs the reference devcontainer CLI, which cannot mount the editor "
            "read-only. The editor needs deacon: rebuild the host with --devcontainer-runtime deacon."
        )
    if st.devcontainer and st.mounted is False and st.container in ("running", "stopped"):
        return _ask_recreate(host, project, st.terminals, yes), st.door_port
    return False, st.door_port


def _ask_recreate(host: KnownHost, project: str, terminals: int | None, yes: bool) -> bool:
    from remo_cli.core.errors import UserAbortedError  # noqa: PLC0415

    ending = (
        f"It ends its {terminals} open terminal(s)" if terminals else "It ends its open terminals"
    )
    if not _ask(
        f"'{project}' has a dev container made before the browser editor existed. "
        f"The editor needs it recreated. {ending}; your files are untouched. Recreate it?",
        yes,
    ):
        raise UserAbortedError(
            "The dev container was not recreated, so the editor was not started."
        )
    return True


@click.command("ide")
@click.argument("host", required=False, default=None, shell_complete=complete_host_names)
@click.option(
    "-p",
    "--project",
    default=None,
    shell_complete=complete_project_names,
    help="The project to open (default: pick from the host's enabled projects).",
)
@click.option(
    "--no-open", is_flag=True, default=False, help="Do not open a browser, and mint no login link."
)
@click.option(
    "--port",
    type=int,
    default=None,
    metavar="PORT",
    help="Use this local port (default: a free one).",
)
@click.option("--yes", "-y", is_flag=True, default=False, help="Answer yes to every question.")
@click.option(
    "--stop", is_flag=True, default=False, help="Stop every editor and the front door on HOST."
)
@click.option(
    "--logout", is_flag=True, default=False, help="Invalidate every editor login on HOST."
)
@json_command
def ide(
    host: str | None,
    project: str | None,
    no_open: bool,
    port: int | None,
    yes: bool,
    stop: bool,
    logout: bool,
) -> None:
    """Open a project's editor in your browser.

    The editor runs inside the project's dev container and is reached through
    a loopback port on this machine, forwarded over SSH. The command stays in
    the foreground; Ctrl-C closes the forward only, the editor keeps running
    on the host until `remo ide HOST --stop`.

    Examples:

      remo ide my-host -p my-app
      remo ide my-host --stop
    """
    from remo_cli.core.ssh import resolve_remo_host  # noqa: PLC0415

    if stop and logout:
        raise click.UsageError("--stop and --logout cannot be used together")
    if (stop or logout) and (project or no_open or port is not None):
        raise click.UsageError("--stop and --logout take only a host")
    target = resolve_remo_host(host)
    if stop or logout:
        _stop_or_logout(target, stop=stop)
        return
    _open(target, project, no_open=no_open, port=port, yes=yes)


def _stop_or_logout(host: KnownHost, *, stop: bool) -> None:
    from remo_cli.core.output import print_info, print_success  # noqa: PLC0415
    from remo_cli.providers import ide as provider  # noqa: PLC0415

    # No pre-connect step: stopping must never start a stopped instance.
    if stop:
        editors, door = provider.stop(host)
        print_success(
            f"Stopped {editors} editor(s)"
            + (" and the front door" if door else "")
            + f" on '{host.name}'. Terminals are untouched."
        )
    else:
        provider.logout(host)
        print_success(f"Every editor login on '{host.name}' is now invalid.")
        print_info("Open an editor again with: remo ide " + host.name)


def _open(
    host: KnownHost, project: str | None, *, no_open: bool, port: int | None, yes: bool
) -> None:
    from remo_cli.cli.shell import auto_start_host  # noqa: PLC0415
    from remo_cli.core import ide as workstation  # noqa: PLC0415
    from remo_cli.core.config import LOCAL_HOST_TYPE  # noqa: PLC0415
    from remo_cli.core.errors import OperationFailedError, PreconditionError  # noqa: PLC0415
    from remo_cli.core.output import print_success  # noqa: PLC0415
    from remo_cli.providers import ide as provider  # noqa: PLC0415

    local = host.type == LOCAL_HOST_TYPE
    # Refuse a bad or taken --port before anything connects (as `remo shell -L`).
    # The local host's door may already listen on a port of its own, so its
    # port is chosen once the host has said which one that is.
    if not local:
        chosen = workstation.choose_port(port)
    elif port is not None and not 1 <= port <= 65535:
        raise PreconditionError(f"--port {port}: a port is 1 to 65535")
    host = auto_start_host(host)
    _ensure_capable(host, yes)
    name = _choose_project(host, project)
    recreate, running_port = _prepare(host, name, yes)
    if local:
        chosen = _local_door_port(host, port, running_port)
    door = f"tcp:{chosen}" if local else "unix"
    # On stderr: stdout's first line is the address (FR-004).
    click.echo(
        f"Starting the editor for '{name}' on '{host.name}' (a first start may build "
        "the dev container, which can take several minutes)...",
        err=True,
    )

    try:
        result = provider.open_editor(host, name, door=door, mint=not no_open, recreate=recreate)
    except provider.NeedsRecreate:
        result = provider.open_editor(
            host, name, door=door, mint=not no_open, recreate=_ask_recreate(host, name, None, yes)
        )

    if local:
        if result.door_port is None:
            raise OperationFailedError("the host returned no door port")
        served = result.door_port
        forward = None
    else:
        if result.door_socket is None:
            raise OperationFailedError("the host returned no door socket")
        served = chosen
        forward = workstation.Forward(
            workstation.forward_argv(host, chosen, door_socket=result.door_socket), chosen
        )

    address = workstation.origin(result.label, result.host_id, served)
    if forward is None:
        _finish(address, result.secret, name, no_open=no_open, foreground=False)
        return
    with forward:
        forward.start()
        forward.wait_ready()
        _finish(address, result.secret, name, no_open=no_open, foreground=True)
        try:
            forward.wait()
        except KeyboardInterrupt:
            click.echo("", err=True)
        print_success(
            "Forward closed. The editor keeps running; stop it with: remo ide "
            + host.name
            + " --stop"
        )


def _local_door_port(host: KnownHost, requested: int | None, running: int | None) -> int:
    """The local host's door port: the one its running door has, else --port or a free one.

    The host runs one door; a request for another port while it runs would be
    refused (exit 16), and --port on the running port would fail the bind check."""
    from remo_cli.core import ide as workstation  # noqa: PLC0415
    from remo_cli.core.errors import PreconditionError  # noqa: PLC0415

    if running is None:
        return workstation.choose_port(requested)
    if requested is not None and requested != running:
        raise PreconditionError(
            f"The editor's door on this machine already listens on port {running}. "
            f"Use --port {running}, or stop it first: remo ide {host.name} --stop"
        )
    return running


def _finish(
    address: str, secret: str | None, project: str, *, no_open: bool, foreground: bool
) -> None:
    from remo_cli.core import ide as workstation  # noqa: PLC0415
    from remo_cli.core.output import print_info, print_warning  # noqa: PLC0415

    # The address without the secret is the only thing printed (FR-004, FR-012).
    click.echo(address)
    if secret is None or no_open:
        print_info(
            "No login link was made (--no-open): the address opens the editor only in a browser "
            f"that already holds this project's cookie. Run `remo ide HOST -p {project}` without --no-open for a login link."
        )
    elif not workstation.open_in_browser(workstation.login_url(address, secret)):
        print_warning(
            "No browser could be opened. The login link is single-use and was not printed; "
            "run remo ide again from a machine with a browser."
        )
    if foreground:
        print_info("Forwarding is open. Press Ctrl-C to close it (the editor keeps running).")
    else:
        print_info("The editor runs on this machine; stop it with: remo ide HOST --stop")
