"""Tests for the adoption payload builder in remo_cli.core.web_adopt (011-web-adopt, T022;
updated for 015-registry-v2 T032/T033: the payload is now v2-shaped).

Covers build_adoption_payload full-mirror semantics (FR-008), SSM host-key
exclusion (FR-012), the empty-registry guard (FR-016), the no-private-key
guarantee (FR-007), and the is_direct_access classification.
"""

import json
from subprocess import CompletedProcess

import pytest

from remo_cli.core.web_adopt import (
    PAYLOAD_VERSION,
    EmptyRegistryError,
    build_adoption_payload,
    is_direct_access,
    workstation_ssm_host_keys,
)
from remo_cli.models.host import KnownHost

# -----------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------

#: v2 hostEntry common fields (registry-file-v2.md) — every entry always
#: carries these; per-type nested fields (e.g. "aws") are additional.
COMMON_FIELDS = ("type", "name", "host", "user", "access")


def _make_host(type_="incus", name="myhost/dev", host="10.0.0.1", user="remo", **kwargs):
    """Convenience factory for KnownHost instances."""
    return KnownHost(type=type_, name=name, host=host, user=user, **kwargs)


def _sample_hosts() -> list[KnownHost]:
    """One host per access flavor, exercising every KnownHost field."""
    return [
        _make_host(type_="incus", name="node1/dev", host="10.0.0.1", user="remo"),
        _make_host(
            type_="aws",
            name="devbox-ssm",
            host="3.14.15.92",
            user="remo",
            instance_id="i-0abc123def",
            access_mode="ssm",
            region="us-west-2",
        ),
        _make_host(
            type_="aws",
            name="devbox-direct",
            host="3.14.15.93",
            user="remo",
            instance_id="i-0fed321cba",
            access_mode="direct",
            region="eu-central-1",
        ),
        _make_host(type_="hetzner", name="web1", host="5.6.7.8", user="remo"),
    ]


HOST_KEY_LINE = "10.0.0.1 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeKeyMaterialForTests"


# -----------------------------------------------------------------------
# Full-mirror semantics (FR-008)
# -----------------------------------------------------------------------


class TestFullMirror:
    """The payload mirrors the complete registry, every field, current version."""

    def test_version_matches_payload_version(self):
        payload = build_adoption_payload(_sample_hosts())
        assert payload["version"] == PAYLOAD_VERSION
        assert payload["version"] == 2

    def test_every_registry_entry_present(self):
        hosts = _sample_hosts()
        payload = build_adoption_payload(hosts)
        assert len(payload["registry"]) == len(hosts)
        assert [e["name"] for e in payload["registry"]] == [h.name for h in hosts]

    def test_common_fields_mirrored_as_v2_hostentry(self):
        hosts = _sample_hosts()
        payload = build_adoption_payload(hosts)
        for host, entry in zip(hosts, payload["registry"]):
            assert set(COMMON_FIELDS) <= set(entry.keys())
            assert entry["type"] == host.type
            assert entry["name"] == host.name
            assert entry["host"] == host.host
            assert entry["user"] == host.user
            assert entry["access"] == (host.access_mode or "direct")

    def test_ssm_entry_fields_mirrored_verbatim(self):
        """SSM entries are excluded from host_keys but fully present in registry."""
        payload = build_adoption_payload(_sample_hosts())
        ssm_entry = next(e for e in payload["registry"] if e["name"] == "devbox-ssm")
        assert ssm_entry == {
            "type": "aws",
            "name": "devbox-ssm",
            "host": "3.14.15.92",
            "user": "remo",
            "access": "ssm",
            "aws": {"instance_id": "i-0abc123def", "region": "us-west-2"},
        }

    def test_host_keys_default_to_empty_dict(self):
        payload = build_adoption_payload(_sample_hosts())
        assert payload["host_keys"] == {}

    def test_payload_has_exactly_the_contract_keys(self):
        payload = build_adoption_payload(_sample_hosts())
        assert set(payload.keys()) == {"version", "registry", "host_keys"}


# -----------------------------------------------------------------------
# host_keys filtering (FR-012 + name scoping)
# -----------------------------------------------------------------------


class TestHostKeysFiltering:
    """host_keys is scoped to direct-access registry names only."""

    def test_direct_access_keys_pass_through(self):
        hosts = _sample_hosts()
        host_keys = {"node1/dev": [HOST_KEY_LINE], "web1": [HOST_KEY_LINE]}
        payload = build_adoption_payload(hosts, host_keys)
        assert payload["host_keys"] == host_keys

    def test_ssm_entry_never_carries_host_keys_even_if_passed(self):
        """Defensive filter: an SSM mapping in the input is silently dropped."""
        hosts = _sample_hosts()
        host_keys = {
            "node1/dev": [HOST_KEY_LINE],
            "devbox-ssm": [HOST_KEY_LINE],  # must be filtered out (FR-012)
        }
        payload = build_adoption_payload(hosts, host_keys)
        assert "devbox-ssm" not in payload["host_keys"]
        assert payload["host_keys"] == {"node1/dev": [HOST_KEY_LINE]}
        # ...but the SSM entry itself is still mirrored in the registry.
        assert any(e["name"] == "devbox-ssm" for e in payload["registry"])

    @pytest.mark.parametrize("revoked", [False, True])
    def test_ssm_payload_uses_workstation_pins_by_instance_id(self, monkeypatch, tmp_path, revoked):
        store = tmp_path / "known_hosts"
        store.touch()
        identity = "i-0abc123def"
        line = f"{identity} " + HOST_KEY_LINE.split(maxsplit=1)[1]

        def lookup(argv, **kwargs):
            assert argv == ["ssh-keygen", "-F", identity, "-f", str(store)]
            lines = f"{line}\n@revoked {line}\n" if revoked else line
            return CompletedProcess(argv, 0, stdout=lines)

        monkeypatch.setattr("remo_cli.core.web_adopt.subprocess.run", lookup)
        hosts = _sample_hosts()
        pins = workstation_ssm_host_keys(hosts, known_hosts_file=store)
        payload = build_adoption_payload(hosts, ssm_host_keys=pins)
        assert payload["ssm_host_keys"] == {identity: [] if revoked else [line]}
        assert not payload["host_keys"]

    def test_keys_for_names_absent_from_registry_are_dropped(self):
        hosts = _sample_hosts()
        host_keys = {"ghost-host": [HOST_KEY_LINE], "web1": [HOST_KEY_LINE]}
        payload = build_adoption_payload(hosts, host_keys)
        assert "ghost-host" not in payload["host_keys"]
        assert payload["host_keys"] == {"web1": [HOST_KEY_LINE]}

    def test_empty_key_lists_are_dropped(self):
        hosts = _sample_hosts()
        payload = build_adoption_payload(hosts, {"web1": []})
        assert payload["host_keys"] == {}

    def test_aws_direct_access_entry_may_carry_host_keys(self):
        hosts = _sample_hosts()
        payload = build_adoption_payload(hosts, {"devbox-direct": [HOST_KEY_LINE]})
        assert payload["host_keys"] == {"devbox-direct": [HOST_KEY_LINE]}


