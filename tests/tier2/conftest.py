"""Tier 2 install qualification harness (spec 038 FR-013/FR-014).

Real wheels, built from this tree at two stamped versions, laid out as two
local GitHub releases; the real install.sh; the real uv (and pipx). Only
`curl` is shimmed, and only for GitHub's release-download and releases-API
URLs, which it answers from the fixture tree; every other URL goes to the real
curl, and the tool managers resolve third-party dependencies from the package
index as they would for a user.

Opt-in: REMO_RUN_TIER2=1. Without it every test here is skipped with that
reason. With it, a missing uv (or pipx when REMO_TIER2_REQUIRE_PIPX=1) is a
failure, never a skip: CI must not pass by not running.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REPO = "get2knowio/remo"
OLD, NEW = "98.0.0", "98.1.0"
ENABLED = os.environ.get("REMO_RUN_TIER2") == "1"
REQUIRE_PIPX = os.environ.get("REMO_TIER2_REQUIRE_PIPX") == "1"
SKIP_REASON = "Tier 2 install suite is opt-in: set REMO_RUN_TIER2=1 (CI does, on Linux and macOS)"

# What the tree copy needs to build every workspace wheel.
_COPY = ("pyproject.toml", "uv.lock", "README.md", "LICENSE", "src", "ansible", "plugins")

CURL_SHIM = r"""#!{py}
import os, pathlib, sys
ROOT = pathlib.Path({root!r})
REAL = {real!r}
REPO = {repo!r}
args = sys.argv[1:]
out = url = None
i = 0
while i < len(args):
    a = args[i]
    if a == "-o":
        out = args[i + 1]; i += 2; continue
    if not a.startswith("-"):
        url = a
    i += 1
with open(ROOT / "curl.log", "a") as fh:
    fh.write((url or "") + "\n")
dl = "https://github.com/%s/releases/" % REPO
api = "https://api.github.com/repos/%s/releases" % REPO
path = None
if url and url.startswith(dl + "download/"):
    path = ROOT / url[len(dl + "download/"):]
elif url and url.startswith(dl + "latest/download/"):
    path = ROOT / "latest" / url[len(dl + "latest/download/"):]
elif url and url.startswith(api):
    path = ROOT / "api-releases.json"
if path is None:
    os.execv(REAL, [REAL] + args)
if not path.is_file():
    sys.stderr.write("curl: (22) The requested URL returned error: 404\n")
    sys.exit(22)
data = path.read_bytes()
if out:
    pathlib.Path(out).write_bytes(data)
else:
    sys.stdout.buffer.write(data)
