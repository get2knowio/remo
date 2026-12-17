"""Tests for providers/added.py update-in-place + remove() (feature 014, US2).

Covers FR-007 (in-place update, no duplicate), FR-008 (local-only remove, no
network — SC-004), and FR-009 (remove refuses provider-managed hosts).
"""

from __future__ import annotations

import pytest

from remo_cli.models.host import KnownHost
from remo_cli.providers import added


def _ssh(name: str = "box", host: str = "1.2.3.4", port: str = "22") -> KnownHost:
    return KnownHost(
        type="ssh",
        name=name,
        host=host,
        user="remo",
        instance_id=port,
        access_mode="direct",
    )


# ---------------------------------------------------------------------------
# add() — in-place update (FR-007 / SC-003)
# ---------------------------------------------------------------------------


class TestUpdateInPlace:
    def test_reregister_updates_with_yes(self, mocker) -> None:
        mocker.patch(
            "remo_cli.providers.added.get_known_hosts", return_value=[_ssh()]
        )
        save = mocker.patch("remo_cli.providers.added.save_known_host")
        mocker.patch("remo_cli.providers.added.print_success")
        mocker.patch("remo_cli.providers.added.print_info")

        rc = added.add(name="box", target="dev@9.9.9.9:2222", assume_yes=True)

        assert rc == 0
        # save_known_host replaces the (type, name) line -> no duplicate.
        save.assert_called_once()
        entry = save.call_args.args[0]
        assert entry.host == "9.9.9.9" and entry.instance_id == "2222"

    def test_update_confirmed_interactively(self, mocker) -> None:
        mocker.patch(
            "remo_cli.providers.added.get_known_hosts", return_value=[_ssh()]
        )
        save = mocker.patch("remo_cli.providers.added.save_known_host")
        mocker.patch("remo_cli.providers.added.confirm", return_value=True)
        mocker.patch("remo_cli.providers.added.print_success")
        mocker.patch("remo_cli.providers.added.print_info")

        rc = added.add(name="box", target="dev@9.9.9.9")
        assert rc == 0
        save.assert_called_once()

    def test_update_declined_no_write(self, mocker) -> None:
        mocker.patch(
            "remo_cli.providers.added.get_known_hosts", return_value=[_ssh()]
        )
        save = mocker.patch("remo_cli.providers.added.save_known_host")
        mocker.patch("remo_cli.providers.added.confirm", return_value=False)
        mocker.patch("remo_cli.providers.added.print_info")

        rc = added.add(name="box", target="dev@9.9.9.9")
        assert rc == 3  # declined (docs/automation.md exit codes)
        save.assert_not_called()


# ---------------------------------------------------------------------------
# remove() (FR-008 / FR-009 / SC-004)
# ---------------------------------------------------------------------------


class TestRemove:
    def test_remove_ssh_host_makes_no_network_call(self, mocker) -> None:
        mocker.patch(
            "remo_cli.providers.added.get_known_hosts", return_value=[_ssh()]
        )
        rm = mocker.patch("remo_cli.providers.added.remove_known_host")
        run = mocker.patch("remo_cli.providers.added.subprocess.run")
        mocker.patch("remo_cli.providers.added.print_success")

        rc = added.remove(name="box", assume_yes=True)

        assert rc == 0
        rm.assert_called_once_with("ssh", "box")
        run.assert_not_called()  # SC-004: no SSH/network call

    def test_remove_declined_no_delete(self, mocker) -> None:
        mocker.patch(
            "remo_cli.providers.added.get_known_hosts", return_value=[_ssh()]
        )
        rm = mocker.patch("remo_cli.providers.added.remove_known_host")
        mocker.patch("remo_cli.providers.added.confirm", return_value=False)
        mocker.patch("remo_cli.providers.added.print_info")

        rc = added.remove(name="box", assume_yes=False)
        assert rc == 3  # declined (docs/automation.md exit codes)
        rm.assert_not_called()

    def test_remove_refuses_provider_host(self, mocker) -> None:
        existing = KnownHost(type="aws", name="box", host="3.4.5.6", user="remo")
        mocker.patch(
            "remo_cli.providers.added.get_known_hosts", return_value=[existing]
        )
        rm = mocker.patch("remo_cli.providers.added.remove_known_host")
        err = mocker.patch("remo_cli.providers.added.print_error")

        rc = added.remove(name="box", assume_yes=True)

        assert rc == 1
        rm.assert_not_called()
        assert "aws" in " ".join(str(c.args[0]) for c in err.call_args_list)

    def test_remove_not_found(self, mocker) -> None:
        mocker.patch("remo_cli.providers.added.get_known_hosts", return_value=[])
        rm = mocker.patch("remo_cli.providers.added.remove_known_host")
        mocker.patch("remo_cli.providers.added.print_error")

        rc = added.remove(name="ghost", assume_yes=True)
        assert rc == 1
        rm.assert_not_called()