# -----------------------------------------------------------------------
# Empty-registry guard (FR-016)
# -----------------------------------------------------------------------


class TestEmptyRegistryGuard:
    def test_empty_registry_raises(self, tmp_config_dir):
        with pytest.raises(EmptyRegistryError):
            build_adoption_payload([])

    def test_empty_registry_error_mentions_allow_empty(self, tmp_config_dir):
        with pytest.raises(EmptyRegistryError, match="--allow-empty"):
            build_adoption_payload([])

    def test_allow_empty_permits_empty_mirror(self, tmp_config_dir):
        payload = build_adoption_payload([], allow_empty=True)
        assert payload == {"version": PAYLOAD_VERSION, "registry": [], "host_keys": {}}

    def test_non_empty_registry_ignores_allow_empty_flag(self):
        hosts = _sample_hosts()
        payload = build_adoption_payload(hosts, allow_empty=True)
        assert len(payload["registry"]) == len(hosts)


# -----------------------------------------------------------------------
# FR-007: no private-key material ever leaves the workstation payload
# -----------------------------------------------------------------------


class TestNoPrivateKeyMaterial:
    """The serialized payload carries only registry metadata + public host-key lines."""

    SECRET_BODY = "b3BlbnNzaFNFQ1JFVGtleWJvZHlmb3J0ZXN0c29ubHk"

    @pytest.fixture
    def identity_dir(self, tmp_config_dir):
        """Plant a fixture private key in the test REMO_HOME web-identity area."""
        identity = tmp_config_dir / "web-identity"
        identity.mkdir()
        (identity / "id_ed25519").write_text(
            "-----BEGIN OPENSSH PRIVATE KEY-----\n"
            f"{self.SECRET_BODY}\n"
            "-----END OPENSSH PRIVATE KEY-----\n"
        )
        (identity / "id_ed25519.pub").write_text(
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIPublicOnlyKey remo-web@deploy-1\n"
        )
        return identity

    def test_serialized_payload_contains_no_private_key(self, identity_dir):
        hosts = _sample_hosts()
        host_keys = {"node1/dev": [HOST_KEY_LINE], "web1": [HOST_KEY_LINE]}
        serialized = json.dumps(build_adoption_payload(hosts, host_keys))

        assert "PRIVATE KEY" not in serialized
        assert self.SECRET_BODY not in serialized
        private_key_text = (identity_dir / "id_ed25519").read_text()
        for line in private_key_text.splitlines():
            assert line not in serialized

    def test_payload_carries_nothing_beyond_registry_and_provided_keys(self, identity_dir):
        hosts = _sample_hosts()
        host_keys = {"web1": [HOST_KEY_LINE]}
        payload = build_adoption_payload(hosts, host_keys)

        assert set(payload.keys()) == {"version", "registry", "host_keys"}
        for entry in payload["registry"]:
            assert set(COMMON_FIELDS) <= set(entry.keys())
        assert payload["host_keys"] == {"web1": [HOST_KEY_LINE]}
        # Every host-key line in the payload is one the caller provided.
        for lines in payload["host_keys"].values():
            for line in lines:
                assert line in host_keys["web1"]


# -----------------------------------------------------------------------
# is_direct_access classification
# -----------------------------------------------------------------------


class TestIsDirectAccess:
    def test_plain_host_no_optional_fields_is_direct(self):
        assert is_direct_access(_make_host()) is True

    def test_explicit_direct_mode_with_instance_id_is_direct(self):
        host = _make_host(
            type_="aws", name="devbox", instance_id="i-0abc", access_mode="direct"
        )
        assert is_direct_access(host) is True

    def test_ssm_mode_is_not_direct(self):
        host = _make_host(type_="aws", name="devbox", instance_id="i-0abc", access_mode="ssm")
        assert is_direct_access(host) is False

    def test_instance_id_with_default_empty_mode_classifies_as_direct(self):
        """Registry v2: access is always explicit ("direct"/"ssm") on any
        accessor-sourced KnownHost; an empty access_mode (the dataclass
        default) means "direct" — the old implicit-empty-means-ssm legacy
        quirk is resolved at the accessor boundary (core/registry.py), not
        inferred here anymore."""
        host = _make_host(type_="aws", name="devbox", instance_id="i-0abc", access_mode="")
        assert is_direct_access(host) is True
