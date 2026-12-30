"""remo local — this machine as a remo host (spec 029). Click wiring only."""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Iterator
from typing import Any

import click

from remo_cli.cli._json import json_command
from remo_cli.cli.providers.factory import provider_command


@click.group("local")
def local() -> None:
    """Use this machine as a remo host — no SSH, no VM.

    Run 'remo local setup' once, add existing checkouts with 'remo local add',
    then work with 'remo shell'. No shell startup file is touched; missing
    prerequisites are installed only if you agree (or pass --yes).
    """


_YES_HELP = (
    "Do not ask for confirmation: install the missing prerequisites remo can install "
    "(and, on setup, apply --allow-ssh-resume) without asking."
)
_JSON_HELP = "Print one JSON document on stdout; never asks (installs only with --yes)."


def _report_document(report: object | None) -> dict[str, Any]:
    from remo_cli.providers.local import InstallReport  # noqa: PLC0415

    return report.to_dict() if isinstance(report, InstallReport) else {}


@contextlib.contextmanager
def _stdout_to_stderr() -> Iterator[None]:
    """Keep stdout for the one JSON document while the provider runs (spec 043 FR-024).

    Python-level output is redirected, and so is file descriptor 1 itself where
    there is one, so a child process that writes to the inherited stdout (the
    package manager, an Ansible play passed through by ``REMO_VERBOSE=1``,
    ``sudo``) lands on stderr too.
    """
    saved: int | None = None
    out_fd = -1
    try:
        sys.stdout.flush()
        out_fd = sys.stdout.fileno()
        err_fd = sys.stderr.fileno()
        saved = os.dup(out_fd)
        os.dup2(err_fd, out_fd)
    except (AttributeError, OSError, ValueError):
        # No real descriptor (a test runner's buffer): Python-level only.
        if saved is not None:
            os.close(saved)
        saved = None
    try:
        with contextlib.redirect_stdout(sys.stderr):
            yield
    finally:
        if saved is not None:
            with contextlib.suppress(OSError, ValueError):
                sys.stderr.flush()
            os.dup2(saved, out_fd)
            os.close(saved)


@local.command("setup")
@click.option("--name", default=None, help="Name for the local host (default: local).")
@click.option(
    "--projects-dir",
    default=None,
    metavar="DIR",
    help="A folder whose subfolders are all projects; '' clears it.",
)
@click.option("--yes", "assume_yes", is_flag=True, default=False, help=_YES_HELP)
@click.option(
    "--allow-ssh-resume/--no-allow-ssh-resume",
    "ssh_resume",
    default=None,
    help=(
        "Let `remo resume` work when this machine is reached over SSH, by adding "
        "(or, with --no-, removing) an sshd AcceptEnv drop-in. Uses sudo; "
        "default: SSH configuration is not touched."
    ),
)
@click.option(
    "--verbose", "-v", is_flag=True, default=False, help="Stream raw ansible-playbook output."
)
@click.option("--json", "as_json", is_flag=True, default=False, help=_JSON_HELP)
@json_command
def setup(
    name: str | None,
    projects_dir: str | None,
    assume_yes: bool,
    ssh_resume: bool | None,
    verbose: bool,
    as_json: bool,
) -> int | None:
    """Install remo's host scripts for this machine and register it.

    Detects the tools it needs. Missing ones that this machine's package
    manager (Homebrew, apt, dnf or pacman) carries are offered as one command
    and installed only if you answer yes (or pass --yes); without a terminal
    the command is printed and nothing is installed. Then it installs scripts
    under ~/.local/bin and state under ~/.local/state/remo, and registers the
    one local host. Safe to re-run: a second run changes nothing.
    """
    from remo_cli.core.validation import validate_name  # noqa: PLC0415
    from remo_cli.providers import local as provider  # noqa: PLC0415

    if as_json and verbose:
        raise click.UsageError(
            "--json cannot be combined with --verbose: the verbose play writes to stdout."
        )
    if name is not None:
        validate_name(name)
    kwargs: dict[str, Any] = {
        "name": name,
        "projects_dir": projects_dir,
        "assume_yes": assume_yes,
        "verbose": verbose,
        "ssh_resume": ssh_resume,
        "install_yes": assume_yes,
    }
    if not as_json:
        provider.setup(**kwargs)
        _refresh_stale_completions()
        return None

    from remo_cli.core.errors import ProviderError  # noqa: PLC0415
    from remo_cli.core.output import emit_json, json_error_document, print_error  # noqa: PLC0415

    seen: list[object] = []
    try:
        with _stdout_to_stderr():
            result = provider.setup(**kwargs, json_output=True, on_report=seen.append)
    except ProviderError as exc:
        print_error(str(exc))
        emit_json({**json_error_document(exc), **_report_document(seen[0] if seen else None)})
        return exc.exit_code
    with _stdout_to_stderr():
        _refresh_stale_completions()
    emit_json(
        {
            **_report_document(seen[0] if seen else None),
            "setup": {"name": result.name, "changed": result.changed},
        }
    )
    return None


