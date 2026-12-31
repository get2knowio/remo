"""`.github/required-checks.json` stays truthful (spec 038 FR-016/FR-017).

The contract is the one list of deterministic gates: the PR gate the `main`
ruleset should require (#93) and, minus PR-only checks, the release gate
`release.yml`'s `qualify` job evaluates on the tagged commit. A name that no
longer matches a job would make the ruleset wait forever and the release gate
fail forever, so every name must resolve to a real job of a workflow that runs
on every pull request to `main`, with no path filter that could skip it.
"""

from __future__ import annotations

import itertools
import json
import re
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"
CONTRACT = json.loads((ROOT / ".github" / "required-checks.json").read_text(encoding="utf-8"))

# Workflows that spend money or touch real infrastructure: advisory, never gates.
PAID_OR_LIVE = {"smoke-test.yml", "smoke-test-cleanup.yml", "provision.yml", "teardown.yml"}


def _triggers(wf: dict) -> dict:
    # YAML 1.1 reads a bare `on` key as the boolean True.
    on = wf.get("on", wf.get(True))
    if isinstance(on, str):
        return {on: {}}
    if isinstance(on, list):
        return {k: {} for k in on}
    return on or {}


def _unfiltered_for_main(trigger: object) -> bool:
    if trigger is None:
        return True
    if not isinstance(trigger, dict):
        return True
    if "paths" in trigger or "paths-ignore" in trigger:
        return False
    branches = trigger.get("branches")
    return branches is None or "main" in branches


def _rendered_names(job_id: str, job: dict) -> list[str]:
    name = job.get("name", job_id)
    matrix = (job.get("strategy") or {}).get("matrix") or {}
    if isinstance(matrix, str):
        # Built at run time (`${{ fromJSON(...) }}`): no name can be rendered
        # here, so such a job can never be named as a gate.
        return [str(name)]
    axes = {
        k: v for k, v in matrix.items() if k not in ("include", "exclude") and isinstance(v, list)
    }
    if "${{" not in str(name) or not matrix:
        return [str(name)]
    keys = sorted(axes)
    combos = [dict(zip(keys, c, strict=True)) for c in itertools.product(*(axes[k] for k in keys))]
    if not axes:
        # An include-only matrix (codeql.yml): each entry is one leg.
        combos = [dict(e) for e in matrix.get("include") or []]
    out = []
    for values in combos:
        out.append(
            re.sub(
                r"\$\{\{\s*matrix\.(\w[\w-]*)\s*\}\}", lambda m: str(values[m.group(1)]), str(name)
            )
        )
    return out


def _index() -> dict[str, list[tuple[str, dict]]]:
    """check name -> [(workflow file, triggers)]"""
    found: dict[str, list[tuple[str, dict]]] = {}
    for path in sorted(WF.glob("*.y*ml")):
        wf = yaml.safe_load(path.read_text(encoding="utf-8"))
        triggers = _triggers(wf)
        for job_id, job in (wf.get("jobs") or {}).items():
            for name in _rendered_names(job_id, job):
                found.setdefault(name, []).append((path.name, triggers))
    return found


INDEX = _index()


def test_contract_shape() -> None:
    assert CONTRACT["format"] == 1
    pr, rel = CONTRACT["pull_request"], CONTRACT["release"]
    assert len(pr) == len(set(pr)) and len(rel) == len(set(rel))
    assert set(rel) <= set(pr)


@pytest.mark.parametrize("name", CONTRACT["pull_request"])
def test_pr_gate_names_a_job_that_runs_on_every_pr_to_main(name: str) -> None:
    hits = INDEX.get(name)
    assert hits, f"{name!r} is not the rendered name of any job in .github/workflows"
    ok = [f for f, t in hits if "pull_request" in t and _unfiltered_for_main(t["pull_request"])]
    assert ok, f"{name!r} is not in a workflow that runs on every pull request to main: {hits}"


@pytest.mark.parametrize("name", CONTRACT["release"])
def test_release_gate_is_observable_on_a_push_to_main(name: str) -> None:
    hits = INDEX[name]
    ok = [f for f, t in hits if "push" in t and _unfiltered_for_main(t["push"])]
    assert ok, f"{name!r} does not run on a push to main, so the release gate could never see it"


@pytest.mark.parametrize("name", CONTRACT["pull_request"])
def test_no_paid_or_live_lane_is_a_gate(name: str) -> None:
    assert not {f for f, _ in INDEX[name]} & PAID_OR_LIVE, f"{name!r} is a paid/live lane"


def _supported_pythons() -> list[str]:
    """The Python versions remo-cli declares in its classifiers (#271)."""
    with (ROOT / "pyproject.toml").open("rb") as fh:
        classifiers = tomllib.load(fh)["project"]["classifiers"]
    prefix = "Programming Language :: Python :: "
    return [c[len(prefix) :] for c in classifiers if c.startswith(prefix)]


def test_every_required_area_is_covered() -> None:
    names = set(CONTRACT["pull_request"])
    versions = _supported_pythons()
    assert versions, "pyproject.toml declares no Python version classifiers"
    for version in versions:
        assert f"Tests (Python {version})" in names
        assert f"Hetzner plugin (Python {version})" in names
        assert f"EC2 plugin (Python {version})" in names
    for required in (
        "Lint & Types",
        "Frontend (typecheck + unit + build)",
        "Wheel install smoke test",
        "Tier 2 install (ubuntu-latest)",
        "Tier 2 install (macos-latest)",
        "Docker image (amd64 + arm64)",
        "Host scripts (macOS, local host)",
        "Analyze (python)",
        "Analyze (javascript-typescript)",
        "dependency-review",
    ):
        assert required in names, required


def test_paid_smoke_keeps_its_scheduled_cleanup() -> None:
    cleanup = yaml.safe_load((WF / "smoke-test-cleanup.yml").read_text(encoding="utf-8"))
    assert "schedule" in _triggers(cleanup)


def _jobs_named(name: str) -> list[tuple[str, str, dict]]:
    out = []
    for path in sorted(WF.glob("*.y*ml")):
        wf = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job_id, job in (wf.get("jobs") or {}).items():
            if name in _rendered_names(job_id, job):
                out.append((path.name, job_id, job))
    return out


@pytest.mark.parametrize("name", CONTRACT["pull_request"])
def test_each_gate_is_exactly_one_unconditional_job(name: str) -> None:
    # A second job of the same name would let whichever ran last decide the
    # gate; a job-level `if:` would report `skipped` (never `success`) on the
    # events it excludes, so the gate could never pass there.
    hits = _jobs_named(name)
    assert len(hits) == 1, f"{name!r} names {len(hits)} jobs: {[(f, j) for f, j, _ in hits]}"
    path, job_id, job = hits[0]
    assert "if" not in job, f"{path}:{job_id} has a job-level `if:`; {name!r} could be skipped"


@pytest.mark.parametrize("workflow", sorted({f for n in CONTRACT["release"] for f, _ in INDEX[n]}))
def test_release_gate_runs_on_main_are_never_cancelled(workflow: str) -> None:
    # release.yml's qualify job needs these checks to COMPLETE on the exact
    # tagged commit. A concurrency group keyed by the ref alone lets the next
    # merge to main cancel the tagged commit's run, which fails the release.
    wf = yaml.safe_load((WF / workflow).read_text(encoding="utf-8"))
    conc = wf.get("concurrency")
    if not conc or not isinstance(conc, dict) or not conc.get("cancel-in-progress"):
        return
    group = str(conc.get("group", ""))
    assert "github.sha" in group, (
        f"{workflow}: concurrency group {group!r} cancels in-progress push runs on main"
    )
