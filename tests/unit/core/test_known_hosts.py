"""Tests for remo.core.known_hosts registry module."""

import pytest

from remo_cli.core.config import get_registry_backup_path
from remo_cli.core.errors import UnknownHostError
from remo_cli.core.known_hosts import (
    clear_known_hosts_by_prefix,
    clear_known_hosts_by_type,
    get_known_hosts,
    no_hosts_message,
    remove_known_host,
    resolve_remo_host_by_name,
    save_known_host,
    upgrade_command_for,
)
from remo_cli.models.host import KnownHost

#: The SSM-routed sample provider these tests use (tests/ssm_provider.py; AWS is a
#: plugin since #258).
pytestmark = pytest.mark.usefixtures("ssm_provider")


# -----------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------


def _read_registry(config_dir) -> str:
    """Read the raw known_hosts file content (legacy-format fixture input)."""
    return (config_dir / "known_hosts").read_text()


def _write_registry(config_dir, content: str) -> None:
    """Write raw legacy-format content to the known_hosts file.

    Used only to seed a legacy fixture as MIGRATION INPUT; ``save_known_host``
    et al. write ``registry.json`` (v2), not this file (FR-015 delegate).
    """
    (config_dir / "known_hosts").write_text(content)


def _make_host(type_="incus", name="myhost/dev", host="10.0.0.1", user="remo", **kwargs):
    """Convenience factory for KnownHost instances.

    Defaults ``access_mode`` to ``"direct"`` since registry v2 validation
    (V6) requires it to be ``"direct"`` or ``"ssm"`` — the legacy implicit-
    empty convention no longer round-trips (data-model.md §3).
    """
    kwargs.setdefault("access_mode", "direct")
    return KnownHost(type=type_, name=name, host=host, user=user, **kwargs)


# -----------------------------------------------------------------------
# save_known_host()
# -----------------------------------------------------------------------


class TestSaveKnownHost:
    """Adding and replacing entries in the registry."""

    def test_creates_file_if_missing(self, tmp_config_dir):
        """Registry file (registry.json, v2) is created if it does not already exist."""
        registry_path = tmp_config_dir / "registry.json"
        assert not registry_path.exists()
        save_known_host(_make_host())
        assert registry_path.exists()
        hosts = get_known_hosts()
        assert len(hosts) == 1
        assert hosts[0].name == "myhost/dev"

    def test_adds_entry(self, tmp_config_dir):
        """A new entry is appended to the registry."""
        save_known_host(_make_host(name="host1/c1"))
        save_known_host(_make_host(name="host2/c2"))
        hosts = get_known_hosts()
        assert len(hosts) == 2
        names = {h.name for h in hosts}
        assert names == {"host1/c1", "host2/c2"}

    def test_replaces_entry_with_same_type_and_name(self, tmp_config_dir):
        """An existing entry with the same (type, name) is replaced."""
        save_known_host(_make_host(host="10.0.0.1"))
        save_known_host(_make_host(host="10.0.0.2"))
        hosts = get_known_hosts()
        assert len(hosts) == 1
        assert hosts[0].host == "10.0.0.2"

    def test_preserves_other_entries(self, tmp_config_dir):
        """Other entries are preserved when one is replaced."""
        save_known_host(_make_host(type_="incus", name="host1/c1", host="10.0.0.1"))
        save_known_host(_make_host(type_="cloudvm", name="web1", host="5.6.7.8"))
        save_known_host(_make_host(type_="incus", name="host1/c1", host="10.0.0.99"))
        hosts = get_known_hosts()
        assert len(hosts) == 2
        incus_hosts = [h for h in hosts if h.type == "incus"]
        aws_hosts = [h for h in hosts if h.type == "cloudvm"]
        assert len(incus_hosts) == 1
        assert incus_hosts[0].host == "10.0.0.99"
        assert len(aws_hosts) == 1
        assert aws_hosts[0].host == "5.6.7.8"

    def test_preserves_unparseable_lines(self, tmp_config_dir):
        """Unparseable legacy lines are never dropped: they survive verbatim in
        the renamed migration backup (known_hosts.v1.bak), not the new
        registry.json (data-model.md §4 rule 4 / §6 S1->S2)."""
        _write_registry(tmp_config_dir, "# comment line\nbadline\nincus:h/c:10.0.0.1:remo\n")
        save_known_host(_make_host(type_="cloudvm", name="web1", host="5.5.5.5"))
        raw = get_registry_backup_path().read_text()
        assert "# comment line" in raw
        assert "badline" in raw
        hosts = get_known_hosts()
        assert len(hosts) == 2

    def test_preserves_empty_lines(self, tmp_config_dir):
        """Empty lines in the legacy file survive verbatim in the migration
        backup (the rename is a byte-for-byte copy of the original file)."""
        _write_registry(tmp_config_dir, "incus:h/c:10.0.0.1:remo\n\n\n")
        save_known_host(_make_host(type_="cloudvm", name="web1", host="5.5.5.5"))
        raw = get_registry_backup_path().read_text()
        # There should still be empty lines present in the backup.
        lines = raw.split("\n")
        empty_lines = [line for line in lines if line.strip() == ""]
        assert len(empty_lines) >= 2


