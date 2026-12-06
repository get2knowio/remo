"""remo's tmux build pipeline (spec 033, slice 0; contracts/tmux-release.md).

The workflow builds a third-party binary that remo later downloads onto every
host and into every dev container. These tests pin the properties that keep
that safe: a pull request builds but never publishes, the published release
can never become GitHub's "latest" (which `install.sh` reads) and is never a
pre-release, both tarballs are attested, and the source tarballs are
digest-pinned. Action pinning and the PyPI ban are covered, for every
workflow, by test_workflow_action_pins.py and test_release_workflows.py.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "tmux-build.yml"
BUILD_SH = REPO_ROOT / "scripts" / "tmux" / "build.sh"
SOURCES = REPO_ROOT / "scripts" / "tmux" / "sources.sha256"

RELEASE_REGEX = r"^[0-9]+\.[0-9]+[a-z]?-r[0-9]+$"


def _workflow() -> dict[str, Any]:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _triggers() -> dict[str, Any]:
    wf = _workflow()
    # YAML 1.1 reads the bare key `on` as the boolean True.
    return wf["on"] if "on" in wf else wf[True]


def _steps(job: str) -> list[dict[str, Any]]:
    return _workflow()["jobs"][job]["steps"]


def _run_text(job: str) -> str:
    return "\n".join(str(s.get("run", "")) for s in _steps(job))


def _code_only(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def _if_terms(job: str) -> set[str]:
    """The job's `if:` as a set of `&&`-joined terms, whitespace-normalised.

    Refuses `||` and `!`, so a term can only narrow the condition."""
    condition = " ".join(str(_workflow()["jobs"][job]["if"]).split())
    condition = condition.removeprefix("${{").removesuffix("}}").strip()
    assert "||" not in condition and "!" not in condition, condition
    return {term.strip() for term in condition.split("&&")}


class TestTriggers:
    def test_only_pull_request_and_dispatch(self) -> None:
        """No push, no pull_request_target (which runs with a write token)."""
        assert set(_triggers()) == {"pull_request", "workflow_dispatch"}

    def test_pull_request_is_filtered_to_the_build_inputs(self) -> None:
        paths = _triggers()["pull_request"]["paths"]
        assert "scripts/tmux/**" in paths
        assert ".github/workflows/tmux-build.yml" in paths

    def test_pull_request_never_reaches_the_publish_job(self) -> None:
        assert "github.event_name == 'workflow_dispatch'" in _if_terms("publish"), (
            "the publish job must require its event, or a pull_request run could reach it"
        )

    def test_only_the_build_and_publish_jobs(self) -> None:
        jobs = _workflow()["jobs"]
        assert set(jobs) == {"build", "publish"}
        assert jobs["publish"]["needs"] == "build"

    def test_no_expression_is_interpolated_into_shell(self) -> None:
        """Inputs and other values reach `run:` through `env:` only."""
        for job in ("build", "publish"):
            for step in _steps(job):
                assert "${{" not in str(step.get("run", "")), f"{job}: {step.get('name')}"

    def test_nothing_publishes_outside_the_publish_job(self) -> None:
        text = _run_text("build") + "".join(str(s.get("uses", "")) for s in _steps("build"))
        for word in ("gh release", "action-gh-release", "attest-build-provenance"):
            assert word not in text, f"the build job (which pull requests run) must not use {word}"
        assert "permissions" not in _workflow()["jobs"]["build"], "the build job inherits read-only"
        assert _workflow()["permissions"] == {"contents": "read"}

    def test_dispatch_inputs(self) -> None:
        inputs = _triggers()["workflow_dispatch"]["inputs"]
        assert set(inputs) == {"release", "publish"}
        assert inputs["publish"]["type"] == "boolean"
        assert inputs["publish"]["default"] is False

    def test_release_name_is_validated_in_a_step(self) -> None:
        for job in ("build", "publish"):
            assert RELEASE_REGEX in _run_text(job), f"{job} job must validate the release name"


class TestBuildMatrix:
    def test_exactly_two_native_runners(self) -> None:
        include = _workflow()["jobs"]["build"]["strategy"]["matrix"]["include"]
        assert {(m["arch"], m["runner"]) for m in include} == {
            ("x86_64", "ubuntu-24.04"),
            ("aarch64", "ubuntu-24.04-arm"),
        }
        assert len(include) == 2

    def test_build_calls_the_script_and_keeps_the_tarball(self) -> None:
        assert "scripts/tmux/build.sh" in _run_text("build")
        uploads = [s for s in _steps("build") if "upload-artifact" in str(s.get("uses", ""))]
        assert len(uploads) == 1
        assert uploads[0]["with"]["if-no-files-found"] == "error"


class TestPublishJob:
    def test_conditioned_on_the_publish_input_and_the_default_branch(self) -> None:
        # Digests committed in slice 1 come from the default branch; a feature
        # branch must not publish.
        assert _if_terms("publish") == {
            "github.event_name == 'workflow_dispatch'",
            "inputs.publish",
            "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)",
        }

    def test_no_checkout_beside_the_write_token(self) -> None:
        uses = [str(s.get("uses", "")) for s in _steps("publish")]
        assert not any("actions/checkout" in u for u in uses)

    def test_build_checkout_keeps_no_token(self) -> None:
        checkout = [s for s in _steps("build") if "actions/checkout" in str(s.get("uses", ""))]
        assert len(checkout) == 1
        assert checkout[0]["with"]["persist-credentials"] is False

    def test_permissions_are_scoped_to_this_job(self) -> None:
        assert _workflow()["jobs"]["publish"]["permissions"] == {
            "contents": "write",
            "id-token": "write",
            "attestations": "write",
        }

    def test_release_is_never_latest_and_never_a_prerelease(self) -> None:
        code = _code_only(_run_text("publish"))
        assert "gh release create" in code
        assert "--latest=false" in code
        assert "--prerelease" not in code
        assert "make_latest: true" not in code

    def test_tag_is_tmux_dash_release(self) -> None:
        code = _run_text("publish")
        assert 'TAG="tmux-${RELEASE}"' in code
        assert 'gh release create "$TAG"' in code

    def test_uploads_both_tarballs_and_sha256sums(self) -> None:
        code = _run_text("publish")
        assert "tmux-${RELEASE}-linux-x86_64.tar.gz" in code
        assert "tmux-${RELEASE}-linux-aarch64.tar.gz" in code
        assert "dist/SHA256SUMS" in code
        assert "sha256sum" in code

    def test_attests_both_tarballs(self) -> None:
        attest = [
            s for s in _steps("publish") if "attest-build-provenance" in str(s.get("uses", ""))
        ]
        assert len(attest) == 1
        subjects = attest[0]["with"]["subject-path"]
        assert "linux-x86_64.tar.gz" in subjects
        assert "linux-aarch64.tar.gz" in subjects

    def test_attestation_comes_before_the_release_exists(self) -> None:
        """A failed attestation must not leave a published release without one."""
        order = [str(s.get("uses", "")) + str(s.get("run", "")) for s in _steps("publish")]
        attest = next(i for i, s in enumerate(order) if "attest-build-provenance" in s)
        create = next(i for i, s in enumerate(order) if "gh release create" in s)
        assert attest < create

    def test_an_existing_release_or_tag_is_refused(self) -> None:
        code = _code_only(_run_text("publish"))
        assert "gh release view" in code
        # An existing tag would be reused silently, ignoring --target.
        assert "git/ref/tags/" in code


class TestBuildScript:
    def test_is_executable_and_strict(self) -> None:
        assert BUILD_SH.stat().st_mode & 0o111, "scripts/tmux/build.sh must be executable"
        assert re.search(r"^set -eu\b", BUILD_SH.read_text(encoding="utf-8"), re.MULTILINE)

    def test_sources_are_verified_before_anything_is_unpacked(self) -> None:
        text = _code_only(BUILD_SH.read_text(encoding="utf-8"))
        verify = text.index("sha256sum -c")
        assert verify < text.index("tar -xzf")

    def test_refuses_a_replace_marker(self) -> None:
        text = BUILD_SH.read_text(encoding="utf-8")
        assert "REPLACE" in text
        assert "sources.sha256" in text

    def test_build_image_is_pinned_by_digest(self) -> None:
        text = BUILD_SH.read_text(encoding="utf-8")
        assert re.search(r'^ALPINE_IMAGE="alpine:[\w.]+@sha256:[0-9a-f]{64}"$', text, re.MULTILINE)

    def test_terminfo_and_licences_are_packaged(self) -> None:
        text = BUILD_SH.read_text(encoding="utf-8")
        for name in ("tmux-256color", "xterm-256color", "screen-256color"):
            assert name in text
        assert "tic -x" in text or '/bin/tic" -x' in text
        for licence in ("tmux-COPYING", "libevent-LICENSE", "ncurses-COPYING", "musl-COPYRIGHT"):
            assert f'"$STAGE/licenses/{licence}"' in text, licence

    def test_musl_licence_is_committed(self) -> None:
        """musl is linked statically (FR-064: whichever libraries are linked)."""
        text = (BUILD_SH.parent / "licenses" / "musl-COPYRIGHT").read_text(encoding="utf-8")
        assert "Rich Felker" in text and "Permission is hereby granted" in text

    def test_terminfo_search_path_is_the_system_one(self) -> None:
        """The compiled-in default must not be the build prefix under /tmp,
        which any local user on a host could create."""
        code = _code_only(BUILD_SH.read_text(encoding="utf-8"))
        assert "--with-default-terminfo-dir=/usr/share/terminfo" in code
        dirs = re.search(r"--with-terminfo-dirs=(\S+)", code)
        assert dirs is not None
        assert all(d.startswith(("/etc/", "/lib/", "/usr/")) for d in dirs.group(1).split(":"))


class TestSourcePins:
    EXPECTED = ("tmux-3.8.tar.gz", "libevent-2.1.", "ncurses-6.")

    def _entries(self) -> list[tuple[str, str]]:
        entries = []
        for line in SOURCES.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            digest, _, name = line.partition("  ")
            entries.append((digest, name))
        return entries

    def test_pins_the_three_sources(self) -> None:
        names = [name for _, name in self._entries()]
        assert len(names) == 3
        for prefix in self.EXPECTED:
            assert any(n.startswith(prefix) for n in names), prefix

    def test_every_entry_is_a_real_digest(self) -> None:
        for digest, name in self._entries():
            assert re.fullmatch(r"[0-9a-f]{64}", digest), f"{name}: not a SHA-256"

    def test_names_match_the_build_script(self) -> None:
        script = BUILD_SH.read_text(encoding="utf-8")
        version = {
            "tmux": re.search(r"^TMUX_VERSION=(\S+)", script, re.MULTILINE),
            "libevent": re.search(r"^LIBEVENT_VERSION=(\S+)", script, re.MULTILINE),
            "ncurses": re.search(r"^NCURSES_VERSION=(\S+)", script, re.MULTILINE),
        }
        assert all(version.values())
        names = {name for _, name in self._entries()}
        for project, match in version.items():
            assert match is not None
            assert f"{project}-{match.group(1)}.tar.gz" in names


@pytest.mark.parametrize("job", ["build", "publish"])
def test_every_job_pins_its_actions_by_full_sha(job: str) -> None:
    for step in _steps(job):
        uses = step.get("uses")
        if uses:
            assert re.search(r"@[0-9a-f]{40}$", str(uses)), f"{uses} is not pinned by commit SHA"