"""


def _copy_tree(dest: Path) -> None:
    dest.mkdir(parents=True)
    for name in _COPY:
        src = ROOT / name
        if src.is_dir():
            shutil.copytree(
                src,
                dest / name,
                ignore=shutil.ignore_patterns(
                    "__pycache__", "*.pyc", ".venv", "tests", ".pytest_cache"
                ),
            )
        else:
            shutil.copy2(src, dest / name)
    # Referenced by [tool.uv.sources]; uv validates the path even when building.
    fixture = Path("tests") / "fixtures" / "remo_fixture_provider"
    shutil.copytree(ROOT / fixture, dest / fixture, ignore=shutil.ignore_patterns("__pycache__"))


def _stamp(pyproject: Path, version: str) -> None:
    lines = pyproject.read_text(encoding="utf-8").splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.startswith("version = "):
            lines[i] = f'version = "{version}"\n'
            break
    else:  # pragma: no cover - the root project always has a version
        raise AssertionError("no version line in pyproject.toml")
    pyproject.write_text("".join(lines), encoding="utf-8")


def _build_release(work: Path, releases: Path, version: str) -> Path:
    tree = work / f"tree-{version}"
    _copy_tree(tree)
    _stamp(tree / "pyproject.toml", version)
    dist = work / f"dist-{version}"
    subprocess.run(
        ["uv", "build", "--wheel", "--all-packages", "-o", str(dist)],
        cwd=tree,
        check=True,
        capture_output=True,
        text=True,
    )
    tag = f"v{version}"
    folder = releases / tag
    folder.mkdir(parents=True)
    for whl in dist.glob("*.whl"):
        shutil.copy2(whl, folder / whl.name)
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "release_manifest.py"),
            "generate",
            "--dist",
            str(folder),
            "--tag",
            tag,
            "--channel",
            "stable",
            "--repo",
            REPO,
            "--out",
            str(folder / "manifest.json"),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return folder


def _api_releases(tags: list[str]) -> str:
    rows = []
    for tag in tags:
        rows.append(
            {
                "tag_name": tag,
                "name": tag,
                "draft": False,
                "prerelease": False,
                "assets": [
                    {
                        "name": "manifest.json",
                        "browser_download_url": f"https://github.com/{REPO}/releases/download/{tag}/manifest.json",
                    }
                ],
            }
        )
    return json.dumps(rows, indent=2) + "\n"


@dataclass
class Tier2:
    releases: Path
    home: Path
    bin_dir: Path
    env: dict[str, str]
    installer: str = "uv"
    _log: list[str] = field(default_factory=list)

    # -- running ---------------------------------------------------------------
    def install(self, *args: str, expect: int | None = 0) -> subprocess.CompletedProcess[str]:
        r = subprocess.run(
            ["bash", str(ROOT / "install.sh"), *args],
            env=self.env,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=900,
        )
        if expect is not None:
            assert r.returncode == expect, (
                f"install.sh {args} exited {r.returncode}\n{r.stdout}\n{r.stderr}"
            )
        return r

    def remo(self, *args: str) -> subprocess.CompletedProcess[str]:
        exe = self.tool_bin / "remo"
        assert exe.exists(), f"no remo at {exe}"
        return subprocess.run(
            [str(exe), *args], env=self.env, capture_output=True, text=True, timeout=120
        )

    def version(self) -> str:
        r = self.remo("--version")
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    def providers(self) -> subprocess.CompletedProcess[str]:
        r = self.remo("providers")
        assert r.returncode == 0, r.stdout + r.stderr
        return r

    # -- state -----------------------------------------------------------------
    @property
    def record(self) -> Path:
        return self.home / ".config" / "remo" / "install.json"

    @property
    def tool_bin(self) -> Path:
        return self.bin_dir

    @property
    def tool_python(self) -> Path:
        if self.installer == "uv":
            return Path(self.env["UV_TOOL_DIR"]) / "remo-cli" / "bin" / "python"
        return Path(self.env["PIPX_HOME"]) / "venvs" / "remo-cli" / "bin" / "python"

    def curl_log(self) -> list[str]:
        log = self.releases / "curl.log"
        return log.read_text().splitlines() if log.exists() else []

    def reset_curl_log(self) -> None:
        (self.releases / "curl.log").unlink(missing_ok=True)


@pytest.fixture(scope="session")
def tier2_releases(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if not ENABLED:
        pytest.skip(SKIP_REASON)
    if shutil.which("uv") is None:
        pytest.fail("REMO_RUN_TIER2=1 but uv is not on PATH")
    work = tmp_path_factory.mktemp("tier2-build")
    releases = work / "releases"
    releases.mkdir()
    _build_release(work, releases, OLD)
    newest = _build_release(work, releases, NEW)
    shutil.copytree(newest, releases / "latest")
    (releases / "api-releases.json").write_text(_api_releases([f"v{NEW}", f"v{OLD}"]))
    return releases


def _make_env(base: Path, releases: Path, installer: str) -> Tier2:
    home = base / "home"
    home.mkdir(parents=True)
    shim_dir = base / "shim"
    shim_dir.mkdir()
    real_curl = shutil.which("curl")
    if real_curl is None:
        pytest.fail("curl is required for the Tier 2 suite")
    shim = shim_dir / "curl"
    shim.write_text(
        CURL_SHIM.format(py=sys.executable, root=str(releases), real=real_curl, repo=REPO)
    )
    shim.chmod(0o755)
    bin_dir = base / "bin"
    env = {
        "PATH": os.pathsep.join([str(shim_dir), str(bin_dir), os.environ.get("PATH", "")]),
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "UV_TOOL_DIR": str(base / "uv-tools"),
        "UV_TOOL_BIN_DIR": str(bin_dir),
        "PIPX_HOME": str(base / "pipx"),
        "PIPX_BIN_DIR": str(bin_dir),
        "PIPX_MAN_DIR": str(base / "pipx-man"),
        "SHELL": "/bin/sh",
        "LANG": os.environ.get("LANG", "C.UTF-8"),
    }
    # Share the uv download cache: isolation is about what gets installed, not
    # about re-downloading every third-party wheel per test.
    for key in (
        "UV_CACHE_DIR",
        "UV_PYTHON_INSTALL_DIR",
        "SSL_CERT_FILE",
        "REQUESTS_CA_BUNDLE",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "NO_PROXY",
        "https_proxy",
        "http_proxy",
        "no_proxy",
        "UV_INDEX_URL",
        "PIP_INDEX_URL",
        "PIP_CERT",
    ):
        if key in os.environ:
            env[key] = os.environ[key]
    if "UV_CACHE_DIR" not in env:
        env["UV_CACHE_DIR"] = str(Path(os.environ.get("HOME", str(base))) / ".cache" / "uv")
    return Tier2(releases=releases, home=home, bin_dir=bin_dir, env=env, installer=installer)


@pytest.fixture
def uv_env(tier2_releases: Path, tmp_path: Path) -> Tier2:
    # install.sh picks uv whenever it is on PATH, so nothing needs hiding here.
    return _make_env(tmp_path, tier2_releases, "uv")


@pytest.fixture
def pipx_env(tier2_releases: Path, tmp_path: Path) -> Tier2:
    pipx = shutil.which("pipx")
    if pipx is None:
        if REQUIRE_PIPX:
            pytest.fail("REMO_TIER2_REQUIRE_PIPX=1 but pipx is not on PATH")
        pytest.skip(
            "pipx is not installed on this runner (required only where REMO_TIER2_REQUIRE_PIPX=1)"
        )
    env = _make_env(tmp_path, tier2_releases, "pipx")
    # install.sh prefers uv when both exist: drop every PATH entry holding uv and
    # expose pipx alone through a directory of its own.
    only_pipx = tmp_path / "only-pipx"
    only_pipx.mkdir()
    (only_pipx / "pipx").symlink_to(pipx)
    entries = env.env["PATH"].split(os.pathsep)
    kept = [p for p in entries[2:] if not (Path(p) / "uv").exists()]
    env.env["PATH"] = os.pathsep.join([*entries[:2], str(only_pipx), *kept])
    if shutil.which("uv", path=env.env["PATH"]):
        pytest.fail("cannot hide uv from the pipx scenarios on this runner")
    return env