# -----------------------------------------------------------------------
# remove_known_host()
# -----------------------------------------------------------------------


class TestRemoveKnownHost:
    """Removing entries from the registry."""

    def test_removes_matching_entry(self, tmp_config_dir):
        """Removes the entry with matching (type, name)."""
        save_known_host(_make_host(type_="incus", name="host1/c1"))
        save_known_host(_make_host(type_="cloudvm", name="web1"))
        remove_known_host("incus", "host1/c1")
        hosts = get_known_hosts()
        assert len(hosts) == 1
        assert hosts[0].type == "cloudvm"

    def test_no_op_if_not_found(self, tmp_config_dir):
        """Does nothing if no entry matches the given (type, name)."""
        save_known_host(_make_host(type_="incus", name="host1/c1"))
        remove_known_host("incus", "nonexistent")
        hosts = get_known_hosts()
        assert len(hosts) == 1
        assert hosts[0].name == "host1/c1"

    def test_no_op_if_file_does_not_exist(self, tmp_config_dir):
        """Does nothing if the registry file does not exist."""
        kh_path = tmp_config_dir / "known_hosts"
        assert not kh_path.exists()
        # Should not raise.
        remove_known_host("incus", "anything")

    def test_preserves_other_entries(self, tmp_config_dir):
        """Other entries are preserved after removal."""
        save_known_host(_make_host(type_="incus", name="host1/c1"))
        save_known_host(_make_host(type_="incus", name="host1/c2"))
        save_known_host(_make_host(type_="cloudvm", name="web1"))
        remove_known_host("incus", "host1/c1")
        hosts = get_known_hosts()
        assert len(hosts) == 2
        names = {h.name for h in hosts}
        assert names == {"host1/c2", "web1"}


# -----------------------------------------------------------------------
# get_known_hosts()
# -----------------------------------------------------------------------


class TestGetKnownHosts:
    """Retrieving entries from the registry."""

    def test_returns_all_hosts(self, tmp_config_dir):
        """Returns all registered hosts when no filter is applied."""
        save_known_host(_make_host(type_="incus", name="host1/c1"))
        save_known_host(_make_host(type_="ssh", name="web1"))
        save_known_host(_make_host(type_="cloudvm", name="devbox"))
        hosts = get_known_hosts()
        assert len(hosts) == 3

    def test_filters_by_type(self, tmp_config_dir):
        """Returns only hosts matching the specified type."""
        save_known_host(_make_host(type_="incus", name="host1/c1"))
        save_known_host(_make_host(type_="incus", name="host2/c2"))
        save_known_host(_make_host(type_="cloudvm", name="web1"))
        hosts = get_known_hosts(type_filter="incus")
        assert len(hosts) == 2
        assert all(h.type == "incus" for h in hosts)

    def test_returns_empty_list_if_file_missing(self, tmp_config_dir):
        """Returns an empty list when the registry file does not exist."""
        kh_path = tmp_config_dir / "known_hosts"
        assert not kh_path.exists()
        hosts = get_known_hosts()
        assert hosts == []

    def test_skips_empty_lines(self, tmp_config_dir):
        """Empty lines in the file are silently skipped."""
        _write_registry(tmp_config_dir, "\n\nincus:h/c:10.0.0.1:remo\n\n")
        hosts = get_known_hosts()
        assert len(hosts) == 1
        assert hosts[0].name == "h/c"

    def test_skips_unparseable_lines(self, tmp_config_dir):
        """Lines that cannot be parsed are silently skipped."""
        _write_registry(
            tmp_config_dir,
            "# this is a comment\nbad:line\nincus:h/c:10.0.0.1:remo\n",
        )
        hosts = get_known_hosts()
        assert len(hosts) == 1
        assert hosts[0].name == "h/c"

    def test_filter_returns_empty_for_unknown_type(self, tmp_config_dir):
        """Filtering by a type that has no entries returns an empty list."""
        save_known_host(_make_host(type_="incus", name="host1/c1"))
        hosts = get_known_hosts(type_filter="cloudvm")
        assert hosts == []


