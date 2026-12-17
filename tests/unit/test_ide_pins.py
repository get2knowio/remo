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


# ---- T040 (slice 2): the committed pins and where the role is included -----

COMMITTED = {
    ("code-server", "x86_64"): "d3f85e164e984c41c763fe15583a3c12644849fa353f10a04c48e96a5a4ff210",
    ("code-server", "aarch64"): "be3c30e6e4269081324c52347035f1cb50a9f2f7ff22ede7fe5a20a9a8894b59",
    ("caddy", "x86_64"): "5b8cb7faf8726a2028ad96a66e54e6e81e8f361bc6175e5d22bbd997cc5177fb",
    ("caddy", "aarch64"): "5e377cff994fc9362a6fcf695c53f226cfca3a3ef85bd3a3687cf252d6310165",
}


def test_every_shipped_pin_is_a_real_digest_not_the_placeholder() -> None:
    seen = set()
    for artifact, version, arch, value in _pins():
        assert isinstance(value, str) and SHA256.match(value), f"{artifact} {version} {arch}"
        assert value != DEFAULTS["ide_digest_placeholder"]
        seen.add((artifact, arch))
    assert seen == set(COMMITTED)


def test_the_committed_pins_are_the_recorded_ones() -> None:
    """The four digests tasks.md T040 records. A change here is a deliberate
    version bump (new version, new digests, new evidence), never an edit."""
    assert DEFAULTS["ide_code_server_version"] == "4.150.0"
    assert DEFAULTS["ide_caddy_version"] == "2.11.9"
    for artifact, version, arch, value in _pins():
        assert value == COMMITTED[(artifact, arch)], f"{artifact} {version} {arch}"


def test_the_role_is_included_by_exactly_the_plays_and_task_lists_that_install_hosts() -> None:
    assert sorted(_includers()) == [
        "ansible/local_setup.yml",
        "ansible/roles/user_setup/tasks/main.yml",
        "ansible/tasks/configure_dev_tools.yml",
    ]


def test_every_inclusion_is_behind_a_toggle() -> None:
    """`--skip ide` / `--only ide` must work: each include carries `configure_ide`."""
    for relative in (
        "ansible/local_setup.yml",
        "ansible/tasks/configure_dev_tools.yml",
        "ansible/roles/user_setup/tasks/main.yml",
    ):
        text = (REPO_ROOT / relative).read_text()
        block = text[text.index("name: ide") - 200 : text.index("name: ide") + 300]
        assert "configure_ide" in block, relative
