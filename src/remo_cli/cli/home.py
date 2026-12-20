"""``remo home`` — a local browser launcher for projects across hosts (spec 042).

Layer: cli (Click wiring only). The server is ``core/home_server.py``, what it
does is ``providers/home.py``. Imports are lazy so ``remo --help`` never loads
the server.

    remo home [--port PORT] [--no-open] [--timeout SECONDS] [--verbose]

Streams (contracts/cli.md): stdout carries exactly one line, Home's address.
The sign-in link (a single-use secret) goes to the browser launcher, and to
stderr only when ``--no-open`` is given or no browser could be opened.
"""

from __future__ import annotations

import signal
import sys
import threading
from typing import Any

import click

from remo_cli.cli._json import json_command


def _stdin_is_tty() -> bool:
    try:
        return bool(sys.stdin.isatty())
    except (AttributeError, ValueError):
        return False


def _read_line() -> str:
    return sys.stdin.readline()


def _note(text: str) -> None:
    click.echo(text, err=True)


def _join(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def exit_summary(forwards: dict[str, list[str]]) -> str:
    """What stopping Home changed: which tabs lost their connection and how to reopen them."""
    if not forwards:
        return "Home stopped. It held no forwards; nothing else was changed."
    hosts = sorted(forwards)
    tabs = [f"{project} ({host})" for host in hosts for project in forwards[host]]
    first = next(((host, p) for host in hosts for p in forwards[host]), None)
    reopen = "`remo home`"
    if first is not None:
        reopen += f" or `remo ide {first[0]} -p {first[1]}`"
    lost = f": project tabs for {_join(tabs)} lost their connection" if tabs else ""
    return (
        f"Home stopped. Its forwards to {_join(hosts)} are closed{lost}. Reopen with {reopen}. "
        "Editors, terminals and jobs on the hosts keep running; local projects stay reachable."
    )


def _install_signals(stop: threading.Event) -> dict[int, Any]:
    previous: dict[int, Any] = {}
    names = ("SIGINT", "SIGTERM", "SIGHUP")
    for name in names:
        signum = getattr(signal, name, None)
        if signum is None:
            continue
        try:
            previous[signum] = signal.signal(signum, lambda *_: stop.set())
        except ValueError:  # not the main thread (embedded use): the caller stops Home itself
            pass
    return previous


def _restore_signals(previous: dict[int, Any]) -> None:
    for signum, handler in previous.items():
        try:
            signal.signal(signum, handler)
        except ValueError:
            pass


@click.command("home")
@click.option(
    "--port",
    type=int,
    default=None,
    metavar="PORT",
    help="Serve Home on this loopback port (default: a free one).",
)
@click.option(
    "--no-open",
    is_flag=True,
    default=False,
    help="Do not open a browser; print the sign-in link on stderr.",
)
@click.option(
    "--timeout",
    type=click.FloatRange(min=0.5, max=120),
    default=5.0,
    show_default=True,
    help="Seconds to wait for each host while listing projects.",
)
@click.option(
    "--verbose",
    is_flag=True,
    default=False,
    help="Log one line per request on stderr (no secrets).",
)
@json_command
def home(port: int | None, no_open: bool, timeout: float, verbose: bool) -> None:
    """Open a local page that lists your projects across hosts and opens their editors.

    Home runs in the foreground on this machine's loopback address only, behind
    a single-use sign-in link. It lists every project on every registered host
    (read-only: refreshing never starts anything), and opens a project's browser
    editor in its own tab through the same path as `remo ide`. Closing it ends
    only the forwards it started; editors, terminals and jobs keep running.

    \b
    Examples:
      remo home
      remo home --no-open --port 8765
    """
    from remo_cli.core import ide as workstation
    from remo_cli.core.errors import PreconditionError
    from remo_cli.core.home_server import HomeServer
    from remo_cli.core.output import print_warning
    from remo_cli.providers.home import HomeService

    if port is not None and not 1 <= port <= 65535:
        raise PreconditionError(f"--port {port}: a port is 1 to 65535")

    service = HomeService(timeout=timeout, warn=print_warning)
    server = HomeServer(service, port=port, verbose=verbose)  # binds: a busy port ends here
    stop = threading.Event()
    previous = _install_signals(stop)
    announced = False
    try:
        service.refresh()  # an unreadable registry ends here, before anything is announced
        server.start()
        announced = True
        click.echo(server.address)
        _note("Home is running; press Ctrl-C to stop.")
        interactive = _stdin_is_tty()
        if interactive:
            _note("Press Enter for a new sign-in link.")
        link = server.issue_login_link()
        if no_open or not workstation.open_in_browser(link):
            _note(f"Open this single-use sign-in link in your browser: {link}")
        if interactive:
            threading.Thread(
                target=_enter_loop, args=(server, stop), name="remo-home-stdin", daemon=True
            ).start()
        try:
            while not stop.wait(0.2):
                pass
        except KeyboardInterrupt:
            pass
    finally:
        _restore_signals(previous)
        server.stop()
        forwards = service.shutdown()
        if announced:
            _note(exit_summary(forwards))


def _enter_loop(server: Any, stop: threading.Event) -> None:
    """Enter on a terminal prints a fresh link; end of input only stops listening."""
    while not stop.is_set():
        try:
            line = _read_line()
        except (OSError, ValueError):
            return
        if line == "":
            return
        _note(f"New single-use sign-in link: {server.issue_login_link()}")