# -----------------------------------------------------------------------
# clear_known_hosts_by_type()
# -----------------------------------------------------------------------


class TestClearKnownHostsByType:
    """Removing all entries of a given type."""

    def test_removes_all_entries_of_type(self, tmp_config_dir):
        """Removes all entries matching the given type."""
        save_known_host(_make_host(type_="incus", name="host1/c1"))
        save_known_host(_make_host(type_="incus", name="host2/c2"))
        save_known_host(_make_host(type_="cloudvm", name="web1"))
        clear_known_hosts_by_type("incus")
        hosts = get_known_hosts()
        assert len(hosts) == 1
        assert hosts[0].type == "cloudvm"

    def test_preserves_other_types(self, tmp_config_dir):
        """Entries of other types are preserved."""
        save_known_host(_make_host(type_="incus", name="host1/c1"))
        save_known_host(_make_host(type_="ssh", name="web1"))
        save_known_host(_make_host(type_="cloudvm", name="devbox"))
        clear_known_hosts_by_type("incus")
        hosts = get_known_hosts()
        types = {h.type for h in hosts}
        assert types == {"ssh", "cloudvm"}

    def test_no_op_if_file_missing(self, tmp_config_dir):
        """Does nothing if the registry file does not exist."""
        kh_path = tmp_config_dir / "known_hosts"
        assert not kh_path.exists()
        clear_known_hosts_by_type("incus")
        # Should not raise or create the file.
        assert not kh_path.exists()

    def test_no_op_if_type_not_present(self, tmp_config_dir):
        """Does nothing if no entries of the given type exist."""
        save_known_host(_make_host(type_="cloudvm", name="web1"))
        clear_known_hosts_by_type("proxmox")
        hosts = get_known_hosts()
        assert len(hosts) == 1


# -----------------------------------------------------------------------
# clear_known_hosts_by_prefix()
# -----------------------------------------------------------------------


class TestClearKnownHostsByPrefix:
    """Removing entries matching type + name prefix."""

    def test_removes_entries_matching_prefix(self, tmp_config_dir):
        """Removes entries where type matches and name starts with prefix."""
        save_known_host(_make_host(type_="incus", name="myhost/c1"))
        save_known_host(_make_host(type_="incus", name="myhost/c2"))
        save_known_host(_make_host(type_="incus", name="otherhost/c3"))
        clear_known_hosts_by_prefix("incus", "myhost/")
        hosts = get_known_hosts()
        assert len(hosts) == 1
        assert hosts[0].name == "otherhost/c3"

    def test_preserves_other_types(self, tmp_config_dir):
        """Entries of other types are preserved even if name matches prefix."""
        save_known_host(_make_host(type_="incus", name="myhost/c1"))
        save_known_host(_make_host(type_="cloudvm", name="myhost-web"))
        clear_known_hosts_by_prefix("incus", "myhost/")
        hosts = get_known_hosts()
        assert len(hosts) == 1
        assert hosts[0].type == "cloudvm"

    def test_no_op_if_file_missing(self, tmp_config_dir):
        """Does nothing if the registry file does not exist."""
        kh_path = tmp_config_dir / "known_hosts"
        assert not kh_path.exists()
        clear_known_hosts_by_prefix("incus", "myhost/")
        assert not kh_path.exists()

    def test_no_op_if_no_prefix_match(self, tmp_config_dir):
        """Does nothing if no entries match the given prefix."""
        save_known_host(_make_host(type_="incus", name="otherhost/c1"))
        clear_known_hosts_by_prefix("incus", "myhost/")
        hosts = get_known_hosts()
        assert len(hosts) == 1
        assert hosts[0].name == "otherhost/c1"

    def test_preserves_entries_not_matching_prefix(self, tmp_config_dir):
        """Entries of the same type but different prefix are preserved."""
        save_known_host(_make_host(type_="incus", name="myhost/c1"))
        save_known_host(_make_host(type_="incus", name="myhost/c2"))
        save_known_host(_make_host(type_="incus", name="otherhost/c3"))
        save_known_host(_make_host(type_="incus", name="otherhost/c4"))
        clear_known_hosts_by_prefix("incus", "myhost/")
        hosts = get_known_hosts()
        assert len(hosts) == 2
        names = {h.name for h in hosts}
        assert names == {"otherhost/c3", "otherhost/c4"}


