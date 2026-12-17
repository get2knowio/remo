"""Tests for scripts/release_integrity.py (spec 038).

Every gate is exercised on both sides: the pass, and each refusal it exists
for. `gh` is a fake on disk (selected through the GH environment variable)
that answers from a JSON table and logs its argv, so nothing reaches GitHub.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "release_integrity.py"
REPO = "get2knowio/remo"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ri = _load("release_integrity_under_test", SCRIPT)
rm = _load("release_manifest_for_tests", ROOT / "scripts" / "release_manifest.py")


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []
    monkeypatch.setattr(ri, "sleep", slept.append)
    return slept


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------

FAKE_GH = r"""#!{py}
import json, os, sys
table = json.load(open({table!r}))
args = sys.argv[1:]
with open({log!r}, "a") as fh:
    fh.write(json.dumps(args) + "\n")
key = " ".join(args)
for prefix, answer in table:
    if key.startswith(prefix):
        if answer.get("copy"):
            src, dest_dir = answer["copy"], args[args.index("-D") + 1]
            os.makedirs(dest_dir, exist_ok=True)
            data = open(src, "rb").read()
            open(os.path.join(dest_dir, os.path.basename(src)), "wb").write(data)
        sys.stdout.write(answer.get("stdout", ""))
        sys.stderr.write(answer.get("stderr", ""))
        sys.exit(answer.get("rc", 0))
