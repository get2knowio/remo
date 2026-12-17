"""First-party plugins are versioned in lockstep with remo-cli (#345).

Every release rebuilds every plugin wheel, and the release immutability gate
refuses a wheel file name that was already published with different bytes. A
plugin that kept its own unchanging version (it sat at 0.1.0 while its source
moved) would therefore block the next release. The decision: each plugin
carries remo-cli's version, requires at least that remo-cli, and release-please
bumps both with every release.

This is the backstop for the three places that must agree: the plugin
manifests, release-please's extra-files, and the lockfile.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_MANIFESTS = sorted((REPO_ROOT / "plugins").glob("*/pyproject.toml"))
MARKER = "x-release-please-version"


def _root_version() -> str:
    return str(tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["project"]["version"])


def test_there_are_plugins_to_check() -> None:
    assert PLUGIN_MANIFESTS, "no plugins/*/pyproject.toml found"


@pytest.mark.parametrize("manifest", PLUGIN_MANIFESTS, ids=lambda p: p.parent.name)
def test_plugin_version_matches_remo_cli(manifest: Path) -> None:
    project = tomllib.loads(manifest.read_text())["project"]
    assert project["version"] == _root_version(), (
        f"{manifest.relative_to(REPO_ROOT)} declares {project['version']} but remo-cli is "
        f"{_root_version()}; plugins move in lockstep with remo-cli."
    )


@pytest.mark.parametrize("manifest", PLUGIN_MANIFESTS, ids=lambda p: p.parent.name)
def test_plugin_floor_matches_remo_cli(manifest: Path) -> None:
    deps = tomllib.loads(manifest.read_text())["project"]["dependencies"]
    floors = [d for d in deps if re.match(r"remo-cli\s*>=", d)]
    assert floors == [f"remo-cli>={_root_version()}"], (
        f"{manifest.relative_to(REPO_ROOT)} must require remo-cli>={_root_version()}, "
        f"found {floors}"
    )


@pytest.mark.parametrize("manifest", PLUGIN_MANIFESTS, ids=lambda p: p.parent.name)
def test_release_please_markers_on_both_lines(manifest: Path) -> None:
    marked = [ln for ln in manifest.read_text().splitlines() if MARKER in ln]
    assert any(ln.startswith("version = ") for ln in marked), f"{manifest}: version unmarked"
    assert any(ln.strip().startswith('"remo-cli>=') for ln in marked), f"{manifest}: floor unmarked"
    assert len(marked) == 2, f"{manifest}: expected exactly two marked lines, found {marked}"


def test_release_please_bumps_every_plugin() -> None:
    cfg = json.loads((REPO_ROOT / "release-please-config.json").read_text())
    extra = {
        f["path"]: f.get("type") for f in cfg["packages"]["."]["extra-files"] if isinstance(f, dict)
    }
    for manifest in PLUGIN_MANIFESTS:
        rel = manifest.relative_to(REPO_ROOT).as_posix()
        assert extra.get(rel) == "generic", f"release-please-config.json does not bump {rel}"


def test_lockfile_records_plugins_at_remo_cli_version() -> None:
    lock = tomllib.loads((REPO_ROOT / "uv.lock").read_text())
    plugins = {
        p["name"]: p.get("version")
        for p in lock.get("package", [])
        if str(p.get("name", "")).startswith("remo-provider-")
        and str((p.get("source") or {}).get("editable", "")).startswith("plugins/")
    }
    assert plugins, "uv.lock has no first-party plugin entries"
    stale = {n: v for n, v in plugins.items() if v != _root_version()}
    assert not stale, f"uv.lock records {stale}; run `uv lock` and commit the result."
