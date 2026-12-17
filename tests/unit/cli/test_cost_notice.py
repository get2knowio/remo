"""The generated `create` prints a provider's ``cost_notice`` (spec 039 FR-031).

On stderr, before the provider provisions anything, and never as a prompt —
an existing noninteractive `create` keeps working unchanged. Built-in
providers run on the user's own hardware and declare none.
"""

from __future__ import annotations

import dataclasses

import pytest
from click.testing import CliRunner

from remo_cli.cli.providers.factory import build_provider_group
from remo_cli.core.provider_registry import all_descriptors, get_descriptor

NOTICE = "This provider bills while the instance exists."


def _group(notice: str | None):
    return build_provider_group(dataclasses.replace(get_descriptor("incus"), cost_notice=notice))


@pytest.mark.parametrize(
    "descriptor", [d for d in all_descriptors() if d.type_name in ("incus", "proxmox")]
)
def test_built_in_providers_declare_no_notice(descriptor):
    assert descriptor.cost_notice is None


def test_notice_goes_to_stderr_before_provisioning(mocker):
    order: list[str] = []
    mocker.patch(
        "remo_cli.providers.incus.create",
        side_effect=lambda **_: order.append("create"),
    )
    warn = mocker.patch(
        "remo_cli.cli.providers.factory.print_warning",
        side_effect=lambda msg: order.append(f"warn:{msg}"),
    )
    result = CliRunner().invoke(_group(NOTICE), ["create", "--host", "nuc"], input="")
    assert result.exit_code == 0, result.output
    assert order == [f"warn:{NOTICE}", "create"]
    warn.assert_called_once_with(NOTICE)


def test_notice_is_on_stderr_and_not_stdout(mocker):
    mocker.patch("remo_cli.providers.incus.create")
    result = CliRunner().invoke(_group(NOTICE), ["create", "--host", "nuc"], input="")
    assert result.exit_code == 0, result.output
    assert NOTICE in result.stderr
    assert NOTICE not in result.stdout


def test_no_notice_when_none_is_declared(mocker):
    mocker.patch("remo_cli.providers.incus.create")
    result = CliRunner().invoke(_group(None), ["create", "--host", "nuc"], input="")
    assert result.exit_code == 0, result.output
    assert "bills" not in result.output
