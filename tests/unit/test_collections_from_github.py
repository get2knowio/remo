"""CI, the provisioning workflows and the image install collections from GitHub.

Each ``requirements.yml`` (remo's own and every provider plugin's) has a
``requirements-github.yml`` beside it: the same collections at pinned release
tags on their GitHub source repositories. Nothing remo builds or tests reaches
Ansible Galaxy, so a Galaxy outage cannot block a merge or a release. Users'
own first-run install still reads ``requirements.yml`` from Galaxy unless
``REMO_ANSIBLE_COLLECTIONS_SOURCE=github`` says otherwise.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from remo_cli.core import ansible_runner
from remo_cli.core.errors import AnsibleCollectionsError

ROOT = Path(__file__).resolve().parents[2]
REQUIREMENTS = sorted(
    [ROOT / "ansible" / "requirements.yml", *ROOT.glob("plugins/*/src/*/ansible/requirements.yml")]
)
GITHUB_URL = re.compile(r"^https://github\.com/ansible-collections/([a-z0-9_]+\.[a-z0-9_]+)\.git$")


def _version(text: str) -> tuple[int, ...]:
    assert re.fullmatch(r"\d+(\.\d+)*", text), f"not a plain release version: {text!r}"
    return tuple(int(part) for part in text.split("."))


def _floors(requirements: Path) -> dict[str, str]:
    data = yaml.safe_load(requirements.read_text(encoding="utf-8")) or {}
    floors = {}
    for entry in data["collections"]:
        match = re.fullmatch(r">=\s*(\S+)", entry["version"])
        assert match, f"{requirements}: {entry['name']} has no '>=' floor"
        floors[entry["name"]] = match.group(1)
    return floors


def _pinned(requirements: Path) -> dict[str, str]:
    data = yaml.safe_load(requirements.with_name("requirements-github.yml").read_text(encoding="utf-8"))
    pinned = {}
    for entry in data["collections"]:
        assert entry.get("type") == "git", entry
        match = GITHUB_URL.fullmatch(entry["name"])
        assert match, f"not an ansible-collections repository on GitHub: {entry['name']}"
        assert isinstance(entry["version"], str), f"quote the tag: {entry}"
        pinned[match.group(1)] = entry["version"]
    return pinned


def test_there_is_a_core_list_and_one_per_plugin() -> None:
    assert len(REQUIREMENTS) >= 3


@pytest.mark.parametrize("requirements", REQUIREMENTS, ids=lambda p: str(p.relative_to(ROOT)))
def test_every_collection_is_pinned_on_github_at_or_above_its_floor(requirements: Path) -> None:
    assert requirements.with_name("requirements-github.yml").is_file()
    pinned = _pinned(requirements)
    for name, floor in _floors(requirements).items():
        assert name in pinned, f"{name} is in {requirements.name} but not in requirements-github.yml"
        assert _version(pinned[name]) >= _version(floor), (
            f"{name} {pinned[name]} is below the floor {floor} in {requirements.name}"
        )


def _install_lines() -> list[tuple[Path, str]]:
    files = [
        *ROOT.glob(".github/workflows/*.yml"),
        *ROOT.glob(".github/actions/*/action.yml"),
        ROOT / "Dockerfile",
        ROOT / "docker" / "Dockerfile",
        ROOT / "docker" / "bake_collections.py",
    ]
    return [
        (path, line)
        for path in files
        for line in path.read_text(encoding="utf-8").splitlines()
        if "collection" in line and "install" in line and "requirements" in line
    ]


def test_nothing_remo_builds_or_tests_installs_from_galaxy() -> None:
    lines = _install_lines()
    assert lines, "found no collection install at all: the search is wrong"
    for path, line in lines:
        if "requirements-github.yml" in line:
            assert "--no-deps" in line, f"{path}: a GitHub install must not resolve dependencies on Galaxy: {line}"
        else:
            assert not re.search(r"requirements\.yml", line), f"{path} installs from Galaxy: {line.strip()}"


def test_the_image_bakes_from_the_pinned_list_without_dependencies() -> None:
    bake = (ROOT / "docker" / "bake_collections.py").read_text(encoding="utf-8")
    assert "GITHUB_REQUIREMENTS_NAME" in bake and '"--no-deps"' in bake
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
    bake_step = dockerfile[dockerfile.index("COPY docker/bake_collections.py") :]
    bake_step = bake_step[: bake_step.index("\n\n")]
    assert "install -y --no-install-recommends git" in bake_step, "ansible-galaxy needs git for a git source"


def test_smoke_runs_use_the_github_source_even_under_sudo() -> None:
    smoke = yaml.safe_load((ROOT / ".github" / "workflows" / "smoke-test.yml").read_text(encoding="utf-8"))
    assert smoke["env"]["REMO_ANSIBLE_COLLECTIONS_SOURCE"] == "github"
    text = (ROOT / ".github" / "workflows" / "smoke-test.yml").read_text(encoding="utf-8")
    for line in text.splitlines():
        if re.search(r"\bsudo\b.*\bremo\b", line) and "uv run remo" in line:
            assert "REMO_ANSIBLE_COLLECTIONS_SOURCE=" in line, f"sudo drops the setting: {line.strip()}"


# ------------------------------------------------ the runtime setting


def _requirements_pair(tmp_path: Path) -> Path:
    req = tmp_path / "requirements.yml"
    req.write_text("collections:\n  - name: a.b\n    version: '>=1.0.0'\n")
    (tmp_path / "requirements-github.yml").write_text("collections: []\n")
    return req


def test_galaxy_is_the_default_source(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv(ansible_runner.COLLECTIONS_SOURCE_ENV, raising=False)
    req = _requirements_pair(tmp_path)
    assert ansible_runner.collections_install_args(req) == ["-r", str(req)]
    monkeypatch.setenv(ansible_runner.COLLECTIONS_SOURCE_ENV, "Galaxy")
    assert ansible_runner.collections_install_args(req) == ["-r", str(req)]


def test_github_source_installs_the_pinned_list_without_dependencies(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv(ansible_runner.COLLECTIONS_SOURCE_ENV, "github")
    req = _requirements_pair(tmp_path)
    assert ansible_runner.collections_install_args(req) == [
        "--no-deps",
        "-r",
        str(tmp_path / "requirements-github.yml"),
    ]


def test_github_source_without_a_pinned_list_is_an_error_not_a_galaxy_fallback(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv(ansible_runner.COLLECTIONS_SOURCE_ENV, "github")
    req = _requirements_pair(tmp_path)
    (tmp_path / "requirements-github.yml").unlink()
    with pytest.raises(AnsibleCollectionsError, match="no requirements-github.yml"):
        ansible_runner.collections_install_args(req)


def test_an_unknown_source_is_an_error(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv(ansible_runner.COLLECTIONS_SOURCE_ENV, "pypi")
    with pytest.raises(AnsibleCollectionsError, match="galaxy or github"):
        ansible_runner.collections_install_args(_requirements_pair(tmp_path))


def test_first_run_install_follows_the_source_and_keeps_the_requirements_marker(
    tmp_path: Path, monkeypatch, mocker
) -> None:
    import hashlib

    monkeypatch.setenv(ansible_runner.COLLECTIONS_SOURCE_ENV, "github")
    req = _requirements_pair(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    mocker.patch.object(ansible_runner, "get_remo_home", return_value=home)
    run = mocker.patch.object(ansible_runner.subprocess, "run")
    run.return_value.returncode = 0
    ansible_runner._ensure_collections(req)
    argv = run.call_args.args[0]
    assert argv[1:] == ["collection", "install", "--upgrade", "--no-deps", "-r", str(tmp_path / "requirements-github.yml")]
    assert (home / "collections.lock").read_text() == hashlib.sha256(req.read_bytes()).hexdigest()
