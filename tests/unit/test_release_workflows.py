"""Structure of the release workflows (specs/031-install-path FR-001/003/005,
specs/038-release-supply-chain FR-001..FR-008).

Parsed with PyYAML (present via ansible-core). These pin the properties that
make one build feed the GitHub release, and that keep every remo build off PyPI
(constitution principle IX, v3.0.0: GitHub Releases is the only package
channel); none of it can be exercised without a real tag push.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import yaml

WF = Path(__file__).resolve().parents[2] / ".github" / "workflows"
SHA = re.compile(r"^[0-9a-f]{40}$")


def _load(name: str) -> dict:
    return yaml.safe_load((WF / name).read_text(encoding="utf-8"))


def _runs(job: dict) -> str:
    return "\n".join(s.get("run", "") for s in job["steps"])


def _uses(job: dict) -> list[str]:
    return [s["uses"] for s in job["steps"] if "uses" in s]


def _step_with_uses(job: dict, prefix: str) -> dict:
    return next(s for s in job["steps"] if s.get("uses", "").startswith(prefix))


def _steps_with(path: Path, needle: str) -> list[dict]:
    wf = yaml.safe_load(path.read_text(encoding="utf-8"))
    steps = [s for job in wf["jobs"].values() for s in job.get("steps", [])]
    found = [s for s in steps if needle in s.get("run", "")]
    assert found, f"{path.name}: no step runs {needle}"
    return found


def _index(job: dict, pred) -> int:
    hits = [i for i, s in enumerate(job["steps"]) if pred(s)]
    assert len(hits) == 1, f"expected exactly one matching step, found {len(hits)}"
    return hits[0]


def _publication_order(job: dict) -> dict[str, int]:
    """Step indexes of the spec 038 publication pipeline (contracts/release-pipeline.md)."""
    steps = job["steps"]
    upload = _index(
        job, lambda s: "plan-uploads --dist dist --existing existing >" in s.get("run", "")
    )
    attest = _index(job, lambda s: s.get("uses", "").startswith("actions/attest-build-provenance"))
    verify = _index(job, lambda s: "release_integrity.py verify-release" in s.get("run", ""))
    manifest = _index(
        job, lambda s: "gh release upload" in s.get("run", "") and "dist/manifest.json" in s["run"]
    )
    subject = steps[attest]["with"]["subject-path"]
    assert "dist/*.whl" in subject and "dist/sbom.cdx.json" in subject
    assert "gh release download" in steps[verify]["run"]
    assert "--only manifest.json" in steps[manifest]["run"]
    return {"upload": upload, "attest": attest, "verify": verify, "manifest": manifest}


class TestReleaseYml:
    wf = _load("release.yml")
    jobs = wf["jobs"]

    def test_build_job_builds_everything_once(self) -> None:
        runs = _runs(self.jobs["build"])
        assert "uv build --all-packages" in runs
        assert "scripts/check_plugin_wheels.sh" in runs
        assert "release_manifest.py generate" in runs
        assert "release_manifest.py verify" in runs
        assert _step_with_uses(self.jobs["build"], "actions/upload-artifact")

    def test_build_job_checks_metadata_immutability_and_writes_the_sbom(self) -> None:
        runs = _runs(self.jobs["build"])
        assert "release_integrity.py check-metadata" in runs
        assert "release_integrity.py immutability" in runs and "--exclude-tag" in runs
        assert "release_integrity.py sbom" in runs and "dist/sbom.cdx.json" in runs

    def test_qualify_gates_everything_on_the_tagged_commit(self) -> None:
        job = self.jobs["qualify"]
        runs = _runs(job)
        assert "release_integrity.py required-checks" in runs
        assert "--list release" in runs and '--sha "$GITHUB_SHA"' in runs
        assert "--timeout 3600" in runs
        assert job["permissions"]["checks"] == "read"
        assert "qualify" in self.jobs["build"]["needs"]
        # release needs build; publish-image names it directly as well
        assert "build" in self.jobs["release"]["needs"]
        assert "qualify" in self.jobs["publish-image"]["needs"]

    def test_release_job_attaches_wheels_and_manifest_and_attests(self) -> None:
        job = self.jobs["release"]
        assert "build" in job["needs"]
        steps = job["steps"]
        # #346: the release is staged as a draft carrying notes only; every
        # asset goes up through the ordered, never-overwriting steps after it.
        stage = _index(job, lambda s: "gh release create" in s.get("run", ""))
        order = _publication_order(job)
        # #290 + FR-001: wheels/SBOM, then attestation, then verification of
        # the uploaded copy, and the manifest (the installability marker) last.
        assert stage < order["upload"] < order["attest"] < order["verify"] < order["manifest"]
        assert order["manifest"] == max(
            i for i, s in enumerate(steps) if "gh release upload" in s.get("run", "")
        )
        perms = job["permissions"]
        assert perms["id-token"] == "write"
        assert perms["attestations"] == "write"
        assert perms["contents"] == "write"

    def test_stable_release_stays_a_draft_until_its_last_step(self) -> None:
        """#346 / spec 038 amendment 2026-12-23: publish is the job's final step,
        after the manifest; nothing before it publishes or creates a public release."""
        job = self.jobs["release"]
        steps = job["steps"]
        order = _publication_order(job)
        publish = _index(job, lambda s: "--draft=false" in s.get("run", ""))
        assert publish == len(steps) - 1
        assert order["manifest"] < publish
        stage_run = steps[_index(job, lambda s: "gh release create" in s.get("run", ""))]["run"]
        create = stage_run.split("gh release create", 1)[1]
        assert "--draft" in create and "--verify-tag" in create
        assert "dist/" not in stage_run, "the staging step uploads nothing"
        # No release action that could publish (or attach files) on its own.
        assert not any(u.startswith("softprops/") for u in _uses(job))
        for i, s in enumerate(steps):
            if i != publish:
                assert "--draft=false" not in s.get("run", ""), s.get("name")

    def test_staging_never_reads_an_api_error_as_no_release(self) -> None:
        job = self.jobs["release"]
        run = job["steps"][_index(job, lambda s: "gh release create" in s.get("run", ""))]["run"]
        view = next(line for line in run.splitlines() if "gh release view" in line)
        assert "2>/dev/null" not in view
        assert 'grep -q "release not found"' in run
        assert "isDraft" in run

    _FAKE_GH = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$GH_LOG"
if [ "$1 $2" = "release view" ]; then
    case "$GH_MODE" in
        draft) echo true ;;
        published) echo false ;;
        absent) echo "release not found" >&2; exit 1 ;;
        *) echo "HTTP 502: Bad Gateway" >&2; exit 1 ;;
    esac
fi
exit 0
"""

    def _stage(self, tmp_path: Path, mode: str, is_pre: str = "false"):
        job = self.jobs["release"]
        run = job["steps"][_index(job, lambda s: "gh release create" in s.get("run", ""))]["run"]
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(self._FAKE_GH, encoding="utf-8")
        gh.chmod(0o755)
        log = tmp_path / "gh.log"
        env = {
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "GH_LOG": str(log),
            "GH_MODE": mode,
            "TAG": "v9.9.9",
            "IS_PRE": is_pre,
            "GITHUB_REPOSITORY": "o/r",
        }
        r = subprocess.run(
            ["bash", "-c", run], cwd=tmp_path, env=env, capture_output=True, text=True
        )
        calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        return r, [c for c in calls if not c.startswith("release view")]

    def test_staging_reuses_release_pleases_draft(self, tmp_path: Path) -> None:
        r, calls = self._stage(tmp_path, "draft")
        assert r.returncode == 0, r.stderr
        assert len(calls) == 1 and calls[0].startswith("release edit v9.9.9")
        assert "--notes-file release_notes.md" in calls[0] and "--prerelease=false" in calls[0]
        assert "--draft=false" not in calls[0]

    def test_staging_creates_a_draft_for_a_tag_without_a_release(self, tmp_path: Path) -> None:
        r, calls = self._stage(tmp_path, "absent", is_pre="true")
        assert r.returncode == 0, r.stderr
        assert len(calls) == 1 and calls[0].startswith("release create v9.9.9")
        assert "--draft" in calls[0] and "--verify-tag" in calls[0]
        assert "--prerelease=true" in calls[0]

    def test_staging_completes_an_already_published_release(self, tmp_path: Path) -> None:
        r, calls = self._stage(tmp_path, "published")
        assert r.returncode == 0, r.stderr
        assert "already published" in r.stdout
        assert len(calls) == 1 and calls[0].startswith("release edit v9.9.9")
        assert "--draft" not in calls[0]

    def test_staging_stops_on_an_unreadable_release(self, tmp_path: Path) -> None:
        r, calls = self._stage(tmp_path, "error")
        assert r.returncode == 1
        assert "refusing to create one" in r.stdout
        assert "HTTP 502" in r.stderr
        assert calls == []

    def test_has_no_pypi_publish_job(self) -> None:
        assert "publish" not in self.jobs
        assert set(self.jobs) == {"qualify", "test", "build", "release", "publish-image"}

    def test_image_waits_for_the_github_release(self) -> None:
        needs = self.jobs["publish-image"]["needs"]
        assert "release" in needs and "build" in needs

    def test_notes_never_point_at_a_pypi_install(self) -> None:
        runs = _runs(self.jobs["release"])
        assert "remo-cli==" not in runs
        assert "/releases/download/" in runs

    def test_third_party_actions_are_sha_pinned(self) -> None:
        for name, job in self.jobs.items():
            for uses in _uses(job):
                if uses.startswith("./"):
                    continue
                ref = uses.split("@", 1)[1]
                assert SHA.match(ref), f"{name}: {uses} is not SHA-pinned"

    def test_release_notes_lead_with_the_installer(self) -> None:
        runs = _runs(self.jobs["release"])
        assert "https://raw.githubusercontent.com/get2knowio/remo/main/install.sh" in runs

    def test_prerelease_detection_step_kept(self) -> None:
        names = [s.get("name") for s in self.jobs["build"]["steps"]]
        assert "Check if pre-release" in names


