"""Tests for AWS snapshot business-logic (remo_provider_ec2/provider.py snapshot_*)."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from remo_cli.models.snapshot import SnapshotStatus
import remo_provider_ec2.provider as providers_aws


def _instance_describe_response(
    instance_id: str = "i-abc",
    state: str = "running",
    az: str = "us-east-1a",
    volume_id: str = "vol-old",
) -> dict:
    return {
        "Reservations": [
            {
                "Instances": [
                    {
                        "InstanceId": instance_id,
                        "RootDeviceName": "/dev/sda1",
                        "Placement": {"AvailabilityZone": az},
                        "State": {"Name": state},
                        "BlockDeviceMappings": [
                            {
                                "DeviceName": "/dev/sda1",
                                "Ebs": {"VolumeId": volume_id},
                            }
                        ],
                    }
                ]
            }
        ]
    }


def _volume_describe_response(
    volume_id: str = "vol-old",
    size_gib: int = 20,
    state: str = "in-use",
    volume_type: str = "gp3",
) -> dict:
    return {
        "Volumes": [
            {
                "VolumeId": volume_id,
                "Size": size_gib,
                "State": state,
                "VolumeType": volume_type,
            }
        ]
    }


def _snapshot_describe_response(
    snap_id: str = "snap-1",
    snap_name: str = "pre-x",
    state: str = "completed",
    size_gib: int = 20,
    description: str = "",
) -> dict:
    return {
        "Snapshots": [
            {
                "SnapshotId": snap_id,
                "VolumeSize": size_gib,
                "State": state,
                "StartTime": datetime(2026, 5, 24, 10, 15, 30, tzinfo=timezone.utc),
                "Description": description,
                "Tags": [
                    {"Key": "remo", "Value": "true"},
                    {"Key": "remo-snapshot-name", "Value": snap_name},
                    {"Key": "remo-instance", "Value": "dev1"},
                ],
            }
        ]
    }


@pytest.fixture
def ec2(mocker):
    """Stub `_boto3_session(...).client('ec2')` to return a MagicMock and
    `get_aws_region` to be a no-op.

    `get_paginator("describe_instances").paginate(...)` defaults to an empty
    page list (sync tests configure `.paginate.return_value` per-test); no
    test in this module calls it, so the default is a harmless no-op.
    """
    mocker.patch("remo_provider_ec2.provider.get_aws_region", return_value="us-east-1")
    ec2_client = MagicMock()
    ec2_client.get_paginator.return_value.paginate.return_value = []
    session = MagicMock()
    session.client.return_value = ec2_client
    mocker.patch("remo_provider_ec2.provider._boto3_session", return_value=session)
    return ec2_client


# ---------------------------------------------------------------------------
# _list_snapshots_for_volume
# ---------------------------------------------------------------------------


class TestListSnapshotsForVolume:
    def test_maps_pending_status(self, ec2):
        ec2.describe_snapshots.return_value = _snapshot_describe_response(state="pending")
        result = providers_aws._list_snapshots_for_volume(  # noqa: SLF001
            ec2, "vol-old", "dev1"
        )
        assert len(result) == 1
        assert result[0].status is SnapshotStatus.PENDING

    def test_maps_completed_to_available(self, ec2):
        ec2.describe_snapshots.return_value = _snapshot_describe_response(state="completed")
        result = providers_aws._list_snapshots_for_volume(  # noqa: SLF001
            ec2, "vol-old", "dev1"
        )
        assert result[0].status is SnapshotStatus.AVAILABLE
        # Filter scoped to volume-id + remo=true tag
        kwargs = ec2.describe_snapshots.call_args.kwargs
        filters = {f["Name"]: f["Values"] for f in kwargs["Filters"]}
        assert filters["volume-id"] == ["vol-old"]
        assert filters["tag:remo"] == ["true"]
        assert kwargs["OwnerIds"] == ["self"]

    def test_user_facing_name_from_tag(self, ec2):
        ec2.describe_snapshots.return_value = _snapshot_describe_response(snap_name="pre-x")
        result = providers_aws._list_snapshots_for_volume(  # noqa: SLF001
            ec2, "vol-old", "dev1"
        )
        assert result[0].name == "pre-x"


# ---------------------------------------------------------------------------
# snapshot_create
# ---------------------------------------------------------------------------


class TestSnapshotCreate:
    def test_happy_path_async_hint(self, mocker, ec2, capsys):
        mocker.patch(
            "remo_provider_ec2.provider._get_running_instance",
            return_value={"InstanceId": "i-abc"},
        )
        ec2.describe_instances.return_value = _instance_describe_response()
        ec2.describe_volumes.return_value = _volume_describe_response()
        ec2.describe_snapshots.return_value = {"Snapshots": []}
        ec2.create_snapshot.return_value = {"SnapshotId": "snap-new"}

        rc = providers_aws.snapshot_create_legacy(
            instance_name="dev1",
            snap_name="pre-x",
            description="before x",
        )
        assert rc == 0
        out = capsys.readouterr().out
        assert "will take several minutes" in out
        kwargs = ec2.create_snapshot.call_args.kwargs
        assert kwargs["VolumeId"] == "vol-old"
        # Tags include remo + name + instance
        tags = {t["Key"]: t["Value"] for t in kwargs["TagSpecifications"][0]["Tags"]}
        assert tags["remo"] == "true"
        assert tags["remo-snapshot-name"] == "pre-x"
        assert tags["remo-instance"] == "dev1"

    def test_no_running_instance_returns_1(self, mocker, ec2, capsys):
        mocker.patch("remo_provider_ec2.provider._get_running_instance", return_value=None)
        rc = providers_aws.snapshot_create_legacy(instance_name="dev1", snap_name="pre-x")
        assert rc == 1
        ec2.create_snapshot.assert_not_called()
        err = capsys.readouterr().err
        assert "No running AWS EC2 instance" in err

    def test_duplicate_name(self, mocker, ec2, capsys):
        mocker.patch(
            "remo_provider_ec2.provider._get_running_instance",
            return_value={"InstanceId": "i-abc"},
        )
        ec2.describe_instances.return_value = _instance_describe_response()
        ec2.describe_volumes.return_value = _volume_describe_response()
        ec2.describe_snapshots.return_value = _snapshot_describe_response(snap_name="pre-x")
        rc = providers_aws.snapshot_create_legacy(instance_name="dev1", snap_name="pre-x")
        assert rc == 1
        ec2.create_snapshot.assert_not_called()
        err = capsys.readouterr().err
        assert "already exists" in err


# ---------------------------------------------------------------------------
# snapshot_restore
# ---------------------------------------------------------------------------


def _setup_restore_mocks(
    ec2,
    mocker,
    snapshot_state: str = "completed",
    cur_size: int = 20,
    snap_size: int = 20,
):
    """Wire ec2 mocks for a restore. Volume-state probes resolve quickly."""
    ec2.describe_instances.return_value = _instance_describe_response()
    ec2.describe_volumes.return_value = _volume_describe_response(size_gib=cur_size)
    ec2.describe_snapshots.return_value = _snapshot_describe_response(
        state=snapshot_state, size_gib=snap_size
    )

    # First describe_instances after stop_instances should report "stopped";
    # the original describe_instances call returned "running". Use side_effect
    # so the polling helpers see the right states.
    # The functions call describe_instances multiple times; switch to a generator.
    states_after_stop = ["stopping", "stopped"]
    states_after_start = ["pending", "running"]

    def desc_instances(InstanceIds=None, Filters=None):
        # Filters path is the initial lookup
        if Filters:
            return _instance_describe_response()
        # Polling path
        if desc_instances.queue:
            state = desc_instances.queue.pop(0)
            return _instance_describe_response(state=state)
        return _instance_describe_response(state="running")

    desc_instances.queue = states_after_stop + states_after_start
    ec2.describe_instances.side_effect = desc_instances

    vol_states = {
        "vol-old": ["detaching", "available"],
        "vol-new": ["creating", "available", "attaching", "in-use"],
    }

    def desc_volumes(VolumeIds):
        vid = VolumeIds[0]
        if vid in vol_states and vol_states[vid]:
            return {
                "Volumes": [
                    {
                        "VolumeId": vid,
                        "State": vol_states[vid].pop(0),
                        "Size": cur_size,
                        "VolumeType": "gp3",
                    }
                ]
            }
        return _volume_describe_response(volume_id=vid)

    ec2.describe_volumes.side_effect = desc_volumes

    ec2.create_volume.return_value = {"VolumeId": "vol-new"}
    # Speed up polling
    mocker.patch("remo_provider_ec2.provider.time.sleep", return_value=None)


class TestSnapshotRestore:
    def test_pending_snapshot_fails_fast(self, ec2, mocker, capsys):
        _setup_restore_mocks(ec2, mocker, snapshot_state="pending")
        rc = providers_aws.snapshot_restore_legacy(
            instance_name="dev1", snap_name="pre-x", auto_confirm=True
        )
        assert rc == 1
        err = capsys.readouterr().err
        assert "still pending" in err
        ec2.stop_instances.assert_not_called()

    def test_missing_snapshot(self, ec2, mocker, capsys):
        _setup_restore_mocks(ec2, mocker)
        ec2.describe_snapshots.return_value = {"Snapshots": []}
        rc = providers_aws.snapshot_restore_legacy(
            instance_name="dev1", snap_name="ghost", auto_confirm=True
        )
        assert rc == 1
        err = capsys.readouterr().err
        assert "not found" in err

    def test_confirm_decline(self, ec2, mocker):
        _setup_restore_mocks(ec2, mocker)
        mocker.patch("remo_provider_ec2.provider.confirm", return_value=False)
        rc = providers_aws.snapshot_restore_legacy(
            instance_name="dev1", snap_name="pre-x", auto_confirm=False
        )
        assert rc == 1
        ec2.stop_instances.assert_not_called()

    def test_happy_path_volume_swap(self, ec2, mocker, capsys):
        _setup_restore_mocks(ec2, mocker)
        rc = providers_aws.snapshot_restore_legacy(
            instance_name="dev1", snap_name="pre-x", auto_confirm=True
        )
        assert rc == 0
        # Verify the swap sequence happened
        ec2.stop_instances.assert_called_once()
        ec2.detach_volume.assert_called_once_with(VolumeId="vol-old")
        ec2.create_volume.assert_called_once()
        ec2.attach_volume.assert_called_once()
        ec2.start_instances.assert_called_once()
        # Orphan tag applied to old volume (FR-030)
        ec2.create_tags.assert_called_once()
        tag_kwargs = ec2.create_tags.call_args.kwargs
        assert tag_kwargs["Resources"] == ["vol-old"]
        keys = {t["Key"] for t in tag_kwargs["Tags"]}
        assert "remo-restore-orphan" in keys
        out = capsys.readouterr().out
        assert "Restored 'pre-x'" in out
        assert "remo-restore-orphan" in out  # user told how to clean up

    def test_larger_current_volume_resize2fs_hint(self, ec2, mocker, capsys):
        # Snapshot recorded at 20 GiB, current volume already grown to 50 GiB.
        _setup_restore_mocks(ec2, mocker, cur_size=50, snap_size=20)
        rc = providers_aws.snapshot_restore_legacy(
            instance_name="dev1", snap_name="pre-x", auto_confirm=True
        )
        assert rc == 0
        # create_volume sized to the larger of (snap, current) = 50
        cv_kwargs = ec2.create_volume.call_args.kwargs
        assert cv_kwargs["Size"] == 50
        out = capsys.readouterr().out
        assert "resize2fs" in out


# ---------------------------------------------------------------------------
# snapshot_delete
# ---------------------------------------------------------------------------


class TestSnapshotDelete:
    def test_pending_snapshot_fails_fast(self, ec2, mocker, capsys):
        ec2.describe_instances.return_value = _instance_describe_response()
        ec2.describe_volumes.return_value = _volume_describe_response()
        ec2.describe_snapshots.return_value = _snapshot_describe_response(state="pending")
        rc = providers_aws.snapshot_delete_legacy(
            instance_name="dev1", snap_name="pre-x", auto_confirm=True
        )
        assert rc == 1
        ec2.delete_snapshot.assert_not_called()

    def test_missing_snapshot(self, ec2, mocker, capsys):
        ec2.describe_instances.return_value = _instance_describe_response()
        ec2.describe_volumes.return_value = _volume_describe_response()
        ec2.describe_snapshots.return_value = {"Snapshots": []}
        rc = providers_aws.snapshot_delete_legacy(
            instance_name="dev1", snap_name="ghost", auto_confirm=True
        )
        assert rc == 1
        ec2.delete_snapshot.assert_not_called()

    def test_confirm_decline(self, ec2, mocker):
        ec2.describe_instances.return_value = _instance_describe_response()
        ec2.describe_volumes.return_value = _volume_describe_response()
        ec2.describe_snapshots.return_value = _snapshot_describe_response()
        mocker.patch("remo_provider_ec2.provider.confirm", return_value=False)
        rc = providers_aws.snapshot_delete_legacy(
            instance_name="dev1", snap_name="pre-x", auto_confirm=False
        )
        assert rc == 1
        ec2.delete_snapshot.assert_not_called()

    def test_happy_path(self, ec2, mocker, capsys):
        ec2.describe_instances.return_value = _instance_describe_response()
        ec2.describe_volumes.return_value = _volume_describe_response()
        ec2.describe_snapshots.return_value = _snapshot_describe_response(snap_id="snap-1")
        rc = providers_aws.snapshot_delete_legacy(
            instance_name="dev1", snap_name="pre-x", auto_confirm=True
        )
        assert rc == 0
        ec2.delete_snapshot.assert_called_once_with(SnapshotId="snap-1")


# ---------------------------------------------------------------------------
# teardown (Protocol Part A) — provider-destruction only, contracts/lifecycle-
# templates.md; guard/snapshot-cleanup/confirm/registry-removal are covered
# generically by tests/unit/core/test_lifecycle.py.
# ---------------------------------------------------------------------------


class TestTeardown:
    """``teardown()`` is provider-destruction only (R-A3) — guard, snapshot
    pre-cleanup, confirmation, and registry removal now live in
    ``core.lifecycle.run_destroy`` (see tests/unit/core/test_lifecycle.py for
    that generic coverage). These tests cover only what's AWS-specific:
    extra_vars shape, the region fallback, and nonzero-rc handling."""

    def test_builds_expected_extra_vars(self, mocker):
        from remo_cli.models.host import KnownHost

        spy = mocker.patch("remo_provider_ec2.provider.run_playbook", return_value=0)
        entry = KnownHost(type="ec2", name="dev1", host="1.2.3.4", user="remo", region="us-east-1")

        providers_aws.teardown(entry, verbose=True, remove_storage=True)

        spy.assert_called_once_with(
            "aws_teardown.yml",
            [
                "-e",
                "aws_resource_name=dev1",
                "-e",
                "remove_storage=true",
                "-e",
                "aws_region=us-east-1",
            ],
            verbose=True,
            playbook_dir=providers_aws.PLAYBOOK_DIR,
        )

    def test_remove_storage_false_by_default(self, mocker):
        from remo_cli.models.host import KnownHost

        spy = mocker.patch("remo_provider_ec2.provider.run_playbook", return_value=0)
        entry = KnownHost(type="ec2", name="dev1", host="1.2.3.4", user="remo", region="us-east-1")

        providers_aws.teardown(entry)

        spy.assert_called_once_with(
            "aws_teardown.yml",
            [
                "-e",
                "aws_resource_name=dev1",
                "-e",
                "remove_storage=false",
                "-e",
                "aws_region=us-east-1",
            ],
            verbose=False,
            playbook_dir=providers_aws.PLAYBOOK_DIR,
        )

    def test_remove_storage_warns(self, mocker, capsys):
        from remo_cli.models.host import KnownHost

        mocker.patch("remo_provider_ec2.provider.run_playbook", return_value=0)
        entry = KnownHost(type="ec2", name="dev1", host="1.2.3.4", user="remo", region="us-east-1")

        providers_aws.teardown(entry, remove_storage=True)

        # Warnings go to stderr from core 039 on, stdout before; the plugin
        # supports both cores, so either stream counts.
        captured = capsys.readouterr()
        assert "remove-storage will destroy all data" in captured.out + captured.err

    def test_region_falls_back_to_get_aws_region_when_blank(
        self, mocker, tmp_config_dir, monkeypatch
    ):
        from remo_cli.models.host import KnownHost

        monkeypatch.setenv("AWS_REGION", "eu-central-1")
        spy = mocker.patch("remo_provider_ec2.provider.run_playbook", return_value=0)
        entry = KnownHost(type="ec2", name="dev1", host="1.2.3.4", user="remo", region="")

        providers_aws.teardown(entry)

        spy.assert_called_once_with(
            "aws_teardown.yml",
            [
                "-e",
                "aws_resource_name=dev1",
                "-e",
                "remove_storage=false",
                "-e",
                "aws_region=eu-central-1",
            ],
            verbose=False,
            playbook_dir=providers_aws.PLAYBOOK_DIR,
        )

    def test_nonzero_rc_raises_operation_failed_error(self, mocker):
        from remo_cli.core.errors import OperationFailedError
        from remo_cli.models.host import KnownHost

        mocker.patch("remo_provider_ec2.provider.run_playbook", return_value=1)
        entry = KnownHost(type="ec2", name="dev1", host="1.2.3.4", user="remo", region="us-east-1")

        with pytest.raises(OperationFailedError, match="rc=1"):
            providers_aws.teardown(entry)


# ---------------------------------------------------------------------------
# Name lookup skips terminated instances. A terminated instance keeps its Name
# tag and stays visible to describe_instances for about an hour, so a reused
# name used to resolve to the dead instance first (smoke re-run of #324:
# "Could not locate root volume for instance i-<the terminated one>").
# ---------------------------------------------------------------------------


def _terminated_twin_then(live: dict) -> dict:
    """A describe response listing a terminated, volume-less instance with the
    same name BEFORE *live*'s instance, as AWS can."""
    terminated = {
        "InstanceId": "i-dead",
        "RootDeviceName": "/dev/sda1",
        "Placement": {"AvailabilityZone": "us-east-1a"},
        "State": {"Name": "terminated"},
        "BlockDeviceMappings": [],
    }
    return {"Reservations": [{"Instances": [terminated]}, *live["Reservations"]]}


