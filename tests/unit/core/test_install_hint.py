"""#94: a default install has no provider plugin, so its command does not
exist; the root group names the install line instead of a bare "No such
command". The plugin names come from remo-cli's own metadata, never a list."""

from __future__ import annotations

from importlib import metadata

import pytest
from click.testing import CliRunner

from remo_cli.core import install_hint

_REQUIRES = [
    "click>=8.1",
    "pytest; extra == 'dev'",
    "fastapi; extra == 'web'",
    "remo-provider-alpha; extra == 'alpha'",
    'remo_provider.beta>=1; python_version >= "3.11" and extra == "beta"',
]


class _Dist:
    def __init__(self, requires: list[str] | None) -> None:
        self.requires = requires


@pytest.fixture
def fake_metadata(monkeypatch: pytest.MonkeyPatch):
    """remo-cli declares the extras above; `installed` names what is present."""
    installed: set[str] = {"remo-cli"}

    def distribution(name: str) -> _Dist:
        if name == "remo-cli":
            return _Dist(_REQUIRES)
        if name in installed:
            return _Dist([])
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(install_hint.metadata, "distribution", distribution)
    return installed


def test_an_uninstalled_first_party_plugin_extra_is_missing(fake_metadata) -> None:
    assert install_hint.missing_first_party_component("alpha")
    # Markers and separator spellings in the requirement still match.
    assert install_hint.missing_first_party_component("beta")


def test_an_installed_plugin_is_not_missing(fake_metadata) -> None:
    fake_metadata.add("remo-provider-alpha")
    assert not install_hint.missing_first_party_component("alpha")


@pytest.mark.parametrize("name", ["dev", "web", "click", "gamma", ""])
def test_third_party_only_extras_and_unknown_names_are_not_components(
    fake_metadata, name: str
) -> None:
    assert not install_hint.missing_first_party_component(name)


def test_unreadable_metadata_answers_no(monkeypatch: pytest.MonkeyPatch) -> None:
    def distribution(name: str) -> _Dist:
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(install_hint.metadata, "distribution", distribution)
    assert not install_hint.missing_first_party_component("alpha")


def test_install_command_names_installer_and_checkout_forms() -> None:
    line = install_hint.install_command("alpha")
    assert f"curl -fsSL {install_hint.INSTALL_SCRIPT_URL} | bash -s -- --with alpha" in line
    assert "uv sync --extra alpha" in line


def test_remo_names_the_install_line_for_a_missing_plugin(fake_metadata) -> None:
    from remo_cli.cli.main import cli

    result = CliRunner().invoke(cli, ["alpha", "create"])
    assert result.exit_code == 2  # still Click's unknown-command usage error
    assert "No such command 'alpha'" in result.output
    assert "provider plugin is not installed" in result.output
    assert "bash -s -- --with alpha" in result.output
    assert "uv sync --extra alpha" in result.output
    assert "Traceback" not in result.output


@pytest.mark.parametrize("argv", [["dev"], ["gamma"], ["lst"]])
def test_other_unknown_commands_keep_clicks_message(fake_metadata, argv: list[str]) -> None:
    from remo_cli.cli.main import cli

    result = CliRunner().invoke(cli, argv)
    assert result.exit_code == 2
    assert f"No such command '{argv[0]}'" in result.output
    assert "--with" not in result.output