class TestDevBuildYml:
    wf = _load("dev-build.yml")
    job = wf["jobs"]["prerelease"]
    runs = _runs(job)

    def test_generates_and_verifies_manifest(self) -> None:
        assert "release_manifest.py generate" in self.runs
        assert "release_manifest.py verify" in self.runs
        assert "--channel prerelease" in self.runs

    def test_attaches_only_wheels_sbom_and_manifest_at_the_built_commit(self) -> None:
        create = self.runs.split("gh release create")[1].split("fi\n")[0]
        # The release object is created empty, as a draft, at the built commit.
        assert '--target "$GITHUB_SHA"' in create
        assert "--draft" in create and "--prerelease" in create
        assert "dist/" not in create
        assert "for f in dist/*.whl dist/sbom.cdx.json" in self.runs
        assert "rm -f dist/*.tar.gz" in self.runs

    def test_draft_is_complete_attested_and_verified_before_it_is_published(self) -> None:
        steps = self.job["steps"]
        order = _publication_order(self.job)
        publish = _index(self.job, lambda s: "--draft=false" in s.get("run", ""))
        assert order["upload"] < order["attest"] < order["verify"] < order["manifest"] < publish
        assert publish == len(steps) - 1
        assert "isDraft" in self.runs and "already published" in self.runs

    def test_an_unreadable_release_is_not_taken_for_an_absent_one(self) -> None:
        # Only gh's "release not found" may lead to `gh release create`; an API
        # error read as "absent" would stage a second draft under the same tag.
        view = next(line for line in self.runs.splitlines() if "gh release view" in line)
        assert "2>/dev/null" not in view
        assert 'grep -q "release not found"' in self.runs

    def test_checks_immutability_and_writes_the_sbom(self) -> None:
        assert "release_integrity.py immutability" in self.runs
        assert '--exclude-tag "$TAG"' in self.runs
        assert "release_integrity.py sbom" in self.runs

    def test_image_still_waits_for_the_published_prerelease(self) -> None:
        assert "prerelease" in self.wf["jobs"]["image"]["needs"]

    def test_attests_wheels(self) -> None:
        _step_with_uses(self.job, "actions/attest-build-provenance")
        perms = self.job["permissions"]
        assert perms["id-token"] == "write"
        assert perms["attestations"] == "write"
        assert perms["contents"] == "write"

    def test_still_refuses_v_tags(self) -> None:
        assert "v*)" in self.runs and "release.yml" in self.runs

    def test_notes_show_the_installer(self) -> None:
        assert "install.sh" in self.runs and "--with" in self.runs


