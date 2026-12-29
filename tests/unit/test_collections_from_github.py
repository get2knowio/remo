"""CI, the provisioning workflows and the image install collections from GitHub.

Each ``requirements.yml`` (remo's own and every provider plugin's) has a
``requirements-github.yml`` beside it: the same collections at pinned release
tags on their GitHub source repositories. Nothing remo builds or tests reaches
Ansible Galaxy, so a Galaxy outage cannot block a merge or a release. Users'
own first-run install tries Galaxy first and falls back to the pinned list
when Galaxy fails (``REMO_ANSIBLE_COLLECTIONS_SOURCE``: auto, galaxy, github).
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
    with pytest.raises(AnsibleCollectionsError, match="must be one of auto, galaxy, github"):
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


# ------------------------------------------- Galaxy fails: fall back to GitHub


def _failing_then(mocker, *codes: int):
    results = []
    for code in codes:
        r = mocker.Mock()
        r.returncode = code
        r.stderr = "" if code == 0 else f"[ERROR]: HTTP Code: 503 (attempt {len(results) + 1})"
        results.append(r)
    return mocker.patch.object(ansible_runner.subprocess, "run", side_effect=results)


@pytest.fixture
def first_run(tmp_path: Path, mocker, monkeypatch):
    monkeypatch.delenv(ansible_runner.COLLECTIONS_SOURCE_ENV, raising=False)
    home = tmp_path / "home"
    home.mkdir()
    mocker.patch.object(ansible_runner, "get_remo_home", return_value=home)
    mocker.patch.object(ansible_runner.shutil, "which", return_value="/usr/bin/git")
    warn = mocker.patch.object(ansible_runner, "print_warning")
    return _requirements_pair(tmp_path), home, warn


def test_by_default_a_galaxy_failure_falls_back_to_github_and_says_so(first_run, mocker) -> None:
    req, home, warn = first_run
    run = _failing_then(mocker, 1, 0)
    ansible_runner._ensure_collections(req)
    galaxy, github = (c.args[0][4:] for c in run.call_args_list)
    assert galaxy == ["-r", str(req)]
    assert github == ["--no-deps", "-r", str(req.with_name("requirements-github.yml"))]
    assert "GitHub" in warn.call_args.args[0]
    assert (home / "collections.lock").is_file()


def test_galaxy_working_never_touches_github(first_run, mocker) -> None:
    req, _home, warn = first_run
    run = _failing_then(mocker, 0)
    ansible_runner._ensure_collections(req)
    assert run.call_count == 1 and not warn.called


def test_galaxy_only_does_not_fall_back(first_run, mocker, monkeypatch) -> None:
    req, home, _warn = first_run
    monkeypatch.setenv(ansible_runner.COLLECTIONS_SOURCE_ENV, "galaxy")
    run = _failing_then(mocker, 1)
    with pytest.raises(AnsibleCollectionsError, match="attempt 1"):
        ansible_runner._ensure_collections(req)
    assert run.call_count == 1 and not (home / "collections.lock").exists()


def test_without_git_the_fallback_is_named_but_not_tried(first_run, mocker) -> None:
    req, home, _warn = first_run
    mocker.patch.object(ansible_runner.shutil, "which", return_value=None)
    run = _failing_then(mocker, 1)
    with pytest.raises(AnsibleCollectionsError, match="needs git"):
        ansible_runner._ensure_collections(req)
    assert run.call_count == 1 and not (home / "collections.lock").exists()


def test_both_sources_failing_reports_both(first_run, mocker) -> None:
    req, home, _warn = first_run
    _failing_then(mocker, 1, 1)
    with pytest.raises(AnsibleCollectionsError) as err:
        ansible_runner._ensure_collections(req)
    assert "attempt 1" in str(err.value) and "attempt 2" in str(err.value)
    assert not (home / "collections.lock").exists()


def test_no_pinned_list_means_galaxy_s_own_error(first_run, mocker) -> None:
    req, _home, _warn = first_run
    req.with_name("requirements-github.yml").unlink()
    run = _failing_then(mocker, 1)
    with pytest.raises(AnsibleCollectionsError, match="attempt 1"):
        ansible_runner._ensure_collections(req)
    assert run.call_count == 1