sys.stderr.write("fake gh: no answer for " + key + "\n")
sys.exit(1)
"""


class FakeGh:
    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.table: list[list] = []
        self.table_path = tmp / "gh-table.json"
        self.log = tmp / "gh-log.jsonl"
        exe = tmp / "gh"
        exe.write_text(
            FAKE_GH.format(py=sys.executable, table=str(self.table_path), log=str(self.log)),
            encoding="utf-8",
        )
        exe.chmod(0o755)
        monkeypatch.setenv("GH", str(exe))
        self._flush()

    def _flush(self) -> None:
        self.table_path.write_text(json.dumps(self.table), encoding="utf-8")

    def answer(self, prefix: str, **answer: object) -> None:
        self.table.append([prefix, answer])
        self._flush()

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]


@pytest.fixture
def fake_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeGh:
    return FakeGh(tmp_path, monkeypatch)


def make_wheel(
    directory: Path,
    dist: str,
    version: str,
    *,
    requires_python: str = ">=3.11",
    entry_points: str | None = None,
    payload: bytes = b"",
) -> Path:
    stem = f"{dist.replace('-', '_')}-{version}"
    path = directory / f"{stem}-py3-none-any.whl"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        meta = f"Metadata-Version: 2.4\nName: {dist}\nVersion: {version}\n"
        if requires_python:
            meta += f"Requires-Python: {requires_python}\n"
        zf.writestr(f"{stem}.dist-info/METADATA", meta + "\n")
        if entry_points is not None:
            zf.writestr(f"{stem}.dist-info/entry_points.txt", entry_points)
        zf.writestr("payload.bin", payload)
    path.write_bytes(buf.getvalue())
    return path


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


PLUGIN_EP = "[remo.providers]\nec2 = remo_provider_ec2.descriptor:DESCRIPTOR\n"


def release_dist(tmp: Path, version: str = "5.0.0") -> Path:
    dist = tmp / "dist"
    dist.mkdir()
    make_wheel(dist, "remo-cli", version, entry_points="[console_scripts]\nremo = x:y\n")
    make_wheel(dist, "remo-provider-ec2", version, entry_points=PLUGIN_EP)
    return dist


def write_manifest(dist: Path, tag: str) -> Path:
    channel = "prerelease" if tag.startswith("rc-") else "stable"
    data = rm.build(dist, tag, channel, REPO)
    out = dist / "manifest.json"
    out.write_text(rm.render_manifest(data), encoding="utf-8")
    return out


# ---------------------------------------------------------------------------
# required-checks (FR-006)
# ---------------------------------------------------------------------------


def contract(tmp: Path, release: list[str] | None = None) -> Path:
    path = tmp / "required-checks.json"
    release = release or ["Tests (Python 3.11)", "Lint & Types"]
    path.write_text(
        json.dumps(
            {"format": 1, "pull_request": release + ["dependency-review"], "release": release}
        ),
        encoding="utf-8",
    )
    return path


def run(
    name: str,
    status: str = "completed",
    conclusion: str | None = "success",
    started: str = "2026-12-16T10:00:00Z",
    rid: int = 1,
    app: str = "github-actions",
) -> dict:
    return {
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "started_at": started,
        "id": rid,
        "app": {"slug": app},
    }


class TestEvaluateChecks:
    def test_all_success(self) -> None:
        out = ri.evaluate_checks(["a", "b"], [run("a"), run("b")])
        assert out == {"a": "success", "b": "success"}

    def test_missing(self) -> None:
        assert ri.evaluate_checks(["a", "b"], [run("a")])["b"] == "missing"

    @pytest.mark.parametrize("status", ["queued", "in_progress"])
    def test_pending(self, status: str) -> None:
        assert (
            ri.evaluate_checks(["a"], [run("a", status=status, conclusion=None)])["a"] == "pending"
        )

    @pytest.mark.parametrize(
        "conclusion", ["failure", "neutral", "skipped", "cancelled", "timed_out", "action_required"]
    )
    def test_non_success_conclusions_fail(self, conclusion: str) -> None:
        assert (
            ri.evaluate_checks(["a"], [run("a", conclusion=conclusion)])["a"]
            == f"failed({conclusion})"
        )

    def test_latest_rerun_success_wins(self) -> None:
        runs = [
            run("a", conclusion="failure", started="2026-12-16T10:00:00Z", rid=1),
            run("a", conclusion="success", started="2026-12-16T11:00:00Z", rid=2),
        ]
        assert ri.evaluate_checks(["a"], runs)["a"] == "success"

    def test_latest_rerun_failure_wins(self) -> None:
        runs = [
            run("a", conclusion="success", started="2026-12-16T10:00:00Z", rid=1),
            run("a", conclusion="failure", started="2026-12-16T11:00:00Z", rid=2),
        ]
        assert ri.evaluate_checks(["a"], runs)["a"] == "failed(failure)"

    def test_another_apps_check_run_cannot_satisfy_a_gate(self) -> None:
        # Any app with `checks: write` can name a check run anything.
        assert ri.evaluate_checks(["a"], [run("a", app="some-other-app")])["a"] == "missing"

    def test_another_apps_later_success_cannot_mask_a_failure(self) -> None:
        runs = [
            run("a", conclusion="failure", started="2026-12-16T10:00:00Z", rid=1),
            run("a", started="2026-12-16T11:00:00Z", rid=2, app="some-other-app"),
        ]
        assert ri.evaluate_checks(["a"], runs)["a"] == "failed(failure)"

    def test_a_run_without_app_is_ignored(self) -> None:
        bare = run("a")
        del bare["app"]
        assert ri.evaluate_checks(["a"], [bare])["a"] == "missing"


class TestRequiredChecksCommand:
    def test_saved_runs_pass(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        runs = tmp_path / "runs.json"
        runs.write_text(
            json.dumps({"check_runs": [run("Tests (Python 3.11)"), run("Lint & Types")]})
        )
        rc = ri.main(
            ["required-checks", "--contract", str(contract(tmp_path)), "--check-runs", str(runs)]
        )
        assert rc == 0

    def test_saved_runs_name_every_bad_check(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        runs = tmp_path / "runs.json"
        runs.write_text(json.dumps([run("Lint & Types", conclusion="failure")]))
        rc = ri.main(
            ["required-checks", "--contract", str(contract(tmp_path)), "--check-runs", str(runs)]
        )
        err = capsys.readouterr().err
        assert rc == 1
        assert "Tests (Python 3.11): missing" in err
        assert "Lint & Types: failed(failure)" in err

    def test_green_api_answer_passes(
        self, tmp_path: Path, fake_gh: FakeGh, _no_sleep: list[float]
    ) -> None:
        fake_gh.answer(
            "api --paginate repos/o/r/commits/abc/check-runs",
            stdout=json.dumps({"check_runs": [run("Tests (Python 3.11)"), run("Lint & Types")]}),
        )
        rc = ri.main(
            [
                "required-checks",
                "--repo",
                "o/r",
                "--sha",
                "abc",
                "--contract",
                str(contract(tmp_path)),
                "--timeout",
                "0",
            ]
        )
        assert rc == 0

    def test_pending_past_timeout_fails(
        self, tmp_path: Path, fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake_gh.answer(
            "api --paginate repos/o/r/commits/abc/check-runs",
            stdout=json.dumps(
                {
                    "check_runs": [
                        run("Tests (Python 3.11)", status="in_progress", conclusion=None),
                        run("Lint & Types"),
                    ]
                }
            ),
        )
        rc = ri.main(
            [
                "required-checks",
                "--repo",
                "o/r",
                "--sha",
                "abc",
                "--contract",
                str(contract(tmp_path)),
                "--timeout",
                "0",
            ]
        )
        assert rc == 1
        assert "Tests (Python 3.11): pending" in capsys.readouterr().err

    def test_a_failed_check_stops_waiting(
        self, tmp_path: Path, fake_gh: FakeGh, _no_sleep: list[float]
    ) -> None:
        fake_gh.answer(
            "api --paginate repos/o/r/commits/abc/check-runs",
            stdout=json.dumps(
                {
                    "check_runs": [
                        run("Tests (Python 3.11)", conclusion="failure"),
                        run("Lint & Types", status="queued", conclusion=None),
                    ]
                }
            ),
        )
        rc = ri.main(
            [
                "required-checks",
                "--repo",
                "o/r",
                "--sha",
                "abc",
                "--contract",
                str(contract(tmp_path)),
                "--timeout",
                "3600",
            ]
        )
        assert rc == 1
        assert _no_sleep == []  # no polling once something failed for good

    def test_api_failure_is_a_refusal_after_three_attempts(
        self, tmp_path: Path, fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake_gh.answer("api", rc=1, stderr="HTTP 502")
        rc = ri.main(
            [
                "required-checks",
                "--repo",
                "o/r",
                "--sha",
                "abc",
                "--contract",
                str(contract(tmp_path)),
                "--timeout",
                "0",
            ]
        )
        assert rc == 1
        assert len(fake_gh.calls()) == 3
        assert "failed after 3 attempts" in capsys.readouterr().err

    def test_needs_repo_and_sha(self, tmp_path: Path) -> None:
        assert ri.main(["required-checks", "--contract", str(contract(tmp_path))]) == 2

    def test_bad_contract_is_a_usage_error(self, tmp_path: Path) -> None:
        bad = tmp_path / "c.json"
        bad.write_text(json.dumps({"format": 2, "release": ["x"]}))
        runs = tmp_path / "r.json"
        runs.write_text("[]")
        assert ri.main(["required-checks", "--contract", str(bad), "--check-runs", str(runs)]) == 2

    def test_real_contract_loads(self) -> None:
        names = ri.load_contract(ROOT / ".github" / "required-checks.json", "release")
        assert "Lint & Types" in names


# ---------------------------------------------------------------------------
# plan-uploads (FR-004)
# ---------------------------------------------------------------------------


class TestPlanUploads:
    def test_absent_assets_are_uploaded(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dist = release_dist(tmp_path)
        (tmp_path / "existing").mkdir()
        assert (
            ri.main(["plan-uploads", "--dist", str(dist), "--existing", str(tmp_path / "existing")])
            == 0
        )
        out = capsys.readouterr().out.split()
        assert out == sorted(p.name for p in dist.glob("*.whl"))

    def test_identical_assets_are_skipped(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dist = release_dist(tmp_path)
        existing = tmp_path / "existing"
        existing.mkdir()
        for w in dist.glob("*.whl"):
            (existing / w.name).write_bytes(w.read_bytes())
        assert ri.main(["plan-uploads", "--dist", str(dist), "--existing", str(existing)]) == 0
        assert capsys.readouterr().out == ""

    def test_changed_asset_refuses_everything(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dist = release_dist(tmp_path)
        existing = tmp_path / "existing"
        existing.mkdir()
        cli = next(dist.glob("remo_cli-*.whl"))
        (existing / cli.name).write_bytes(b"other bytes")
        assert ri.main(["plan-uploads", "--dist", str(dist), "--existing", str(existing)]) == 1
        captured = capsys.readouterr()
        assert captured.out == ""  # nothing to upload: the whole plan is refused
        assert hashlib.sha256(b"other bytes").hexdigest() in captured.err
        assert sha(cli) in captured.err

    def test_sbom_is_part_of_the_plan(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dist = release_dist(tmp_path)
        (dist / "sbom.cdx.json").write_text("{}\n")
        (tmp_path / "existing").mkdir()
        ri.main(["plan-uploads", "--dist", str(dist), "--existing", str(tmp_path / "existing")])
        assert "sbom.cdx.json" in capsys.readouterr().out.split()

    def test_only_restricts_the_plan(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dist = release_dist(tmp_path)
        write_manifest(dist, "v5.0.0")
        (tmp_path / "existing").mkdir()
        ri.main(
            [
                "plan-uploads",
                "--dist",
                str(dist),
                "--existing",
                str(tmp_path / "existing"),
                "--only",
                "manifest.json",
            ]
        )
        assert capsys.readouterr().out.split() == ["manifest.json"]

    def test_only_names_a_missing_file(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path)
        (tmp_path / "existing").mkdir()
        assert (
            ri.main(
                [
                    "plan-uploads",
                    "--dist",
                    str(dist),
                    "--existing",
                    str(tmp_path / "existing"),
                    "--only",
                    "manifest.json",
                ]
            )
            == 2
        )


# ---------------------------------------------------------------------------
# immutability (FR-005)
# ---------------------------------------------------------------------------


def releases_json(tmp: Path, releases: list[dict]) -> Path:
    path = tmp / "releases.json"
    path.write_text(json.dumps(releases))
    return path


class TestImmutability:
    def test_same_bytes_on_an_earlier_release_pass(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path)
        plug = next(dist.glob("remo_provider_ec2-*.whl"))
        rel = [
            {
                "tag_name": "rc-5.0.0rc1",
                "draft": False,
                "assets": [{"name": plug.name, "digest": f"sha256:{sha(plug)}"}],
            }
        ]
        assert (
            ri.main(
                [
                    "immutability",
                    "--repo",
                    REPO,
                    "--dist",
                    str(dist),
                    "--releases",
                    str(releases_json(tmp_path, rel)),
                ]
            )
            == 0
        )

    def test_changed_bytes_fail_naming_release_and_digests(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dist = release_dist(tmp_path)
        plug = next(dist.glob("remo_provider_ec2-*.whl"))
        old = "a" * 64
        rel = [
            {
                "tag_name": "rc-5.0.0rc1",
                "draft": False,
                "assets": [{"name": plug.name, "digest": f"sha256:{old}"}],
            }
        ]
        assert (
            ri.main(
                [
                    "immutability",
                    "--repo",
                    REPO,
                    "--dist",
                    str(dist),
                    "--releases",
                    str(releases_json(tmp_path, rel)),
                ]
            )
            == 1
        )
        err = capsys.readouterr().err
        assert plug.name in err and "rc-5.0.0rc1" in err and old in err and sha(plug) in err

    @pytest.mark.parametrize(
        "release",
        [
            {"tag_name": "rc-5.0.0rc1", "draft": True},
            {"tag_name": "tmux-3.8-r1", "draft": False},
            {"tag_name": "something-else", "draft": False},
            {"tag_name": "v5.0.0", "draft": False},  # excluded with --exclude-tag below
        ],
    )
    def test_drafts_helpers_and_the_excluded_tag_are_ignored(
        self, tmp_path: Path, release: dict
    ) -> None:
        dist = release_dist(tmp_path)
        plug = next(dist.glob("remo_provider_ec2-*.whl"))
        rel = [dict(release, assets=[{"name": plug.name, "digest": "sha256:" + "b" * 64}])]
        assert (
            ri.main(
                [
                    "immutability",
                    "--repo",
                    REPO,
                    "--dist",
                    str(dist),
                    "--exclude-tag",
                    "v5.0.0",
                    "--releases",
                    str(releases_json(tmp_path, rel)),
                ]
            )
            == 0
        )

    def test_asset_without_digest_is_downloaded_and_hashed(
        self, tmp_path: Path, fake_gh: FakeGh
    ) -> None:
        dist = release_dist(tmp_path)
        plug = next(dist.glob("remo_provider_ec2-*.whl"))
        published = tmp_path / "published"
        published.mkdir()
        (published / plug.name).write_bytes(b"different")
        fake_gh.answer(
            f"release download rc-5.0.0rc1 --repo {REPO} -p {plug.name}",
            copy=str(published / plug.name),
        )
        rel = [
            {
                "tag_name": "rc-5.0.0rc1",
                "draft": False,
                "assets": [{"name": plug.name, "digest": None}],
            }
        ]
        assert (
            ri.main(
                [
                    "immutability",
                    "--repo",
                    REPO,
                    "--dist",
                    str(dist),
                    "--releases",
                    str(releases_json(tmp_path, rel)),
                ]
            )
            == 1
        )
        assert any(c[:2] == ["release", "download"] for c in fake_gh.calls())

    def test_releases_are_read_from_the_api(self, tmp_path: Path, fake_gh: FakeGh) -> None:
        dist = release_dist(tmp_path)
        fake_gh.answer(
            f"api --paginate repos/{REPO}/releases", stdout=json.dumps([]) + json.dumps([])
        )
        assert ri.main(["immutability", "--repo", REPO, "--dist", str(dist)]) == 0

    def test_api_failure_fails_closed(self, tmp_path: Path, fake_gh: FakeGh) -> None:
        dist = release_dist(tmp_path)
        fake_gh.answer("api", rc=1, stderr="boom")
        assert ri.main(["immutability", "--repo", REPO, "--dist", str(dist)]) == 1


# ---------------------------------------------------------------------------
# sbom (FR-007)
# ---------------------------------------------------------------------------

LOCK = """version = 1
revision = 3
requires-python = ">=3.11"

