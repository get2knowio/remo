"""Tier 2 install qualification on real wheels (spec 038 User Story 3).

Every scenario runs the real install.sh against two locally-staged releases
(v98.0.0, v98.1.0 = latest) built from this tree, with the real uv (or pipx)
doing the install. See conftest.py for the harness and the opt-in switch.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import zipfile
from pathlib import Path


from .conftest import NEW, OLD, Tier2, _make_env


def _record(env: Tier2) -> dict:
    assert env.record.exists(), "install.sh wrote no install record"
    return json.loads(env.record.read_text())


def _dist_version(env: Tier2, dist: str) -> str | None:
    r = subprocess.run(
        [
            str(env.tool_python),
            "-c",
            "import sys, importlib.metadata as m\n"
            "try: print(m.version(sys.argv[1]))\n"
            "except m.PackageNotFoundError: print('')",
            dist,
        ],
        capture_output=True,
        text=True,
        env=env.env,
    )
    assert r.returncode == 0, r.stderr
    return r.stdout.strip() or None


def _manifest_versions(env: Tier2, tag: str) -> dict[str, str]:
    data = json.loads((env.releases / tag / "manifest.json").read_text())
    return {c["dist"]: c["version"] for c in data["components"]}


def _broken_plugin_wheel(dest: Path) -> Path:
    """A third-party plugin whose entry point names a module that does not exist."""
    name = "remo_broken_plugin-0.0.1"
    whl = dest / f"{name}-py3-none-any.whl"
    files = {
        f"{name}.dist-info/METADATA": "Metadata-Version: 2.1\nName: remo-broken-plugin\nVersion: 0.0.1\n",
        f"{name}.dist-info/WHEEL": "Wheel-Version: 1.0\nGenerator: tier2\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{name}.dist-info/entry_points.txt": "[remo.providers]\nbroken = remo_no_such_module:DESCRIPTOR\n",
    }
    record = "".join(f"{p},,\n" for p in files) + f"{name}.dist-info/RECORD,,\n"
    with zipfile.ZipFile(whl, "w") as zf:
        for path, body in files.items():
            zf.writestr(path, body)
        zf.writestr(f"{name}.dist-info/RECORD", record)
    return whl


def _api_mismatch_plugin_wheel(dest: Path) -> Path:
    """A third-party plugin that imports fine but targets provider API version 99."""
    name = "remo_api_mismatch_plugin-0.0.1"
    whl = dest / f"{name}-py3-none-any.whl"
    files = {
        "remo_api_mismatch_plugin.py": "REMO_PROVIDER_API_VERSION = 99\nDESCRIPTOR = None\n",
        f"{name}.dist-info/METADATA": "Metadata-Version: 2.1\nName: remo-api-mismatch-plugin\nVersion: 0.0.1\n",
        f"{name}.dist-info/WHEEL": "Wheel-Version: 1.0\nGenerator: tier2\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{name}.dist-info/entry_points.txt": "[remo.providers]\nmismatch = remo_api_mismatch_plugin:DESCRIPTOR\n",
    }
    record = "".join(f"{p},,\n" for p in files) + f"{name}.dist-info/RECORD,,\n"
    with zipfile.ZipFile(whl, "w") as zf:
        for path, body in files.items():
            zf.writestr(path, body)
        zf.writestr(f"{name}.dist-info/RECORD", record)
    return whl


def _private_releases(env: Tier2, tmp_path: Path) -> Tier2:
    """Give a test its own copy of the release tree, to tamper with freely."""
    own = tmp_path / "own-releases"
    shutil.copytree(env.releases, own)
    base = tmp_path / "private"
    return _make_env(base, own, env.installer)


# -- US3-1: core without extras ------------------------------------------------


def test_core_installs_without_extras(uv_env: Tier2) -> None:
    uv_env.install("--version", OLD)
    assert OLD in uv_env.version()
    rec = _record(uv_env)
    assert rec["version"] == OLD and rec["installer"] == "uv"
    assert rec["extras"] == [] and rec["plugins"] == []
    assert _dist_version(uv_env, "remo-provider-hetzner") is None
    assert _dist_version(uv_env, "remo-provider-ec2") is None
    assert "Provider API version" in uv_env.providers().stdout


# -- US3-2 / US3-3: plugin add/remove, exact compatible first-party plugins -------


def test_first_party_plugin_add_and_remove(uv_env: Tier2) -> None:
    uv_env.install("--version", NEW, "--with", "hetzner")
    expected = _manifest_versions(uv_env, f"v{NEW}")
    assert _dist_version(uv_env, "remo-provider-hetzner") == expected["remo-provider-hetzner"]
    assert _dist_version(uv_env, "remo-cli") == NEW
    listing = uv_env.providers().stdout
    assert "hetzner" in listing and "Skipped plugins" not in listing
    assert "hetzner" in _record(uv_env)["plugins"]

    uv_env.install("--version", NEW, "--without", "hetzner")
    assert _dist_version(uv_env, "remo-provider-hetzner") is None
    assert "hetzner" not in _record(uv_env)["plugins"]


def test_two_first_party_plugins_then_drop_one(uv_env: Tier2) -> None:
    uv_env.install("--version", NEW, "--with", "ec2,hetzner")
    expected = _manifest_versions(uv_env, f"v{NEW}")
    for dist in ("remo-provider-ec2", "remo-provider-hetzner"):
        assert _dist_version(uv_env, dist) == expected[dist]
    listing = uv_env.providers().stdout
    assert "ec2" in listing and "hetzner" in listing and "Skipped plugins" not in listing
    assert sorted(_record(uv_env)["plugins"]) == ["ec2", "hetzner"]

    uv_env.install("--version", NEW, "--without", "hetzner")
    assert _dist_version(uv_env, "remo-provider-hetzner") is None
    assert _dist_version(uv_env, "remo-provider-ec2") == expected["remo-provider-ec2"]
    assert _record(uv_env)["plugins"] == ["ec2"]


def test_unknown_with_name_fails_before_any_wheel_download(uv_env: Tier2) -> None:
    uv_env.reset_curl_log()
    r = uv_env.install("--version", NEW, "--with", "bogus", expect=None)
    assert r.returncode != 0
    assert "Unknown --with name 'bogus'" in r.stderr
    assert "Accepted for" in r.stderr and "ec2" in r.stderr and "hetzner" in r.stderr
    assert not [u for u in uv_env.curl_log() if u.endswith(".whl")], uv_env.curl_log()
    assert not uv_env.record.exists()
    assert not (uv_env.tool_bin / "remo").exists()


# -- US3-4: unknown and broken third-party plugins -------------------------------


def test_broken_third_party_plugin_is_diagnosed_not_fatal(uv_env: Tier2, tmp_path: Path) -> None:
    whl = _broken_plugin_wheel(tmp_path)
    r = uv_env.install("--version", NEW, "--with-pkg", str(whl))
    assert "not covered by the release manifest" in r.stderr
    listing = uv_env.providers()
    assert "Skipped plugins" in listing.stdout
    assert "remo_no_such_module" in listing.stdout
    assert NEW in uv_env.version()


def test_plugin_for_another_provider_api_version_is_named(uv_env: Tier2, tmp_path: Path) -> None:
    whl = _api_mismatch_plugin_wheel(tmp_path)
    uv_env.install("--version", NEW, "--with-pkg", str(whl))
    r = uv_env.providers()
    out = r.stdout + r.stderr
    assert "remo-api-mismatch-plugin" in out
    assert "targets provider API version 99" in out
    assert NEW in uv_env.version()


# -- US3-5: upgrade and rollback -------------------------------------------------


def test_upgrade_to_latest_then_roll_back(uv_env: Tier2) -> None:
    uv_env.install("--version", OLD, "--with", "ec2")
    uv_env.install()  # latest
    assert NEW in uv_env.version()
    assert _record(uv_env)["version"] == NEW
    assert (
        _dist_version(uv_env, "remo-provider-ec2")
        == _manifest_versions(uv_env, f"v{NEW}")["remo-provider-ec2"]
    )

    uv_env.install("--version", OLD)
    assert OLD in uv_env.version()
    rec = _record(uv_env)
    assert rec["version"] == OLD and "ec2" in rec["plugins"], "the recorded plugin set must survive"


# -- US3-6: tampered and partial releases are refused, known-good kept ----------


def test_tampered_wheel_is_refused_and_known_good_kept(uv_env: Tier2, tmp_path: Path) -> None:
    env = _private_releases(uv_env, tmp_path)
    env.install("--version", OLD)
    before = env.record.read_bytes()
    wheel = next((env.releases / f"v{NEW}").glob("remo_cli-*.whl"))
    data = bytearray(wheel.read_bytes())
    data[-1] ^= 0xFF
    wheel.write_bytes(bytes(data))

    r = env.install("--version", NEW, expect=None)
    assert r.returncode != 0
    assert "Checksum mismatch" in r.stderr
    assert OLD in env.version()
    assert env.record.read_bytes() == before


def test_partial_release_without_manifest_is_refused(uv_env: Tier2, tmp_path: Path) -> None:
    env = _private_releases(uv_env, tmp_path)
    env.install("--version", OLD)
    before = env.record.read_bytes()
    (env.releases / f"v{NEW}" / "manifest.json").unlink()

    r = env.install("--version", NEW, expect=None)
    assert r.returncode != 0
    assert OLD in env.version()
    assert env.record.read_bytes() == before


def test_release_missing_a_listed_wheel_is_refused(uv_env: Tier2, tmp_path: Path) -> None:
    env = _private_releases(uv_env, tmp_path)
    env.install("--version", OLD)
    before = env.record.read_bytes()
    next((env.releases / f"v{NEW}").glob("remo_provider_hetzner-*.whl")).unlink()

    r = env.install("--version", NEW, "--with", "hetzner", expect=None)
    assert r.returncode != 0
    assert "Could not download" in r.stderr
    assert OLD in env.version()
    assert env.record.read_bytes() == before


# -- US3-7: a failed install preserves the known-good CLI and record -------------


def test_failed_uv_install_preserves_known_good(uv_env: Tier2) -> None:
    uv_env.install("--version", OLD)
    before = uv_env.record.read_bytes()
    r = uv_env.install(
        "--version", NEW, "--with-pkg", "remo-tier2-no-such-package-xyz==0.0.0", expect=None
    )
    assert r.returncode != 0
    assert OLD in uv_env.version(), "uv must leave the previous tool environment in place"
    assert uv_env.record.read_bytes() == before


# -- pipx ------------------------------------------------------------------------


def test_pipx_core_install_and_plugin(pipx_env: Tier2) -> None:
    pipx_env.install("--version", OLD, "--with", "hetzner")
    assert OLD in pipx_env.version()
    rec = _record(pipx_env)
    assert rec["installer"] == "pipx" and "hetzner" in rec["plugins"]
    assert (
        _dist_version(pipx_env, "remo-provider-hetzner")
        == _manifest_versions(pipx_env, f"v{OLD}")["remo-provider-hetzner"]
    )


def test_failed_pipx_inject_restores_the_recorded_install(pipx_env: Tier2) -> None:
    """#343: pipx cannot roll back `install --force` + `inject`, so install.sh
    snapshots the tool environment first and puts it back when a later step
    fails. The failing run also drops hetzner (pruned before the injects), so
    only a real restore brings back both the old version and the old set."""
    pipx_env.install("--version", OLD, "--with", "hetzner")
    before = pipx_env.record.read_bytes()
    assert "hetzner" in pipx_env.providers().stdout

    r = pipx_env.install(
        "--version",
        NEW,
        "--without",
        "hetzner",
        "--with-pkg",
        "remo-tier2-no-such-package-xyz==0.0.0",
        expect=None,
    )
    assert r.returncode != 0
    assert f"Restored the previous install ({OLD})" in r.stderr, r.stderr
    assert OLD in pipx_env.version()
    assert (
        _dist_version(pipx_env, "remo-provider-hetzner")
        == _manifest_versions(pipx_env, f"v{OLD}")["remo-provider-hetzner"]
    )
    assert "hetzner" in pipx_env.providers().stdout
    assert pipx_env.record.read_bytes() == before
    # The restored environment is still pipx's own: a later run upgrades it.
    pipx_env.install("--version", NEW, "--with", "hetzner")
    assert NEW in pipx_env.version()
