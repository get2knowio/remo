"""Structural checks for the deacon role's pin and idempotency (spec 026).

The role installs a pinned deacon release and decides whether to (re)install
by comparing the exact version token it extracts from ``deacon --version``
with ``deacon_version``. These tests pin three facts a version bump could
silently break: the pin is a stable release (no release-candidate suffix),
the extraction regex still yields an exact token for both the stable and the
legacy rc forms, and the download URL renders for both architectures with
the musl suffix the release actually publishes.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from jinja2 import Environment

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLE = REPO_ROOT / "ansible" / "roles" / "deacon"
DEFAULTS = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
TASKS = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text())

STABLE_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


def _task(name: str) -> dict[str, Any]:
    matches = [t for t in TASKS if t.get("name") == name]
    assert len(matches) == 1, f"expected exactly one task named {name!r}"
    return matches[0]


def _regex_from_role() -> str:
    expr = _task("Determine installed deacon version")["ansible.builtin.set_fact"][
        "deacon_installed_version"
    ]
    match = re.search(r"regex_search\('([^']+)'\)", expr)
    assert match, expr
    return match.group(1)


def test_pin_is_a_stable_release() -> None:
    assert STABLE_SEMVER.match(DEFAULTS["deacon_version"]), DEFAULTS["deacon_version"]


def test_version_regex_extracts_exact_tokens() -> None:
    regex = re.compile(_regex_from_role())
    assert regex.search("deacon 0.4.0").group(0) == "0.4.0"
    assert regex.search("deacon 0.2.0-rc.11").group(0) == "0.2.0-rc.11"
    # The equality check must not false-match an rc prefix (the role's own comment).
    assert regex.search("deacon 0.2.0-rc.11").group(0) != "0.2.0-rc.1"


def test_needs_install_is_exact_equality() -> None:
    expr = _task("Determine whether deacon needs installing")["ansible.builtin.set_fact"][
        "deacon_needs_install"
    ]
    assert "deacon_installed_version != deacon_version" in expr
    assert "deacon_current_version.rc | default(1)" in expr


def test_download_url_renders_for_both_architectures() -> None:
    download = next(
        t for t in _task("Install deacon from binary release")["block"]
        if t.get("name") == "Download deacon tarball"
    )
    url_template = download["ansible.builtin.get_url"]["url"]
    env = Environment(autoescape=False)
    for arch in ("x86_64", "aarch64"):
        url = env.from_string(url_template).render(
            deacon_version=DEFAULTS["deacon_version"], deacon_arch=arch
        ).strip()
        assert url == (
            "https://github.com/get2knowio/deacon/releases/download/"
            f"v{DEFAULTS['deacon_version']}/deacon-v{DEFAULTS['deacon_version']}-{arch}-unknown-linux-musl.tar.gz"
        )


def test_registered_accesses_are_defensive() -> None:
    text = (ROLE / "tasks" / "main.yml").read_text()
    for needle in ("deacon_current_version.rc", "deacon_current_version.stdout", "deacon_final_version.stdout"):
        for line in text.splitlines():
            if needle in line:
                assert "default(" in line, line


# ---------------------------------------------------------------------------
# Spec 036 (FR-017, #288): the download/extract staging directory must survive
# a vanished /tmp directory between the download and the extraction.
# ---------------------------------------------------------------------------


def _install_block() -> list[dict[str, Any]]:
    return _task("Install deacon from binary release")["block"]


def _module(task: dict[str, Any]) -> str:
    return next(key for key in task if key.startswith("ansible.builtin."))


def test_no_ansible_tempfile_remains() -> None:
    text = (ROLE / "tasks" / "main.yml").read_text()
    assert "ansible.builtin.tempfile" not in text
    assert "deacon_temp_dir" not in text


#: World-writable (sticky) directories: any local user can pre-create a fixed
#: path in them and keep owning it, then swap what root extracts and installs.
_WORLD_WRITABLE = ("/tmp/", "/var/tmp/", "/dev/shm/", "/run/user/")


def test_staging_dir_is_fixed_reboot_safe_and_versioned() -> None:
    staging = DEFAULTS["deacon_staging_dir"]
    assert staging.startswith("/"), staging
    assert not staging.startswith("/tmp/"), "/tmp does not survive a reboot (#288)"
    assert "{{ deacon_version }}" in staging, staging


def test_staging_dir_is_never_in_a_world_writable_directory() -> None:
    staging = DEFAULTS["deacon_staging_dir"]
    assert not staging.startswith(_WORLD_WRITABLE), staging
    # Its parent must be a root-owned system directory, so no other user can
    # pre-create the fixed path.
    assert staging.rsplit("/", 1)[0] in ("/var/cache", "/var/lib", "/root"), staging


def test_every_staging_ensure_is_root_only() -> None:
    ensures = [
        t["ansible.builtin.file"]
        for t in _install_block()
        if t.get("ansible.builtin.file", {}).get("path") == "{{ deacon_staging_dir }}"
        and t["ansible.builtin.file"].get("state") == "directory"
    ]
    assert len(ensures) >= 2, ensures
    for spec in ensures:
        assert spec.get("owner") == "root", spec
        assert spec.get("mode") == "0700", spec


def test_staging_dir_is_ensured_before_download_and_again_before_extraction() -> None:
    block = _install_block()
    modules = [_module(t) for t in block]
    download = modules.index("ansible.builtin.get_url")
    extract = modules.index("ansible.builtin.unarchive")

    def ensures_staging(task: dict[str, Any]) -> bool:
        spec = task.get("ansible.builtin.file", {})
        return spec.get("path") == "{{ deacon_staging_dir }}" and spec.get("state") == "directory"

    assert any(ensures_staging(t) for t in block[:download]), "no directory before get_url"
    # Re-ensured after the download, with only a checksum re-verify (a no-op
    # when the archive is intact, a re-download when it vanished) in between.
    between = block[download + 1 : extract]
    assert any(ensures_staging(t) for t in between), "directory not re-ensured before unarchive"
    last_ensure = max(i for i, t in enumerate(between) if ensures_staging(t))
    for task in between[last_ensure + 1 :]:
        assert _module(task) == "ansible.builtin.get_url", task
        assert task["ansible.builtin.get_url"]["checksum"].startswith("sha256:"), task


def test_every_download_keeps_the_checksum_pin_and_stages_under_the_fixed_dir() -> None:
    downloads = [t for t in _install_block() if _module(t) == "ansible.builtin.get_url"]
    assert downloads
    for task in downloads:
        spec = task["ansible.builtin.get_url"]
        assert spec["checksum"] == "sha256:{{ deacon_release_checksums[deacon_arch] }}"
        assert spec["dest"] == "{{ deacon_staging_dir }}/deacon.tar.gz"
    extract = next(t for t in _install_block() if _module(t) == "ansible.builtin.unarchive")
    assert extract["ansible.builtin.unarchive"]["src"] == "{{ deacon_staging_dir }}/deacon.tar.gz"
    assert extract["ansible.builtin.unarchive"]["dest"] == "{{ deacon_staging_dir }}"


def test_always_cleanup_removes_the_staging_dir() -> None:
    always = _task("Install deacon from binary release")["always"]
    assert any(
        t.get("ansible.builtin.file", {}).get("path") == "{{ deacon_staging_dir }}"
        and t["ansible.builtin.file"].get("state") == "absent"
        for t in always
    )