[[package]]
name = "click"
version = "8.5.1"
source = { registry = "https://pypi.org/simple" }
sdist = { url = "https://x/click.tar.gz", hash = "sha256:%(h1)s", size = 1 }
wheels = [{ url = "https://x/click.whl", hash = "sha256:%(h2)s", size = 1 }]

[[package]]
name = "pytest"
version = "9.0.0"
source = { registry = "https://pypi.org/simple" }
sdist = { url = "https://x/pytest.tar.gz", hash = "sha256:%(h3)s", size = 1 }

[[package]]
name = "remo-cli"
version = "5.0.0"
source = { editable = "." }
dependencies = [{ name = "click" }]

[package.optional-dependencies]
dev = [{ name = "pytest" }]
""" % {"h1": "1" * 64, "h2": "2" * 64, "h3": "3" * 64}


class TestSbom:
    def test_shape_and_contents(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path)
        lock = tmp_path / "uv.lock"
        lock.write_text(LOCK)
        doc = json.loads(ri.build_sbom(lock, dist, "v5.0.0"))
        assert doc["bomFormat"] == "CycloneDX" and doc["specVersion"] == "1.5"
        assert doc["metadata"]["component"]["version"] == "5.0.0"
        names = {c["name"] for c in doc["components"]}
        assert "click" in names
        assert "pytest" not in names  # dev tooling is not shipped
        click = next(c for c in doc["components"] if c["name"] == "click")
        assert click["purl"] == "pkg:pypi/click@8.5.1"
        assert {h["content"] for h in click["hashes"]} == {"1" * 64, "2" * 64}
        for whl in dist.glob("*.whl"):
            comp = next(
                c
                for c in doc["components"]
                if {"name": "remo:file", "value": whl.name} in c.get("properties", [])
            )
            assert comp["hashes"] == [{"alg": "SHA-256", "content": sha(whl)}]

    def test_deterministic(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path)
        lock = tmp_path / "uv.lock"
        lock.write_text(LOCK)
        assert ri.build_sbom(lock, dist, "v5.0.0") == ri.build_sbom(lock, dist, "v5.0.0")

    def test_incomplete_lock_entry_fails(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path)
        lock = tmp_path / "uv.lock"
        lock.write_text(LOCK.replace('version = "8.5.1"\n', ""))
        out = tmp_path / "sbom.json"
        assert (
            ri.main(
                [
                    "sbom",
                    "--lock",
                    str(lock),
                    "--dist",
                    str(dist),
                    "--tag",
                    "v5.0.0",
                    "--out",
                    str(out),
                ]
            )
            == 1
        )
        assert not out.exists()

    def test_registry_package_without_hashes_fails(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path)
        lock = tmp_path / "uv.lock"
        text = LOCK.replace(
            'sdist = { url = "https://x/click.tar.gz", hash = "sha256:'
            + "1" * 64
            + '", size = 1 }\n',
            "",
        )
        text = text.replace(
            'wheels = [{ url = "https://x/click.whl", hash = "sha256:'
            + "2" * 64
            + '", size = 1 }]\n',
            "",
        )
        lock.write_text(text)
        with pytest.raises(ri.IntegrityError):
            ri.build_sbom(lock, dist, "v5.0.0")

    def test_real_lockfile_generates(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path)
        doc = json.loads(ri.build_sbom(ROOT / "uv.lock", dist, "v5.0.0"))
        assert len(doc["components"]) > 10


# ---------------------------------------------------------------------------
# check-metadata (FR-009)
# ---------------------------------------------------------------------------

PYPROJECT = '[project]\nname = "remo-cli"\nversion = "5.0.0"\nrequires-python = ">=3.11"\n'
META_LOCK = (
    'version = 1\n\n[[package]]\nname = "remo-cli"\nversion = "%s"\nsource = { editable = "." }\n'
)


class TestCheckMetadata:
    def _files(self, tmp: Path, lock_version: str = "5.0.0") -> tuple[Path, Path]:
        (tmp / "pyproject.toml").write_text(PYPROJECT)
        (tmp / "uv.lock").write_text(META_LOCK % lock_version)
        return tmp / "uv.lock", tmp / "pyproject.toml"

    def _run(self, dist: Path, lock: Path, pyproject: Path, tag: str = "v5.0.0") -> int:
        return ri.main(
            [
                "check-metadata",
                "--dist",
                str(dist),
                "--tag",
                tag,
                "--lock",
                str(lock),
                "--pyproject",
                str(pyproject),
            ]
        )

    def test_consistent(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path)
        assert self._run(dist, *self._files(tmp_path)) == 0

    def test_rc_tag(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path, "5.0.0rc4")
        assert self._run(dist, *self._files(tmp_path, "5.0.0rc4"), tag="rc-5.0.0rc4") == 0

    def test_cli_version_differs_from_tag(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dist = release_dist(tmp_path)
        assert self._run(dist, *self._files(tmp_path), tag="v5.0.1") == 1
        assert "5.0.1" in capsys.readouterr().err

    def test_lock_version_differs(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path)
        assert self._run(dist, *self._files(tmp_path, "4.4.2")) == 1

    def test_plugin_without_entry_point(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dist = release_dist(tmp_path)
        next(dist.glob("remo_provider_ec2-*.whl")).unlink()
        make_wheel(dist, "remo-provider-ec2", "5.0.0", entry_points="[console_scripts]\nx = y:z\n")
        assert self._run(dist, *self._files(tmp_path)) == 1
        assert "remo.providers" in capsys.readouterr().err

    def test_requires_python_mismatch(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path)
        next(dist.glob("remo_provider_ec2-*.whl")).unlink()
        make_wheel(
            dist, "remo-provider-ec2", "5.0.0", entry_points=PLUGIN_EP, requires_python=">=3.10"
        )
        assert self._run(dist, *self._files(tmp_path)) == 1

    def test_plugin_version_differs_from_tag(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dist = release_dist(tmp_path)
        next(dist.glob("remo_provider_ec2-*.whl")).unlink()
        make_wheel(dist, "remo-provider-ec2", "0.1.0", entry_points=PLUGIN_EP)
        assert self._run(dist, *self._files(tmp_path)) == 1
        assert "lockstep" in capsys.readouterr().err

    def test_lock_plugin_version_differs(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dist = release_dist(tmp_path)
        lock, pyproject = self._files(tmp_path)
        lock.write_text(
            lock.read_text()
            + '\n[[package]]\nname = "remo-provider-ec2"\nversion = "0.1.0"\n'
            + 'source = { editable = "plugins/ec2" }\n'
        )
        assert self._run(dist, lock, pyproject) == 1
        assert "remo-provider-ec2 0.1.0" in capsys.readouterr().err

    def test_lock_plugin_in_lockstep(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path)
        lock, pyproject = self._files(tmp_path)
        lock.write_text(
            lock.read_text()
            + '\n[[package]]\nname = "remo-provider-ec2"\nversion = "5.0.0"\n'
            + 'source = { editable = "plugins/ec2" }\n'
        )
        assert self._run(dist, lock, pyproject) == 0

    def test_foreign_wheel(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path)
        make_wheel(dist, "somebody-else", "1.0")
        assert self._run(dist, *self._files(tmp_path)) == 1

    def test_non_product_tag_is_a_usage_error(self, tmp_path: Path) -> None:
        dist = release_dist(tmp_path)
        assert self._run(dist, *self._files(tmp_path), tag="tmux-3.8-r1") == 2


# ---------------------------------------------------------------------------
# verify-release (FR-002)
# ---------------------------------------------------------------------------


def attestation(digest: str) -> str:
    return json.dumps(
        [
            {
                "verificationResult": {
                    "statement": {"subject": [{"name": "f", "digest": {"sha256": digest}}]}
                }
            }
        ]
    )


class TestVerifyRelease:
    def _release(self, tmp: Path, fake_gh: FakeGh, *, attest: bool = True) -> tuple[Path, Path]:
        dist = release_dist(tmp)
        manifest = write_manifest(dist, "v5.0.0")
        (dist / "sbom.cdx.json").write_text('{"bomFormat": "CycloneDX"}\n')
        assets = tmp / "assets"
        assets.mkdir()
        for f in [*dist.glob("*.whl"), dist / "sbom.cdx.json"]:
            (assets / f.name).write_bytes(f.read_bytes())
            if attest:
                fake_gh.answer(f"attestation verify {assets / f.name} ", stdout=attestation(sha(f)))
        return assets, manifest

    def _run(self, assets: Path, manifest: Path) -> int:
        return ri.main(
            ["verify-release", "--repo", REPO, "--assets", str(assets), "--manifest", str(manifest)]
        )

    def test_complete_release_passes(self, tmp_path: Path, fake_gh: FakeGh) -> None:
        assets, manifest = self._release(tmp_path, fake_gh)
        assert self._run(assets, manifest) == 0
        verified = [c[2] for c in fake_gh.calls() if c[:2] == ["attestation", "verify"]]
        assert sorted(Path(v).name for v in verified) == sorted(p.name for p in assets.iterdir())

    def test_missing_wheel(
        self, tmp_path: Path, fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assets, manifest = self._release(tmp_path, fake_gh)
        next(assets.glob("remo_provider_ec2-*.whl")).unlink()
        assert self._run(assets, manifest) == 1
        assert "not on the release" in capsys.readouterr().err

    def test_unlisted_wheel(
        self, tmp_path: Path, fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assets, manifest = self._release(tmp_path, fake_gh)
        make_wheel(assets, "remo-provider-extra", "1.0", entry_points=PLUGIN_EP)
        assert self._run(assets, manifest) == 1
        assert "not in the manifest" in capsys.readouterr().err

    def test_digest_mismatch(
        self, tmp_path: Path, fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assets, manifest = self._release(tmp_path, fake_gh)
        cli = next(assets.glob("remo_cli-*.whl"))
        cli.write_bytes(cli.read_bytes() + b"x")
        assert self._run(assets, manifest) == 1
        assert f"{cli.name}: release copy sha256" in capsys.readouterr().err

    def test_missing_sbom(
        self, tmp_path: Path, fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assets, manifest = self._release(tmp_path, fake_gh)
        (assets / "sbom.cdx.json").unlink()
        assert self._run(assets, manifest) == 1
        assert "sbom.cdx.json: missing" in capsys.readouterr().err

    def test_attestation_not_verifiable(
        self, tmp_path: Path, fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assets, manifest = self._release(tmp_path, fake_gh, attest=False)
        fake_gh.answer("attestation verify", rc=1, stderr="no attestations found")
        assert self._run(assets, manifest) == 1
        assert "attestation not verified" in capsys.readouterr().err

    def test_attestation_for_other_bytes(
        self, tmp_path: Path, fake_gh: FakeGh, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assets, manifest = self._release(tmp_path, fake_gh, attest=False)
        fake_gh.answer("attestation verify", stdout=attestation("c" * 64))
        assert self._run(assets, manifest) == 1
        err = capsys.readouterr().err
        assert "no provenance attestation for sha256" in err
        assert "sbom.cdx.json: no provenance attestation" in err

    def test_malformed_manifest_is_a_usage_error(self, tmp_path: Path, fake_gh: FakeGh) -> None:
        assets, manifest = self._release(tmp_path, fake_gh)
        manifest.write_text(json.dumps(json.loads(manifest.read_text())))
        assert self._run(assets, manifest) == 2
