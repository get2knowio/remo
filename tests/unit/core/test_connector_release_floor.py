"""The connector install pin's version floor (spec 037 FR-024, research R11)."""

from __future__ import annotations

import pytest

from remo_cli.core.connector import (
    FIRST_RELEASE_WITH_CONNECTOR_INSTALL_CONTRACT,
    LAST_RELEASE_WITHOUT_CONNECTOR_INSTALL_CONTRACT,
    release_predates_contract,
    release_version_key,
)


def test_floor_is_the_last_release_without_the_contract():
    assert LAST_RELEASE_WITHOUT_CONNECTOR_INSTALL_CONTRACT == "5.0.0rc3"


def test_first_release_with_the_contract_is_just_above_the_floor():
    """The release refusals name (#224) is above the floor, and is the next
    release-candidate number after it (rc-5.0.0rc4, measured)."""
    assert FIRST_RELEASE_WITH_CONNECTOR_INSTALL_CONTRACT == "5.0.0rc4"
    assert release_predates_contract(FIRST_RELEASE_WITH_CONNECTOR_INSTALL_CONTRACT) is False
    assert release_version_key(FIRST_RELEASE_WITH_CONNECTOR_INSTALL_CONTRACT) > release_version_key(
        LAST_RELEASE_WITHOUT_CONNECTOR_INSTALL_CONTRACT
    )


@pytest.mark.parametrize(
    "version", ["4.4.2", "4.4.0rc3", "5.0.0rc1", "5.0.0rc3", "5.0.0.dev9", "5.0.0a1", "5.0.0b7"]
)
def test_releases_at_or_below_the_floor_predate_it(version):
    assert release_predates_contract(version) is True


@pytest.mark.parametrize("version", ["5.0.0", "5.0.0rc4", "5.0.1", "6.0.0", "5.0.1.dev1", "10.0.0"])
def test_newer_releases_do_not(version):
    assert release_predates_contract(version) is False


def test_pep440_ordering_dev_a_b_rc_final():
    ordered = ["5.0.0.dev1", "5.0.0a1", "5.0.0a2", "5.0.0b1", "5.0.0rc1", "5.0.0rc10", "5.0.0", "5.0.1"]
    assert sorted(ordered, key=release_version_key) == ordered


def test_numeric_not_lexical():
    assert release_version_key("5.10.0") > release_version_key("5.9.0")
    assert release_version_key("5.0.0rc10") > release_version_key("5.0.0rc9")


@pytest.mark.parametrize("version", ["", "5", "5.0", "v5.0.0", "5.0.0-rc1", "5.0.0rc", "5.0.0+local", "latest"])
def test_malformed_versions_are_rejected(version):
    with pytest.raises(ValueError, match="exact version"):
        release_version_key(version)
    with pytest.raises(ValueError):
        release_predates_contract(version)