class TestNoWorkflowPublishesToPyPI:
    """Principle IX (v3.0.0): no build of remo-cli or any plugin is ever
    uploaded to PyPI or TestPyPI, from any workflow."""

    workflows = sorted(WF.glob("*.y*ml"))

    def test_there_are_workflows_to_check(self) -> None:
        assert any(p.name == "release.yml" for p in self.workflows)

    def test_no_pypi_publish_action(self) -> None:
        for path in self.workflows:
            text = path.read_text(encoding="utf-8")
            assert "pypa/gh-action-pypi-publish" not in text, path.name
            assert "twine upload" not in text, path.name
            assert "uv publish" not in text, path.name

    def test_no_pypi_environment(self) -> None:
        for path in self.workflows:
            wf = yaml.safe_load(path.read_text(encoding="utf-8"))
            for name, job in (wf.get("jobs") or {}).items():
                env = job.get("environment")
                env_name = env.get("name") if isinstance(env, dict) else env
                assert str(env_name or "").lower() not in {"pypi", "testpypi"}, (
                    f"{path.name}:{name} uses environment {env_name!r}"
                )
            assert not re.search(
                r"^\s*environment:\s*(test)?pypi\b",
                path.read_text(encoding="utf-8"),
                re.IGNORECASE | re.MULTILINE,
            ), path.name


