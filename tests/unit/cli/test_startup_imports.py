"""SC-008/FR-024: building the full CLI never imports optional provider SDKs."""

from __future__ import annotations

import sys

import click


def test_full_cli_help_does_not_import_optional_sdks() -> None:
    from remo_cli.cli.main import cli

    click.Context(cli).get_help()

    assert "boto3" not in sys.modules
    assert "hcloud" not in sys.modules


def test_all_descriptors_mount_without_importing_optional_sdks() -> None:
    from remo_cli.cli.providers.factory import build_provider_group
    from remo_cli.core.provider_registry import all_descriptors

    for descriptor in all_descriptors():
        build_provider_group(descriptor)

    assert "boto3" not in sys.modules
    assert "hcloud" not in sys.modules


def test_full_cli_help_does_not_import_the_home_server() -> None:
    import subprocess

    code = (
        "import sys, click\n"
        "from remo_cli.cli.main import cli\n"
        "click.Context(cli).get_help()\n"
        "bad = [m for m in ('remo_cli.core.home_server','remo_cli.providers.home',"
        "'remo_cli.core.home_forwards') if m in sys.modules]\n"
        "assert not bad, bad\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
