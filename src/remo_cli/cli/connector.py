"""remo connector — Click wiring only (specs/025-ssm-connector,
contracts/cli.md). Business logic lives in `providers/connector.py`; pure
contract helpers in `core/connector.py`. No `remo_cli.web` import."""

from __future__ import annotations

import sys

import click

from remo_cli.cli._json import json_command
from remo_cli.cli.providers.factory import provider_command


@click.group()
def connector() -> None:
    """Preview: SSM connector — enroll a host as a hybrid-activated managed
    node and attach through the remo-attach session document. Verified for
    one deployment shape so far; see docs/ssm-connector.md."""


@connector.command("attach")
@click.argument("target")
@provider_command
def attach_cmd(target: str) -> int:
    """Invoked by the remo-attach session document; not for interactive use."""
    from remo_cli.providers.connector import attach as provider_attach  # noqa: PLC0415

    return provider_attach(target)


@connector.command("document")
@click.option(
    "--name",
    "name_only",
    is_flag=True,
    default=False,
    help="Print only the document name (remo-attach), for scripting create-document.",
)
def document_cmd(name_only: bool) -> None:
    """Print the shipped remo-attach session document, unchanged."""
    from remo_cli.providers.connector import document as provider_document  # noqa: PLC0415
    from remo_cli.providers.connector import document_name as provider_document_name  # noqa: PLC0415

    if name_only:
        click.echo(provider_document_name())
        return
    provider_document()


@connector.command("host-key-policy", hidden=True)
def host_key_policy_cmd() -> None:
    """Print the SSH host-key policy implemented by this connector binary."""
    from remo_cli.core.connector import SSH_HOST_KEY_POLICY  # noqa: PLC0415

    click.echo(SSH_HOST_KEY_POLICY)


@connector.command("enroll")
@click.argument("name")
@click.option(
    "--activation-id", "activation_id", required=True, help="Hybrid activation ID (not a secret)."
)
@click.option("--region", required=True, help="AWS region the activation was created in.")
@click.option(
    "--expose",
    "expose",
    multiple=True,
    required=True,
    metavar="HOST/PROJECT",
    help="Host/project pair to expose; repeatable. HOST may be NAME itself (self-target).",
)
@click.option(
    "--run-as-user",
    "run_as_user",
    default=None,
    metavar="USER",
    help="Dedicated non-admin run-as account (default: remo-connector).",
)
@click.option(
    "--remo-version",
    "remo_version",
    default=None,
    metavar="VERSION",
    help="Exact GitHub release to install on the connector (default: this CLI's version, "
    "when this CLI is an installed release).",
)
@click.option(
    "--remo-source",
    "remo_source",
    default=None,
    metavar="SPEC",
    help="PEP 508 / git spec for remo-cli (Constitution IX Tier 1 testing); mutually "
    "exclusive with --remo-version.",
)
@click.option(
    "--verbose",
    "-v",
    "verbose",
    is_flag=True,
    default=False,
    help="Stream raw ansible-playbook output.",
)
@provider_command
def enroll_cmd(
    name: str,
    activation_id: str,
    region: str,
    expose: tuple[str, ...],
    run_as_user: str | None,
    remo_version: str | None,
    remo_source: str | None,
    verbose: bool,
) -> int:
    """Turn the registered host NAME into a connector (idempotent).

    The activation code is read from a hidden, non-echoing prompt when
    stdin is a TTY, or as one line from stdin when piped — never from a
    flag or an environment variable. It is asked for only when NAME is not
    registered yet: activation codes are single-use, so re-running on a
    registered connector needs none.
    """
    from remo_cli.core.connector import PREVIEW_NOTICE, RUN_AS_USER_DEFAULT  # noqa: PLC0415
    from remo_cli.core.output import print_info  # noqa: PLC0415
    from remo_cli.providers.connector import prepare_enroll, run_enroll  # noqa: PLC0415

    click.echo(PREVIEW_NOTICE, err=True)

    if remo_version and remo_source:
        raise click.UsageError("--remo-version and --remo-source are mutually exclusive")

    plan = prepare_enroll(
        name,
        activation_id=activation_id,
        region=region,
        expose=expose,
        run_as_user=run_as_user or RUN_AS_USER_DEFAULT,
        remo_version=remo_version,
        remo_source=remo_source,
    )

    code: str | None = None
    if not plan.needs_code:
        print_info(f"Connector {name} is already registered: no activation code needed.")
    elif sys.stdin.isatty():
        code = click.prompt("Activation code", hide_input=True)
    else:
        code = sys.stdin.readline().rstrip("\n")

    return run_enroll(plan, code=code, verbose=verbose)


@connector.command("status")
@click.argument("name")
@provider_command
def status_cmd(name: str) -> int:
    """Show a connector's agent state, managed-node id, region, and exposed targets."""
    from remo_cli.providers.connector import status as provider_status  # noqa: PLC0415

    return provider_status(name)


_JSON_HELP = "Print one JSON document on stdout."


def _change_exposure(name: str, pair: str, *, expose: bool, as_json: bool) -> None:
    from remo_cli.core.output import emit_json, print_info, print_success  # noqa: PLC0415
    from remo_cli.providers.connector import change_exposure  # noqa: PLC0415

    change = change_exposure(name, pair, expose=expose)
    if as_json:
        emit_json({"exposure": change.to_dict()})
    elif change.changed:
        print_success(change.message())
    else:
        print_info(change.message())


@connector.command("expose")
@click.argument("name")
@click.argument("pair", metavar="HOST/PROJECT")
@click.option("--json", "as_json", is_flag=True, default=False, help=_JSON_HELP)
@json_command
def expose_cmd(name: str, pair: str, as_json: bool) -> None:
    """Expose one HOST/PROJECT on the enrolled connector NAME.

    Edits the connector's exposure file in place over SSH; nothing is
    reinstalled. HOST must already be one the connector reaches (exposed at
    enrollment). Already exposed: says so and exits 0. Use
    'remo connector enroll ... --expose' to set the whole list at once.
    """
    _change_exposure(name, pair, expose=True, as_json=as_json)


@connector.command("unexpose")
@click.argument("name")
@click.argument("pair", metavar="HOST/PROJECT")
@click.option("--json", "as_json", is_flag=True, default=False, help=_JSON_HELP)
@json_command
def unexpose_cmd(name: str, pair: str, as_json: bool) -> None:
    """Stop exposing one HOST/PROJECT on the enrolled connector NAME.

    Edits the connector's exposure file in place over SSH; new sessions to
    the pair are refused, sessions already attached keep running. Not
    exposed: says so and exits 0.
    """
    _change_exposure(name, pair, expose=False, as_json=as_json)


@connector.command("unenroll")
@click.argument("name")
@click.option(
    "--purge",
    is_flag=True,
    default=False,
    help="Also remove the state dir, install dir, and run-as user.",
)
@click.option(
    "--yes", "-y", "assume_yes", is_flag=True, default=False, help="Skip the confirmation prompt."
)
@provider_command
def unenroll_cmd(name: str, purge: bool, assume_yes: bool) -> int:
    """Stop the agent and remove NAME's local connector registration material."""
    from remo_cli.core.output import confirm  # noqa: PLC0415
    from remo_cli.providers.connector import unenroll as provider_unenroll  # noqa: PLC0415

    return provider_unenroll(
        name,
        purge=purge,
        assume_yes=assume_yes,
        confirm=lambda prompt: confirm(prompt, yes_flag="--yes"),
    )
