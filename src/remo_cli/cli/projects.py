"""``remo projects`` — manage any host's project list from here (spec 030, R8).

Click wiring only; the work is in ``providers/projects.py``.
"""

from __future__ import annotations

import click

from remo_cli.cli._json import json_command
from remo_cli.cli.inventory import complete_host_names
from remo_cli.cli.providers.factory import provider_command


@click.group("projects")
def projects() -> None:
    """Manage the projects on a host: list, add, remove, move.

    HOST resolves like `remo shell HOST` (including the `local` host). `add`
    registers a folder in place; `move` copies a project to another host and
    keeps the original as a backup (`remo projects backups`).
    """


@projects.command("list")
@click.argument("host", shell_complete=complete_host_names)
@provider_command
def list_(host: str) -> None:
    """List HOST's projects and their open terminal counts."""
    from remo_cli.providers import projects as provider  # noqa: PLC0415

    target = provider.resolve_host(host)
    click.echo(provider.render_projects(provider.list_projects(target), target))


@projects.command("add")
@click.argument("host", shell_complete=complete_host_names)
@click.argument("path")
@click.option("--name", default=None, help="Project name (default: the folder name).")
@provider_command
def add(host: str, path: str, name: str | None) -> None:
    """Add an existing folder PATH on HOST as a project, in place.

    PATH is a path on HOST. Quote a leading ~ ('~/code/app') so HOST expands
    it: unquoted, your shell expands it to this machine's home first.
    """
    from remo_cli.providers import projects as provider  # noqa: PLC0415

    provider.add_project(provider.resolve_host(host), path, name)


@projects.command("remove")
@click.argument("host", shell_complete=complete_host_names)
@click.argument("name")
@provider_command
def remove(host: str, name: str) -> None:
    """Remove NAME from HOST's project list. The folder is left untouched."""
    from remo_cli.providers import projects as provider  # noqa: PLC0415

    provider.remove_project(provider.resolve_host(host), name)


_JSON_HELP = "Print one JSON document on stdout."


@projects.command("move")
@click.argument("name")
@click.option(
    "--to", "to", required=True, shell_complete=complete_host_names, help="Destination host."
)
@click.option(
    "--from",
    "from_",
    default=None,
    shell_complete=complete_host_names,
    help="Source host (default: the one other host that lists NAME).",
)
@click.option(
    "--path", default=None, help="Folder on the destination (default: its projects folder)."
)
@click.option("--include-ignored", is_flag=True, default=False, help="Also copy files Git ignores.")
@click.option(
    "--delete-source",
    is_flag=True,
    default=False,
    help=(
        "Delete the source checkout after verification instead of keeping a backup. Files Git ignores "
        "are deleted too unless --include-ignored copied them."
    ),
)
@click.option("--yes", "-y", is_flag=True, default=False, help="Do not ask for confirmation.")
@click.option("--json", "as_json", is_flag=True, default=False, help=_JSON_HELP)
@json_command
def move(
    name: str,
    to: str,
    from_: str | None,
    path: str | None,
    include_ignored: bool,
    delete_source: bool,
    yes: bool,
    as_json: bool,
) -> None:
    """Move project NAME to host --to, keeping every change.

    Copies the checkout as it is — uncommitted and untracked work, branches,
    stashes, hooks — then verifies the copy before retiring the source, which
    is kept as a backup (see `remo projects backups`). Files Git ignores stay
    behind unless --include-ignored. The dev container is rebuilt on the
    destination the first time the project starts there.

    Asks before stopping a project that is open and before --delete-source;
    with no answer (end of input), or with --json and no --yes, nothing is
    moved. A move that stops part-way says what is where; run the same
    command again to finish it.

    \b
    Examples:
      remo projects move app --to box
      remo projects move app --to local
      remo projects move app --from box --to other-box --yes --json
    """
    from remo_cli.core.output import confirm, emit_json  # noqa: PLC0415
    from remo_cli.providers import project_move as provider  # noqa: PLC0415

    def ask(prompt: str) -> bool:
        if yes:
            return True
        if as_json:
            click.echo(
                f"{prompt} — a confirmation is needed and --json never prompts; re-run with --yes.",
                err=True,
            )
            return False
        return confirm(prompt, yes_flag="--yes")

    result = provider.move_project(
        provider.MoveOptions(
            name=name,
            to=to,
            from_=from_,
            path=path,
            include_ignored=include_ignored,
            delete_source=delete_source,
        ),
        confirm=ask,
    )
    if as_json:
        emit_json({"move": result.to_dict()})
    else:
        click.echo(provider.render_move_result(result))


@projects.group("backups")
def backups() -> None:
    """Backups a host keeps of projects moved away from it.

    A move keeps the source checkout as a hidden, dated folder beside where it
    was. Backups are never removed on their own.
    """


@backups.command("list")
@click.argument("host", shell_complete=complete_host_names)
@click.option("--json", "as_json", is_flag=True, default=False, help=_JSON_HELP)
@json_command
def backups_list(host: str, as_json: bool) -> None:
    """List HOST's project backups."""
    from remo_cli.core.output import emit_json  # noqa: PLC0415
    from remo_cli.providers import project_move as provider  # noqa: PLC0415

    target = provider.resolve_host(host)
    found = provider.list_backups(target)
    if as_json:
        emit_json({"host": host, "backups": [b.to_dict() for b in found]})
    else:
        click.echo(provider.render_backups(found, target))


@backups.command("remove")
@click.argument("host", shell_complete=complete_host_names)
@click.argument("backup_id")
@click.option("--yes", "-y", is_flag=True, default=False, help="Do not ask for confirmation.")
@json_command
def backups_remove(host: str, backup_id: str, yes: bool) -> None:
    """Delete backup BACKUP_ID on HOST, folder and all.

    Asks first; with no answer (end of input) nothing is deleted.
    """
    from remo_cli.core.errors import UserAbortedError  # noqa: PLC0415
    from remo_cli.core.output import confirm, print_success  # noqa: PLC0415
    from remo_cli.providers import project_move as provider  # noqa: PLC0415

    target = provider.resolve_host(host)
    backup = provider.find_backup(target, backup_id)
    if not yes and not confirm(
        f"Delete backup {backup.id} of {backup.project} ({backup.path}) on {target.name}?",
        yes_flag="--yes",
    ):
        raise UserAbortedError("Not deleted.")
    provider.remove_backup(target, backup.id)
    print_success(f"Deleted backup {backup.id} of {backup.project} on {target.name}.")