# -----------------------------------------------------------------------
# no_hosts_message()
# -----------------------------------------------------------------------


class TestNoHostsMessage:
    """The empty-registry hint names what is installed, not a fixed list."""

    def test_names_every_registered_provider_and_remo_add(self):
        from remo_cli.core.provider_registry import all_descriptors

        message = no_hosts_message()
        assert message.startswith("No remo environments registered.")
        for descriptor in all_descriptors():
            assert f"  remo {descriptor.type_name} create" in message
        assert message.rstrip().endswith("remo add NAME [user@]host[:port]")

    def test_follows_the_registry_not_a_literal(self):
        from remo_cli.core.provider_registry import (
            ConnectionSpec,
            NameFormat,
            ProviderDescriptor,
            temporary_registration,
        )

        madeup = ProviderDescriptor(
            type_name="madeup",
            display_name="Made Up",
            default_instance_name="",
            name_format=NameFormat.FLAT,
            registry_fields=(),
            connection=ConnectionSpec(),
            implementation="remo_cli.providers._nonexistent_madeup_module",
        )
        with temporary_registration(madeup):
            assert "  remo madeup create" in no_hosts_message()


# -----------------------------------------------------------------------
# resolve_remo_host_by_name()
# -----------------------------------------------------------------------


class TestResolveRemoHostByName:
    """Host name resolution across all types."""

    def test_exact_match(self, tmp_config_dir):
        """Finds a host by exact name match."""
        save_known_host(_make_host(type_="cloudvm", name="webserver", host="5.6.7.8"))
        result = resolve_remo_host_by_name("webserver")
        assert result.name == "webserver"
        assert result.type == "cloudvm"

    def test_exact_match_incus_full_name(self, tmp_config_dir):
        """Finds an incus host by full 'host/container' name."""
        save_known_host(_make_host(type_="incus", name="myhost/dev"))
        result = resolve_remo_host_by_name("myhost/dev")
        assert result.name == "myhost/dev"
        assert result.type == "incus"

    def test_incus_short_name_match(self, tmp_config_dir):
        """Finds an incus host by the container part alone (short name)."""
        save_known_host(_make_host(type_="incus", name="myhost/devcontainer"))
        result = resolve_remo_host_by_name("devcontainer")
        assert result.name == "myhost/devcontainer"
        assert result.type == "incus"

    def test_exact_match_takes_priority_over_short_name(self, tmp_config_dir):
        """Exact name match takes priority over incus short-name match."""
        save_known_host(_make_host(type_="cloudvm", name="dev", host="5.5.5.5"))
        save_known_host(_make_host(type_="incus", name="myhost/dev", host="10.0.0.1"))
        result = resolve_remo_host_by_name("dev")
        # The exact match (aws 'dev') should win over the incus short name.
        assert result.type == "cloudvm"
        assert result.name == "dev"

    def test_unknown_host_error_when_not_found_with_available(self, tmp_config_dir):
        """A typed error (not SystemExit, so --json keeps its document) listing the hosts."""
        save_known_host(_make_host(type_="incus", name="myhost/dev"))
        save_known_host(_make_host(type_="cloudvm", name="webserver"))
        with pytest.raises(UnknownHostError) as exc_info:
            resolve_remo_host_by_name("nonexistent")
        error_msg = str(exc_info.value)
        assert "nonexistent" in error_msg
        assert "Available environments" in error_msg
        assert exc_info.value.exit_code == 1
        assert not error_msg.startswith("Error:")  # the CLI boundary adds it

    def test_unknown_host_error_when_registry_empty(self, tmp_config_dir):
        """UnknownHostError with the empty-registry message when no hosts exist."""
        with pytest.raises(UnknownHostError) as exc_info:
            resolve_remo_host_by_name("anything")
        error_msg = str(exc_info.value)
        assert "anything" in error_msg
        assert "registry is empty" in error_msg
        assert "remo add" in error_msg

    def test_unknown_host_message_uses_display_name(self, tmp_config_dir):
        """The error listing uses display_name for readability."""
        save_known_host(_make_host(type_="incus", name="myhost/devcontainer"))
        with pytest.raises(UnknownHostError) as exc_info:
            resolve_remo_host_by_name("nonexistent")
        error_msg = str(exc_info.value)
        # display_name for incus "myhost/devcontainer" is "devcontainer (on myhost)"
        assert "devcontainer (on myhost)" in error_msg

    def test_aws_host_exact_match(self, tmp_config_dir):
        """Finds an AWS host by exact name."""
        save_known_host(
            _make_host(
                type_="cloudvm",
                name="prod-server",
                host="3.14.15.92",
                instance_id="i-abc",
                access_mode="ssm",
                region="us-west-2",
            )
        )
        result = resolve_remo_host_by_name("prod-server")
        assert result.type == "cloudvm"
        assert result.instance_id == "i-abc"

    def test_short_name_only_matches_incus(self, tmp_config_dir):
        """Short-name matching only works for incus type hosts."""
        # An AWS host with a name like "org/machine" won't match "machine" as short name.
        save_known_host(_make_host(type_="cloudvm", name="org/machine", host="1.2.3.4"))
        with pytest.raises(UnknownHostError):
            resolve_remo_host_by_name("machine")


