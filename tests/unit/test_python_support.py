"""The supported Python versions are one decision, stated in one place (#271).

remo drives Ansible in its own environment, so the interpreters it can run on
are bounded by ansible-core's: 2.19 crashed on import under Python 3.15, and
2.22 (the first release that supports 3.15) needs Python >= 3.13 on the
control node. The floor, the classifiers, every CI test matrix and the
ansible-core pin therefore have to move together. Each test below pins one
place that drifted, or could drift, apart from the others.
"""

from __future__ import annotations

import importlib.metadata as md
import tomllib
from pathlib import Path

import pytest
import yaml
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[2]
CLASSIFIER = "Programming Language :: Python :: "
DISTRIBUTIONS = [ROOT, ROOT / "plugins" / "ec2", ROOT / "plugins" / "hetzner"]


def _project(path: Path) -> dict:
    with (path / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)["project"]


def _classifier_versions() -> list[str]:
    return [c[len(CLASSIFIER) :] for c in _project(ROOT)["classifiers"] if c.startswith(CLASSIFIER)]


def _floor() -> str:
    spec = _project(ROOT)["requires-python"]
    assert spec.startswith(">="), spec
    return spec[2:]


def test_classifiers_start_at_the_requires_python_floor() -> None:
    versions = _classifier_versions()
    assert versions, "no Python version classifiers"
    assert versions[0] == _floor(), (versions, _floor())
    assert versions == sorted(versions, key=Version)


@pytest.mark.parametrize("dist", DISTRIBUTIONS, ids=lambda p: p.name)
def test_every_distribution_shares_the_floor(dist: Path) -> None:
    """release_integrity.py check-metadata refuses a wheel whose Requires-Python
    differs from the project's; this catches it before a release does."""
    assert _project(dist)["requires-python"] == _project(ROOT)["requires-python"]


@pytest.mark.parametrize(
    ("workflow", "job"),
    [
        ("ci.yml", "test"),
        ("ci.yml", "plugin-hetzner"),
        ("ci.yml", "plugin-ec2"),
        ("release.yml", "test"),
    ],
)
def test_ci_matrices_test_exactly_the_declared_versions(workflow: str, job: str) -> None:
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8"))
    matrix = wf["jobs"][job]["strategy"]["matrix"]["python-version"]
    assert matrix == _classifier_versions(), f"{workflow}#{job}"


def _ansible_core_requirement() -> Requirement:
    for dep in _project(ROOT)["dependencies"]:
        req = Requirement(dep)
        if req.name == "ansible-core":
            return req
    raise AssertionError("remo-cli does not depend on ansible-core")


def test_ansible_core_pin_admits_only_releases_that_run_on_every_declared_python() -> None:
    """The pin's lowest admitted release must accept the floor and every
    declared version. 2.19 (the old pin) neither accepts nor lists 3.15."""
    req = _ansible_core_requirement()
    installed = Version(md.version("ansible-core"))
    assert installed in req.specifier, (str(installed), str(req.specifier))

    meta = md.metadata("ansible-core")
    requires_python = SpecifierSet(meta["Requires-Python"])
    listed = {
        c[len(CLASSIFIER) :] for c in meta.get_all("Classifier") or [] if c.startswith(CLASSIFIER)
    }
    for version in _classifier_versions():
        assert Version(version) in requires_python, (version, str(requires_python))
        assert version in listed, f"ansible-core {installed} does not list Python {version}"

    lowest = min((s for s in req.specifier if s.operator == ">="), key=lambda s: Version(s.version))
    assert Version(lowest.version) >= Version("2.22.0"), (
        "ansible-core before 2.22 does not support Python 3.15 (#271)"
    )


def test_lockfile_resolves_the_pinned_ansible_core() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    assert lock["requires-python"] == _project(ROOT)["requires-python"]
    (pkg,) = [p for p in lock["package"] if p["name"] == "ansible-core"]
    assert Version(pkg["version"]) in _ansible_core_requirement().specifier
