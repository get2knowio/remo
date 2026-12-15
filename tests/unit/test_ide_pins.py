"""The pinned editor artifacts (spec 032, FR-060; contracts/ide-artifacts.md).

Every pin is either a SHA-256 (64 lowercase hex) or the role's explicit
placeholder, and while any placeholder remains NO play and no role includes
the ``ide`` role: the placeholder is refused by the role itself, and this
test keeps slice 2 from wiring the role in before tasks.md T040 commits real
digests. Verification is never skipped.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = REPO_ROOT / "ansible"
DEFAULTS = yaml.safe_load((ANSIBLE / "roles" / "ide" / "defaults" / "main.yml").read_text())

SHA256 = re.compile(r"^[0-9a-f]{64}$")
VERSION = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
ARCHITECTURES = ("x86_64", "aarch64")
ARTIFACTS = {"code-server": "ide_code_server_version", "caddy": "ide_caddy_version"}


def _pins() -> Iterator[tuple[str, str, str, Any]]:
    for artifact, version_var in ARTIFACTS.items():
        version = DEFAULTS[version_var]
        for arch in ARCHITECTURES:
            value = ((DEFAULTS["ide_sha256"].get(artifact) or {}).get(version) or {}).get(arch)
            yield artifact, version, arch, value


def test_versions_have_the_release_shape() -> None:
    for var in ARTIFACTS.values():
        assert VERSION.match(DEFAULTS[var]), DEFAULTS[var]


def test_the_placeholder_is_not_a_digest() -> None:
    assert not SHA256.match(DEFAULTS["ide_digest_placeholder"])


def test_every_pin_is_a_digest_or_the_placeholder() -> None:
    for artifact, version, arch, value in _pins():
        assert isinstance(value, str), f"{artifact} {version} {arch}: no pin"
        assert SHA256.match(value) or value == DEFAULTS["ide_digest_placeholder"], (
            f"{artifact} {version} {arch}: {value!r} is neither a SHA-256 nor the placeholder"
        )


def test_no_pins_for_versions_the_role_does_not_install() -> None:
    for artifact, version_var in ARTIFACTS.items():
        assert set(DEFAULTS["ide_sha256"][artifact]) == {DEFAULTS[version_var]}
    assert set(DEFAULTS["ide_sha256"]) == set(ARTIFACTS)


def test_downloads_come_from_the_upstream_projects_releases() -> None:
    assert (
        DEFAULTS["ide_code_server_download_base"]
        == "https://github.com/coder/code-server/releases/download"
    )
    assert (
        DEFAULTS["ide_caddy_download_base"]
        == "https://github.com/caddyserver/caddy/releases/download"
    )


def _role_names(node: Any) -> Iterator[str]:
    """Every role a play, a task list or a role's meta names."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("roles", "dependencies") and isinstance(value, list):
                for entry in value:
                    if isinstance(entry, str):
                        yield entry
                    elif isinstance(entry, dict):
                        name = entry.get("role") or entry.get("name")
                        if isinstance(name, str):
                            yield name
            elif key.split(".")[-1] in ("include_role", "import_role") and isinstance(value, dict):
                name = value.get("name")
                if isinstance(name, str):
                    yield name
            yield from _role_names(value)
    elif isinstance(node, list):
        for item in node:
            yield from _role_names(item)


def _includers() -> list[str]:
    found = []
    for path in sorted(ANSIBLE.rglob("*.yml")):
        if "roles/ide/" in path.as_posix():
            continue
        # A file this cannot read could include the role unseen: fail, never skip.
        data = yaml.safe_load(path.read_text())
        for name in _role_names(data):
            if name.split("/")[-1].split(".")[-1] == "ide":
                found.append(str(path.relative_to(REPO_ROOT)))
    return found


def test_the_role_finder_sees_every_way_of_including_a_role() -> None:
    samples = [
        [{"hosts": "all", "roles": ["ide"]}],
        [{"hosts": "all", "roles": [{"role": "ide"}]}],
        [{"name": "x", "ansible.builtin.include_role": {"name": "ide"}}],
        [{"name": "x", "import_role": {"name": "ide"}}],
        {"dependencies": [{"role": "ide"}]},
        [{"block": [{"include_role": {"name": "ide"}}]}],
    ]
    for sample in samples:
        assert "ide" in list(_role_names(sample)), sample


def test_no_play_includes_the_role_while_a_placeholder_remains() -> None:
    placeholders = [
        f"{artifact} {version} {arch}"
        for artifact, version, arch, value in _pins()
        if value == DEFAULTS["ide_digest_placeholder"]
    ]
    if placeholders:
        assert _includers() == [], (
            "The ide role is included while its digests are placeholders "
            f"({', '.join(placeholders)}); commit real SHA-256 pins first "
            "(specs/032-browser-session/tasks.md T040)."
        )
