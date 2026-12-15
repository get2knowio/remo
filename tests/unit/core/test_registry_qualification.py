"""Registry safety gaps found by the spec 036 audit (FR-007, FR-008, FR-010, FR-011).

Everything else spec 036 qualifies about the registry (locking, atomic writes,
concurrency, migration, newer-version read, reconcile scopes) already has a
test; specs/036-provider-lifecycle-qualification/evidence.md maps each
guarantee to its test. This module covers only what had none:

- a corrupt or newer-version ``registry.json`` stays byte-identical through a
  failed *mutation*, not just a failed read;
- the documented restore of the migration backup round-trips;
- a serialized entry of every registered type carries no secret-shaped key;
- the same short name in two scopes never crosses in sync's update or removal
  scope.
"""

from __future__ import annotations

import json
import re

import pytest

from remo_cli.core.config import get_registry_backup_path
from remo_cli.core.known_hosts import save_known_host
from remo_cli.core.provider_registry import all_descriptors
from remo_cli.core.reconcile import SyncScope
from remo_cli.core.registry import (
    RegistryNewerVersionError,
    RegistryReadError,
    known_host_to_entry,
    migrate_if_needed,
    mutate_registry,
    read_registry,
)
from remo_cli.models.host import KnownHost
from tests.conftest import legacy_line, write_legacy_registry


@pytest.mark.parametrize(
    ("content", "error"),
    [
        ('{"version": 2, "hosts": [', RegistryReadError),  # truncated mid-write
        ("not json at all\n", RegistryReadError),
        ('{"version": 2, "hosts": {}}\n', RegistryReadError),
        ('{"version": 99, "hosts": []}\n', RegistryNewerVersionError),
    ],
    ids=["truncated", "garbage", "wrong-shape", "newer-version"],
)
def test_unreadable_registry_survives_a_failed_mutation_byte_for_byte(
    tmp_config_dir, content, error
):
    registry_file = tmp_config_dir / "registry.json"
    registry_file.write_text(content)
    before = registry_file.read_bytes()
    called = []

    def mutator(hosts: list[KnownHost]) -> list[KnownHost]:
        called.append(True)
        return [*hosts, KnownHost(type="incus", name="h/c1", host="h", user="remo")]

    with pytest.raises(error):
        mutate_registry(mutator)
    with pytest.raises(error):
        read_registry()

    assert called == []  # the mutator never ran against a guessed state
    assert registry_file.read_bytes() == before
    # No temp file or replacement was left behind by the failed write path.
    assert sorted(p.name for p in tmp_config_dir.iterdir() if p.name != "registry.lock") == [
        "registry.json"
    ]


def test_restoring_the_migration_backup_remigrates_the_same_entries(tmp_config_dir):
    """The documented recovery (docs/providers.md "Registry backup and
    recovery"): move registry.json aside, rename known_hosts.v1.bak back to
    known_hosts, and the next read migrates it again without loss."""
    lines = [
        legacy_line("incus", "h1/c1", "1.1.1.1", "remo", "paul", "direct"),
        legacy_line("proxmox", "p/c2", "2.2.2.2", "remo", "104", "direct", "root"),
        legacy_line("ssh", "nas", "nas.lan", "admin", "2022", "direct"),
    ]
    write_legacy_registry(tmp_config_dir, lines)
    assert migrate_if_needed() is not None
    first = read_registry().hosts
    backup = get_registry_backup_path()
    assert backup.exists()

    (tmp_config_dir / "registry.json").rename(tmp_config_dir / "registry.json.broken")
    backup.rename(tmp_config_dir / "known_hosts")

    assert migrate_if_needed() is not None
    assert sorted(read_registry().hosts, key=lambda h: (h.type, h.name)) == sorted(
        first, key=lambda h: (h.type, h.name)
    )


def test_restoring_a_copied_registry_round_trips(tmp_config_dir):
    """registry.json holds no secrets, so a plain copy is a complete backup."""
    save_known_host(KnownHost(type="incus", name="h1/c1", host="10.0.0.1", user="remo"))
    save_known_host(KnownHost(type="ssh", name="nas", host="nas.lan", user="admin"))
    registry_file = tmp_config_dir / "registry.json"
    saved = registry_file.read_bytes()

    mutate_registry(lambda hosts: [])
    registry_file.write_bytes(saved)

    assert sorted(h.name for h in read_registry().hosts) == ["h1/c1", "nas"]


_SECRET_KEY = re.compile(r"token|secret|password|passwd|private|credential|api_?key", re.I)


def _keys(value: object) -> list[str]:
    if isinstance(value, dict):
        return [k for k, v in value.items() for k in (k, *_keys(v))]
    if isinstance(value, list):
        return [k for item in value for k in _keys(item)]
    return []


@pytest.mark.parametrize("type_name", ["ssh", *(d.type_name for d in all_descriptors())])
def test_no_registered_type_serializes_a_secret_shaped_key(type_name):
    host = KnownHost(
        type=type_name,
        name=f"box-{type_name}",
        host="10.0.0.9",
        user="remo",
        instance_id="i-0abc",
        access_mode="direct",
        region="us-west-2",
    )
    entry = known_host_to_entry(host)

    offending = [k for k in _keys(entry) if _SECRET_KEY.search(k)]
    assert offending == [], json.dumps(entry)


class TestSameNameAcrossScopes:
    """FR-010: a short name shared across hosts or regions never crosses scopes."""

    def test_host_scoped_names_on_two_hosts_never_cross(self):
        a = KnownHost(type="incus", name="nuc/dev1", host="10.0.0.1", user="remo")
        b = KnownHost(type="incus", name="lab/dev1", host="10.0.0.2", user="remo")
        scope = SyncScope(type="incus", host="nuc")

        assert scope.in_update_scope(a) and scope.in_removal_scope(a)
        assert not scope.in_update_scope(b)
        assert not scope.in_removal_scope(b)

    def test_host_prefix_is_not_a_string_prefix_match(self):
        """`nuc` must not claim the entries of a host named `nuc2`."""
        other = KnownHost(type="incus", name="nuc2/dev1", host="10.0.0.3", user="remo")
        assert not SyncScope(type="incus", host="nuc").in_update_scope(other)

    def test_same_name_under_another_provider_type_never_matches(self):
        other = KnownHost(type="proxmox", name="nuc/dev1", host="10.0.0.1", user="remo")
        scope = SyncScope(type="incus", host="nuc")
        assert not scope.in_update_scope(other)
        assert not scope.in_removal_scope(other)

    def test_region_scoped_names_in_two_regions_never_cross(self, ssm_provider):
        type_name = next(d.type_name for d in all_descriptors() if d.region_scoped_sync)
        west = KnownHost(
            type=type_name, name="box", host="1.1.1.1", user="remo", region="us-west-2"
        )
        east = KnownHost(
            type=type_name, name="box", host="2.2.2.2", user="remo", region="us-east-1"
        )
        scope = SyncScope(type=type_name, region="us-west-2")

        assert scope.in_removal_scope(west)
        assert not scope.in_update_scope(east)
        assert not scope.in_removal_scope(east)
