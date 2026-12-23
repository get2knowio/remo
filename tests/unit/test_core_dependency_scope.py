"""Core stays provider-free in what it installs (spec 038 FR-012, the rest of #94).

Provider SDKs belong to the provider plugin distributions (#258), and provider
Ansible collections to each plugin's own requirements.yml, installed under a
per-plugin marker. Read from the plugins' own manifests rather than a list of
names here, so a new plugin is covered without editing this test.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _name(req: str) -> str:
    return re.split(r"[\s<>=!~;\[(]", req.strip(), maxsplit=1)[0].lower().replace("_", "-")


def _plugin_projects() -> list[dict]:
    return [
        tomllib.loads(p.read_text(encoding="utf-8"))
        for p in sorted(ROOT.glob("plugins/*/pyproject.toml"))
    ]


def _plugin_collections() -> set[str]:
    names: set[str] = set()
    for req in ROOT.glob("plugins/*/src/*/ansible/requirements.yml"):
        data = yaml.safe_load(req.read_text(encoding="utf-8")) or {}
        names |= {c["name"] for c in data.get("collections", [])}
    return names


def test_there_are_plugins_to_compare_against() -> None:
    assert len(_plugin_projects()) >= 2
    assert _plugin_collections()


def test_core_runtime_dependencies_carry_no_plugin_sdk() -> None:
    core = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    core_deps = {_name(d) for d in core["project"]["dependencies"]}
    for plugin in _plugin_projects():
        own = {_name(d) for d in plugin["project"]["dependencies"]} - {"remo-cli"}
        assert not core_deps & own, (
            f"core depends on {plugin['project']['name']}'s SDK: {core_deps & own}"
        )


def test_core_collections_carry_no_plugin_only_collection() -> None:
    core = yaml.safe_load((ROOT / "ansible" / "requirements.yml").read_text(encoding="utf-8"))
    core_names = {c["name"] for c in core.get("collections", [])}
    # Shared generic collections (e.g. community.general) may appear in both;
    # what must not appear in core is a collection only a plugin needs.
    plugin_only = {
        n for n in _plugin_collections() if not n.startswith(("community.general", "ansible."))
    }
    assert not core_names & plugin_only, core_names & plugin_only


def test_each_plugin_is_one_extra_named_like_its_command_and_installer_name() -> None:
    """#94: a default install has no plugin, and `remo <type>` for a missing one
    answers `install.sh --with <extra>` (core/install_hint.py). That line is only
    right if the extra, the installer's manifest name (the distribution minus
    `remo-provider-`, scripts/release_manifest.py) and the command (the
    `remo.providers` entry-point key) are one and the same name."""
    core = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extras = core["project"]["optional-dependencies"]
    for plugin in _plugin_projects():
        dist = plugin["project"]["name"]
        assert dist.startswith("remo-provider-"), dist
        manifest_name = dist[len("remo-provider-") :]
        commands = set(plugin["project"]["entry-points"]["remo.providers"])
        carrying = {name for name, reqs in extras.items() if dist in {_name(r) for r in reqs}}
        assert carrying == {manifest_name}, (dist, carrying)
        assert commands == {manifest_name}, (dist, commands)
