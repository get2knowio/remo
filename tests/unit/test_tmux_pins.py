"""The pinned digests of remo's tmux build (spec 033, FR-060/FR-061).

Every release the role can install carries a SHA-256 for both architectures,
64 lowercase hex characters, and is named like ``3.8-r1``. The values come
from the published ``SHA256SUMS`` of the ``tmux-build.yml`` run (tasks.md
T054); until the owner supplies them the role carries an explicit placeholder
and THIS TEST FAILS BY DESIGN (plan: "T010 placeholders keep T008 red until
T054"). Verification is never skipped: a placeholder is not a digest.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULTS = yaml.safe_load((REPO_ROOT / "ansible" / "roles" / "tmux" / "defaults" / "main.yml").read_text())

RELEASE = re.compile(r"^[0-9]+\.[0-9]+[a-z]?-r[0-9]+$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
ARCHITECTURES = ("x86_64", "aarch64")


def test_current_release_is_one_of_the_known_releases() -> None:
    assert DEFAULTS["tmux_release"] in DEFAULTS["tmux_releases"]


def test_release_names_have_the_toolfolder_shape() -> None:
    for release in [DEFAULTS["tmux_release"], *DEFAULTS["tmux_releases"]]:
        assert RELEASE.match(release), f"{release!r} does not look like 3.8-r1"


def test_every_release_has_a_real_digest_for_both_architectures() -> None:
    pins = DEFAULTS["tmux_sha256"]
    missing: list[str] = []
    for release in [DEFAULTS["tmux_release"], *DEFAULTS["tmux_releases"]]:
        for arch in ARCHITECTURES:
            digest = (pins.get(release) or {}).get(arch)
            if not isinstance(digest, str) or not SHA256.match(digest):
                missing.append(f"{release}/{arch}")
    assert not missing, (
        "remo's tmux build digests are not set; see specs/033-tmux-terminals/tasks.md T054. "
        f"Missing or not 64 lowercase hex: {', '.join(sorted(set(missing)))}"
    )


def test_no_pin_for_a_release_the_role_does_not_list() -> None:
    assert set(DEFAULTS["tmux_sha256"]) <= set(DEFAULTS["tmux_releases"])


def test_downloads_come_from_this_repositorys_own_releases() -> None:
    assert DEFAULTS["tmux_download_base"] == "https://github.com/get2knowio/remo/releases/download"
