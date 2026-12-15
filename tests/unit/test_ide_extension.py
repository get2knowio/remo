"""remo's editor extension, its viewer watchdog and its offline package (spec 032).

Contract: specs/032-browser-session/contracts/editor-extension.md. The
JavaScript is tested with ``node --test`` (research R14): a missing ``node``
FAILS these tests rather than skipping them (Constitution VI; GitHub's
runners ship Node).
"""

from __future__ import annotations

import json
import shutil
import signal
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
FILES = REPO_ROOT / "ansible" / "roles" / "ide" / "files"
EXT = FILES / "remo-terminals"
VIEWER = EXT / "viewer.sh"
PACK = FILES / "pack_vsix.py"


def require_node() -> str:
    node = shutil.which("node")
    if node is None:
        pytest.fail("node is required by this test and is not installed")
    return node


def test_node_tests_pass() -> None:
    node = require_node()
    tests = sorted(str(p) for p in (EXT / "test").glob("*.test.js"))
    assert len(tests) >= 2, tests
    result = subprocess.run(
        [node, "--test", *tests], capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]


def test_extension_sources_parse() -> None:
    node = require_node()
    for name in ("extension.js", "sync.js"):
        result = subprocess.run(
            [node, "--check", str(EXT / name)], capture_output=True, text=True, check=False
        )
        assert result.returncode == 0, result.stderr


def test_package_identity_and_profile() -> None:
    pkg = json.loads((EXT / "package.json").read_text())
    assert (pkg["publisher"], pkg["name"]) == ("remo", "remo-terminals")
    assert pkg["main"] == "./extension.js"
    assert pkg["engines"]["vscode"] == "^1.80.0"
    profiles = pkg["contributes"]["terminal"]["profiles"]
    assert profiles == [{"id": "remo.sessionTerminal", "title": "remo terminal"}]
    assert "onTerminalProfile:remo.sessionTerminal" in pkg["activationEvents"]
    # No dependencies: the package installs offline from one file (FR-047).
    assert "dependencies" not in pkg


# ---------------------------------------------------------------------------
# viewer.sh (research R7)
# ---------------------------------------------------------------------------


def _wait_exit(proc: subprocess.Popen[bytes], seconds: float) -> int | None:
    try:
        return proc.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        return None


def test_viewer_hangs_up_when_its_window_is_gone() -> None:
    owner = subprocess.Popen(["sleep", "60"])
    viewer = subprocess.Popen(["sh", str(VIEWER), str(owner.pid), "sleep", "60"])
    try:
        assert _wait_exit(viewer, 3) is None  # the owner lives: the viewer stays
        owner.kill()
        owner.wait()
        assert _wait_exit(viewer, 10) == -signal.SIGHUP
    finally:
        for p in (owner, viewer):
            if p.poll() is None:
                p.kill()
                p.wait()


def test_viewer_with_a_vanished_owner_hangs_up_at_once() -> None:
    gone = subprocess.Popen(["true"])
    gone.wait()
    viewer = subprocess.Popen(["sh", str(VIEWER), str(gone.pid), "sleep", "60"])
    try:
        assert _wait_exit(viewer, 10) == -signal.SIGHUP
    finally:
        if viewer.poll() is None:
            viewer.kill()
            viewer.wait()


def test_viewer_passes_the_command_through_and_its_watcher_ends_with_it() -> None:
    owner = subprocess.Popen(["sleep", "60"])
    try:
        result = subprocess.run(
            ["sh", str(VIEWER), str(owner.pid), "sh", "-c", "echo $$; exit 3"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert result.returncode == 3
        viewer_pid = result.stdout.strip()
        assert viewer_pid.isdigit()
        # The watcher notices its viewer is gone within its 2 s period.
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            ps = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True, check=False)
            if not any(
                "remo-ide-watch" in line and f" {viewer_pid} " in f"{line} "
                for line in ps.stdout.splitlines()
            ):
                break
            time.sleep(0.2)
        else:
            pytest.fail("the watcher outlived its viewer")
        assert owner.poll() is None  # never touches the editor
    finally:
        owner.kill()
        owner.wait()


@pytest.mark.parametrize("args", [[], ["123"], ["abc", "true"], ["", "true"], ["-1", "true"]])
def test_viewer_usage_errors(args: list[str]) -> None:
    result = subprocess.run(["sh", str(VIEWER), *args], capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert result.stderr


def test_viewer_is_posix_shellcheck_clean() -> None:
    exe = shutil.which("shellcheck")
    if exe is None:
        pytest.fail("shellcheck is required by this test and is not installed")
    result = subprocess.run(
        [exe, "-s", "sh", str(VIEWER)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout


# ---------------------------------------------------------------------------
# pack_vsix.py (FR-047)
# ---------------------------------------------------------------------------


def _pack(out: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(PACK), str(EXT), str(out)], capture_output=True, text=True, check=False
    )


def test_pack_is_deterministic_and_holds_only_the_runtime_files(tmp_path: Path) -> None:
    a, b = tmp_path / "a.vsix", tmp_path / "b.vsix"
    assert _pack(a).returncode == 0
    time.sleep(1.1)
    assert _pack(b).returncode == 0
    assert a.read_bytes() == b.read_bytes()
    assert (a.stat().st_mode & 0o777) == 0o644
    assert not (tmp_path / "a.vsix.part").exists()
    with zipfile.ZipFile(a) as zf:
        assert zf.namelist() == [
            "extension.vsixmanifest",
            "[Content_Types].xml",
            "extension/package.json",
            "extension/extension.js",
            "extension/sync.js",
            "extension/viewer.sh",
        ]
        for name in ("package.json", "extension.js", "sync.js", "viewer.sh"):
            assert zf.read("extension/" + name) == (EXT / name).read_bytes()
        manifest = zf.read("extension.vsixmanifest").decode()
    pkg = json.loads((EXT / "package.json").read_text())
    assert (
        f'Id="{pkg["name"]}" Version="{pkg["version"]}" Publisher="{pkg["publisher"]}"' in manifest
    )
    assert 'Value="^1.80.0"' in manifest


def test_pack_refuses_a_package_without_identity(tmp_path: Path) -> None:
    src = tmp_path / "src"
    shutil.copytree(EXT, src)
    pkg = json.loads((src / "package.json").read_text())
    del pkg["publisher"]
    (src / "package.json").write_text(json.dumps(pkg))
    result = subprocess.run(
        [sys.executable, str(PACK), str(src), str(tmp_path / "x.vsix")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "publisher" in result.stderr
    assert not (tmp_path / "x.vsix").exists()
    assert not (tmp_path / "x.vsix.part").exists()


def test_pack_usage() -> None:
    result = subprocess.run(
        [sys.executable, str(PACK)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 2