# -----------------------------------------------------------------------
# upgrade_command_for() — the one upgrade-command spelling (#243)
# -----------------------------------------------------------------------


class TestUpgradeCommandFor:
    """shell, resume, the web console and the configure guard share this."""

    def test_added_ssh_host_uses_configure(self):
        host = _make_host(type_="ssh", name="mbp", host="mbp.local")
        assert upgrade_command_for(host) == "remo configure mbp"

    def test_flat_provider_uses_its_upgrade_verb(self):
        host = _make_host(type_="cloudvm", name="web1", host="1.2.3.4")
        assert upgrade_command_for(host) == "remo cloudvm upgrade web1"

    def test_host_scoped_without_host_user_names_the_host(self):
        host = _make_host(type_="incus", name="node1/dev", instance_id="")
        assert upgrade_command_for(host) == "remo incus upgrade dev --host node1"

    def test_host_scoped_with_host_user_spells_the_user_flag(self):
        # Incus keeps host_user in instance_id; the flag comes from the JSON key.
        host = _make_host(type_="incus", name="node1/dev", instance_id="admin")
        assert (
            upgrade_command_for(host)
            == "remo incus upgrade dev --host node1 --host-user admin"
        )

    def test_host_user_attribute_follows_the_descriptor(self):
        # Proxmox keeps host_user in region (instance_id is the vmid), so the
        # attribute is read off registry_fields, not hardcoded.
        host = _make_host(
            type_="proxmox", name="pve/box", instance_id="101", region="ops"
        )
        assert (
            upgrade_command_for(host)
            == "remo proxmox upgrade box --host pve --host-user ops"
        )

    def test_unknown_type_keeps_the_provider_spelling(self):
        host = _make_host(type_="nosuchprovider", name="a/b")
        assert upgrade_command_for(host) == "remo nosuchprovider upgrade a/b"


# -----------------------------------------------------------------------
# local host (spec 029): upgrade command + provider-lifecycle guard
# -----------------------------------------------------------------------


class TestLocalHost:
    def test_upgrade_command_is_local_setup(self):
        host = _make_host(type_="local", name="local", host="localhost")
        assert upgrade_command_for(host) == "remo local setup"

    def test_guard_refuses_a_provider_verb_on_the_local_host(self, tmp_config_dir):
        from remo_cli.core.errors import PreconditionError
        from remo_cli.core.known_hosts import guard_not_local_host

        save_known_host(_make_host(type_="local", name="local", host="localhost"))
        with pytest.raises(PreconditionError, match="remo remove local"):
            guard_not_local_host("local", "incus")

    def test_guard_allows_a_same_name_managed_host(self, tmp_config_dir):
        from remo_cli.core.known_hosts import guard_not_local_host

        save_known_host(_make_host(type_="local", name="dev", host="localhost"))
        save_known_host(_make_host(type_="incus", name="dev", host="1.2.3.4"))
        guard_not_local_host("dev", "incus")

    def test_guard_is_silent_for_unrelated_names(self, tmp_config_dir):
        from remo_cli.core.known_hosts import guard_not_local_host

        guard_not_local_host("nothing", "incus")


class TestLocallyManagedAdvice:
    def test_local_kind_names_local_setup_on_that_machine(self):
        host = _make_host(type_="ssh", name="mac", host="mac.example")
        assert upgrade_command_for(host, host_kind="local") == (
            "remo local setup (run it on that machine)"
        )

    def test_the_local_entry_itself_is_unchanged(self):
        host = _make_host(type_="local", name="local", host="localhost")
        assert upgrade_command_for(host, host_kind="local") == "remo local setup"

    @pytest.mark.parametrize("kind", [None, "remote"])
    def test_other_kinds_are_unchanged(self, kind):
        host = _make_host(type_="ssh", name="mac", host="mac.example")
        assert upgrade_command_for(host, host_kind=kind) == "remo configure mac"