class TestRemoveForget:
    """Spec 036 FR-004 (contracts/destroy-and-forget.md): `remo remove NAME
    --forget` drops a provider-managed entry from the local registry only."""

    def _provider_entry(self, type_: str = "incus", name: str = "nuc/dev1") -> KnownHost:
        return KnownHost(type=type_, name=name, host="10.0.0.5", user="remo")

    def test_refusal_without_forget_names_the_flag(self, tmp_config_dir, capsys) -> None:
        from remo_cli.core.known_hosts import get_known_hosts, save_known_host

        save_known_host(self._provider_entry())
        rc = added.remove(name="nuc/dev1", assume_yes=True)

        assert rc == 1
        assert len(get_known_hosts(type_filter="incus")) == 1
        assert "remo remove nuc/dev1 --forget" in capsys.readouterr().err

    def test_forget_with_yes_removes_only_that_entry_and_imports_no_provider(
        self, tmp_config_dir, mocker
    ) -> None:
        from remo_cli.core.known_hosts import get_known_hosts, save_known_host

        save_known_host(self._provider_entry())
        save_known_host(self._provider_entry(name="nuc/dev2"))
        get_provider = mocker.patch("remo_cli.core.provider_registry.get_provider")
        run = mocker.patch("remo_cli.providers.added.subprocess.run")

        rc = added.remove(name="nuc/dev1", assume_yes=True, forget=True)

        assert rc == 0
        assert [h.name for h in get_known_hosts(type_filter="incus")] == ["nuc/dev2"]
        get_provider.assert_not_called()
        run.assert_not_called()

    def test_forget_prompt_warns_and_decline_writes_nothing(self, tmp_config_dir, mocker) -> None:
        from remo_cli.core.known_hosts import get_known_hosts, save_known_host

        save_known_host(self._provider_entry())
        confirm = mocker.patch("remo_cli.providers.added.confirm", return_value=False)

        rc = added.remove(name="nuc/dev1", forget=True)

        assert rc == 3  # declined (docs/automation.md exit codes)
        assert len(get_known_hosts(type_filter="incus")) == 1
        prompt = confirm.call_args.args[0]
        assert "local registry only" in prompt
        assert "will not contact incus" in prompt
        assert "keeps running (and billing)" in prompt
        assert "remo incus sync --all" in prompt
        assert confirm.call_args.kwargs["default"] is False

    def test_forget_confirmed_removes(self, tmp_config_dir, mocker) -> None:
        from remo_cli.core.known_hosts import get_known_hosts, save_known_host

        save_known_host(self._provider_entry())
        mocker.patch("remo_cli.providers.added.confirm", return_value=True)

        assert added.remove(name="nuc/dev1", forget=True) == 0
        assert get_known_hosts(type_filter="incus") == []

    def test_forget_refuses_a_name_shared_by_two_provider_types(self, mocker) -> None:
        a = KnownHost(type="ec2", name="box", host="1.1.1.1", user="remo")
        b = KnownHost(type="hetzner", name="box", host="2.2.2.2", user="remo")
        mocker.patch("remo_cli.providers.added.get_known_hosts", return_value=[a, b])
        rm = mocker.patch("remo_cli.providers.added.remove_known_host")
        err = mocker.patch("remo_cli.providers.added.print_error")

        rc = added.remove(name="box", assume_yes=True, forget=True)

        assert rc == 1
        rm.assert_not_called()
        assert "ec2, hetzner" in err.call_args.args[0]

    @pytest.mark.parametrize("provider_first", [True, False])
    def test_forget_refuses_a_name_shared_by_an_added_host_and_a_provider(
        self, mocker, provider_first: bool
    ) -> None:
        """Which entry --forget drops must never depend on registry order
        (FR-010): an added host and a provider entry named alike is ambiguous."""
        provider = KnownHost(type="ec2", name="box", host="1.1.1.1", user="remo")
        hosts = [provider, _ssh()] if provider_first else [_ssh(), provider]
        mocker.patch("remo_cli.providers.added.get_known_hosts", return_value=hosts)
        rm = mocker.patch("remo_cli.providers.added.remove_known_host")
        err = mocker.patch("remo_cli.providers.added.print_error")

        rc = added.remove(name="box", assume_yes=True, forget=True)

        assert rc == 1
        rm.assert_not_called()
        assert "ec2, ssh" in err.call_args.args[0]

    def test_forget_on_an_added_ssh_host_behaves_as_today(self, mocker) -> None:
        mocker.patch("remo_cli.providers.added.get_known_hosts", return_value=[_ssh()])
        rm = mocker.patch("remo_cli.providers.added.remove_known_host")
        mocker.patch("remo_cli.providers.added.print_success")

        assert added.remove(name="box", assume_yes=True, forget=True) == 0
        rm.assert_called_once_with("ssh", "box")

    def test_forget_unknown_name_is_not_found(self, mocker) -> None:
        mocker.patch("remo_cli.providers.added.get_known_hosts", return_value=[])
        rm = mocker.patch("remo_cli.providers.added.remove_known_host")
        mocker.patch("remo_cli.providers.added.print_error")

        assert added.remove(name="ghost", assume_yes=True, forget=True) == 1
        rm.assert_not_called()