def _describe_by_name_or_id(ec2, live: dict) -> None:
    """Name lookups see the terminated twin first; an id lookup sees only the
    instance it names, as AWS answers them."""

    def describe(InstanceIds=None, Filters=None):
        everything = _terminated_twin_then(live)
        if Filters:
            return everything
        return {
            "Reservations": [
                {"Instances": [i]}
                for r in everything["Reservations"]
                for i in r["Instances"]
                if i["InstanceId"] in InstanceIds
            ]
        }

    ec2.describe_instances.side_effect = describe


class TestNameLookupSkipsTerminatedInstances:
    def test_lookup_asks_aws_for_live_states_only(self, ec2):
        ec2.describe_instances.return_value = _instance_describe_response()
        providers_aws._live_instances_named(ec2, "dev1")
        filters = ec2.describe_instances.call_args.kwargs["Filters"]
        states = next(f["Values"] for f in filters if f["Name"] == "instance-state-name")
        assert set(states) == {"pending", "running", "stopping", "stopped"}

    @pytest.mark.parametrize("dead_state", ["terminated", "shutting-down"])
    def test_lookup_drops_dead_instances_even_if_aws_returns_them(self, ec2, dead_state):
        response = _terminated_twin_then(_instance_describe_response(instance_id="i-live"))
        response["Reservations"][0]["Instances"][0]["State"]["Name"] = dead_state
        ec2.describe_instances.return_value = response
        found = providers_aws._live_instances_named(ec2, "dev1")
        assert [i["InstanceId"] for i in found] == ["i-live"]

    def test_lookup_keeps_a_stopped_instance_for_restore(self, ec2):
        ec2.describe_instances.return_value = _instance_describe_response(
            instance_id="i-stopped", state="stopped"
        )
        found = providers_aws._live_instances_named(ec2, "dev1")
        assert [i["InstanceId"] for i in found] == ["i-stopped"]

    def test_list_uses_the_live_instance(self, ec2):
        _describe_by_name_or_id(
            ec2, _instance_describe_response(instance_id="i-live", volume_id="vol-live")
        )
        ec2.describe_volumes.return_value = _volume_describe_response(volume_id="vol-live")
        ec2.describe_snapshots.return_value = _snapshot_describe_response()
        snaps = providers_aws.snapshot_list_legacy("dev1")
        assert [s.name for s in snaps] == ["pre-x"]
        ec2.describe_volumes.assert_called_with(VolumeIds=["vol-live"])

    def test_delete_uses_the_live_instance(self, ec2):
        _describe_by_name_or_id(
            ec2, _instance_describe_response(instance_id="i-live", volume_id="vol-live")
        )
        ec2.describe_volumes.return_value = _volume_describe_response(volume_id="vol-live")
        ec2.describe_snapshots.return_value = _snapshot_describe_response(snap_id="snap-1")
        rc = providers_aws.snapshot_delete_legacy(
            instance_name="dev1", snap_name="pre-x", auto_confirm=True
        )
        assert rc == 0
        ec2.delete_snapshot.assert_called_once_with(SnapshotId="snap-1")

    def test_restore_swaps_the_live_instances_volume(self, ec2, mocker):
        _setup_restore_mocks(ec2, mocker)
        polling = ec2.describe_instances.side_effect

        def describe(InstanceIds=None, Filters=None):
            if Filters:
                return _terminated_twin_then(_instance_describe_response())
            return polling(InstanceIds=InstanceIds, Filters=Filters)

        ec2.describe_instances.side_effect = describe
        rc = providers_aws.snapshot_restore_legacy(
            instance_name="dev1", snap_name="pre-x", auto_confirm=True
        )
        assert rc == 0
        ec2.stop_instances.assert_called_once_with(InstanceIds=["i-abc"])
        ec2.detach_volume.assert_called_once_with(VolumeId="vol-old")