class TestNothingIsOverwritten:
    """FR-004: no workflow may replace a release asset's bytes."""

    def test_no_clobber_or_overwrite_anywhere(self) -> None:
        for path in sorted(WF.glob("*.y*ml")):
            text = path.read_text(encoding="utf-8")
            assert "--clobber" not in text, path.name
            assert not re.search(r"overwrite:\s*true", text), path.name

    def test_upload_plans_fail_closed(self) -> None:
        # A plan-uploads conflict exits 1 with empty stdout. Inside a test such as
        # `[ -n "$(...)" ]` that status is discarded and reads as "nothing to
        # upload", so every plan must be captured where `set -e` sees it fail.
        for path in (WF / "release.yml", WF / "dev-build.yml"):
            for step in _steps_with(path, "plan-uploads"):
                run = step["run"]
                assert "set -euo pipefail" in run, f"{path.name}: {step.get('name')}"
                assert not re.search(
                    r"\[\s*-[nz]\s+\"\$\(\s*python3[^)]*plan-uploads", run, re.S
                ), f"{path.name}: {step.get('name')}"

    def test_only_attesting_jobs_get_an_id_token(self) -> None:
        for path in sorted(WF.glob("*.y*ml")):
            wf = yaml.safe_load(path.read_text(encoding="utf-8"))
            for name, job in (wf.get("jobs") or {}).items():
                perms = job.get("permissions") or {}
                if isinstance(perms, dict) and perms.get("attestations") == "write":
                    assert perms.get("id-token") == "write", f"{path.name}:{name}"
                    assert any(
                        s.get("uses", "").startswith("actions/attest-build-provenance")
                        for s in job.get("steps", [])
                    ), f"{path.name}:{name}"


class TestReleasePleaseAndTagGuards:
    """FR-008: stable v-tags only from release-please (config amended by #346)."""

    def test_release_please_config(self) -> None:
        import json  # noqa: PLC0415

        cfg = json.loads((WF.parents[1] / "release-please-config.json").read_text(encoding="utf-8"))
        pkg = cfg["packages"]["."]
        # #346: drafts, with the tag created at once so release.yml still fires.
        assert pkg["draft"] is True
        assert pkg["force-tag-creation"] is True
        assert pkg["prerelease"] is False
        assert pkg["include-component-in-tag"] is False

    def test_dev_build_accepts_only_pre_release_versions(self) -> None:
        runs = _runs(_load("dev-build.yml")["jobs"]["build"])
        assert "((a|b|rc)[0-9]+|\\.dev[0-9]+)$" in runs

    def test_latest_image_tag_only_for_stable(self) -> None:
        job = _load("release.yml")["jobs"]["publish-image"]
        spec = job["steps"][-1]["with"]["tag-spec"]
        assert (
            "type=raw,value=latest,enable=${{ needs.build.outputs.is_prerelease == 'false' }}"
            in spec
        )


class TestCiYml:
    job = _load("ci.yml")["jobs"]["wheel-install"]

    def test_proves_both_release_shapes(self) -> None:
        runs = _runs(self.job)
        assert runs.count("release_manifest.py generate") >= 2
        assert runs.count("release_manifest.py verify") >= 2
        assert "--channel stable" in runs and "--channel prerelease" in runs
        assert re.search(r"--tag \"?v", runs) and re.search(r"--tag \"?rc-", runs)

    def test_lint_covers_the_manifest_script(self) -> None:
        lint = _runs(_load("ci.yml")["jobs"]["lint"])
        assert "ruff check src/remo_cli scripts/release_manifest.py" in lint
        assert "scripts/release_integrity.py" in lint

    def test_tier2_runs_on_linux_and_macos_and_requires_its_tools(self) -> None:
        job = _load("ci.yml")["jobs"]["tier2-install"]
        assert job["name"] == "Tier 2 install (${{ matrix.os }})"
        assert job["strategy"]["matrix"]["os"] == [
            "ubuntu-latest",
            "macos-latest",
            "ubuntu-24.04-arm",
        ]
        step = next(s for s in job["steps"] if "pytest tests/tier2" in s.get("run", ""))
        assert step["env"]["REMO_RUN_TIER2"] == "1"
        assert "REMO_TIER2_REQUIRE_PIPX" in step["env"]