# ---------------------------------------------------------------------------
# remove() of the local host (spec 029) — deregisters, never provider-refused
# ---------------------------------------------------------------------------


class TestRemoveLocalHost:
    def _local(self) -> KnownHost:
        return KnownHost(type="local", name="local", host="localhost", user="paul")

    def test_deregisters_after_confirmation(self, mocker, capsys) -> None:
        mocker.patch("remo_cli.providers.added.get_known_hosts", return_value=[self._local()])
        mocker.patch("remo_cli.providers.added.confirm", return_value=True)
        drop = mocker.patch("remo_cli.providers.added.remove_known_host")

        assert added.remove(name="local") == 0

        drop.assert_called_once_with("local", "local")
        out = capsys.readouterr().out
        assert "remo local setup" in out and "left in place" in out

    def test_yes_skips_the_prompt(self, mocker) -> None:
        mocker.patch("remo_cli.providers.added.get_known_hosts", return_value=[self._local()])
        ask = mocker.patch("remo_cli.providers.added.confirm")
        mocker.patch("remo_cli.providers.added.remove_known_host")
        assert added.remove(name="local", assume_yes=True) == 0
        ask.assert_not_called()

    def test_declining_changes_nothing(self, mocker) -> None:
        mocker.patch("remo_cli.providers.added.get_known_hosts", return_value=[self._local()])
        mocker.patch("remo_cli.providers.added.confirm", return_value=False)
        drop = mocker.patch("remo_cli.providers.added.remove_known_host")
        assert added.remove(name="local") == 3  # declined
        drop.assert_not_called()