def _refresh_stale_completions() -> None:
    """Regenerate any completion script an older remo wrote.

    Upgrading remo leaves every installed completion script stamped with the
    old version, and every command then nudges until the person runs
    ``remo completion install SHELL``. Setup is where they act on an upgrade,
    so it does that here, for scripts already installed only: it never
    installs completion for a shell nobody opted into, and never edits an rc
    file (the existing loader line, if any, already points at the script).
    """
    import remo_cli  # noqa: PLC0415
    from remo_cli.cli.main import render_completion_script  # noqa: PLC0415
    from remo_cli.core.completion import install, installed_version, stale_shells  # noqa: PLC0415
    from remo_cli.core.output import print_info, print_warning  # noqa: PLC0415

    try:
        stale = stale_shells(remo_cli.__version__)
    except OSError:
        return
    for shell in stale:
        version = installed_version(shell)
        was = f"remo {version}" if version else "an older remo"
        try:
            outcome = install(shell, render_completion_script(shell) + "\n", edit_rc=False)
        except (OSError, click.ClickException) as exc:
            print_warning(
                f"Could not refresh the {shell} completion script ({exc}); "
                f"run: remo completion install {shell}"
            )
            continue
        print_info(
            f"Refreshed the {shell} completion script (it was from {was}): {outcome.script_path}"
        )


@local.command("check")
@click.option("--yes", "assume_yes", is_flag=True, default=False, help=_YES_HELP)
@click.option("--json", "as_json", is_flag=True, default=False, help=_JSON_HELP)
@json_command
def check(assume_yes: bool, as_json: bool) -> int:
    """Report which prerequisites are present, and offer to install the missing ones.

    Read-only unless you accept the offered install (or pass --yes); without a
    terminal, or with --json and no --yes, it only prints the command. Exits 0
    when every required tool is present, 1 otherwise.
    """
    from remo_cli.providers import local as provider  # noqa: PLC0415

    if not as_json:
        report = provider.ensure_prerequisites(
            verb="check", install_yes=assume_yes, show_table=True
        )
        provider.require_prerequisites(report, "check")
        click.echo()
        click.echo(provider.local_setup_state())
        return 1 if provider.missing_required(report.results) else 0

    from remo_cli.core.errors import ProviderError  # noqa: PLC0415
    from remo_cli.core.output import emit_json, json_error_document, print_error  # noqa: PLC0415

    seen: list[object] = []
    try:
        with _stdout_to_stderr():
            report = provider.ensure_prerequisites(
                verb="check", install_yes=assume_yes, json_output=True, show_table=True
            )
            seen.append(report)
            provider.require_prerequisites(report, "check")
    except ProviderError as exc:
        print_error(str(exc))
        emit_json(
            {
                **json_error_document(exc),
                **_report_document(seen[0] if seen else None),
                "local_host": provider.local_host_summary(),
            }
        )
        return exc.exit_code
    emit_json({**report.to_dict(), "local_host": provider.local_host_summary()})
    return 1 if provider.missing_required(report.results) else 0


@local.command("add")
@click.argument("path", type=click.Path(file_okay=False))
@click.option("--name", default=None, help="Project name (default: the folder name).")
@provider_command
def add(path: str, name: str | None) -> None:
    """Add an existing checkout in place — it is never copied or moved."""
    from remo_cli.providers import local as provider  # noqa: PLC0415

    provider.add_project(path, name)


@local.command("remove")
@click.argument("name")
@provider_command
def remove(name: str) -> None:
    """Remove NAME from the project list. The folder is left untouched."""
    from remo_cli.providers import local as provider  # noqa: PLC0415

    provider.remove_project(name)


@local.command("list")
@provider_command
def list_() -> None:
    """List this machine's projects."""
    from remo_cli.providers import local as provider  # noqa: PLC0415

    click.echo(provider.render_projects(provider.list_projects()))
