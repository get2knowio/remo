"""Root-volume lookup retry (spec 036, FR-018, #288).

EC2 can describe a live instance before its root block-device mapping is
attached. The lookup re-describes a *live* instance with backoff instead of
failing on the first empty mapping, fails at once for a dead instance, and on
exhaustion names the instance and its state.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

import remo_provider_ec2.provider as providers_aws
from remo_cli.core.errors import OperationFailedError
from remo_cli.models.host import KnownHost


def _describe(state: str = "running", *, mapped: bool) -> dict:
    mappings = [{"DeviceName": "/dev/sda1", "Ebs": {"VolumeId": "vol-root"}}] if mapped else []
    return {
        "Reservations": [
            {
                "Instances": [
                    {
                        "InstanceId": "i-abc",
                        "RootDeviceName": "/dev/sda1",
                        "Placement": {"AvailabilityZone": "us-east-1a"},
                        "State": {"Name": state},
                        "BlockDeviceMappings": mappings,
                    }
                ]
            }
        ]
    }


def _client(responses: list[dict]) -> MagicMock:
    ec2 = MagicMock()
    ec2.describe_instances.side_effect = responses
    ec2.describe_volumes.return_value = {
        "Volumes": [{"VolumeId": "vol-root", "Size": 30, "VolumeType": "gp3"}]
    }
    return ec2


class TestRootVolumeRetry:
    def test_found_on_first_describe_never_sleeps(self):
        sleeps: list[float] = []
        ec2 = _client([_describe(mapped=True)])
        info = providers_aws._get_root_volume_info(ec2, "i-abc", sleep=sleeps.append)
        assert info == ("vol-root", 30, "us-east-1a", "/dev/sda1", "gp3")
        assert sleeps == []

    @pytest.mark.parametrize("state", ["pending", "running", "stopping", "stopped"])
    def test_live_instance_without_mapping_is_re_described(self, state):
        sleeps: list[float] = []
        ec2 = _client([_describe(state, mapped=False)] * 3 + [_describe(state, mapped=True)])
        volume_id, *_ = providers_aws._get_root_volume_info(ec2, "i-abc", sleep=sleeps.append)
        assert volume_id == "vol-root"
        assert sleeps == [1, 2, 4]
        assert ec2.describe_instances.call_count == 4

    def test_exhausted_budget_names_the_instance_and_state(self):
        sleeps: list[float] = []
        ec2 = _client([_describe("running", mapped=False)] * 6)
        with pytest.raises(RuntimeError) as excinfo:
            providers_aws._get_root_volume_info(ec2, "i-abc", sleep=sleeps.append)
        message = str(excinfo.value)
        assert "i-abc" in message
        assert "state: running" in message
        assert "6 attempts" in message
        assert sleeps == [1, 2, 4, 8, 8]
        assert ec2.describe_instances.call_count == 6
        ec2.describe_volumes.assert_not_called()

    @pytest.mark.parametrize("state", ["terminated", "shutting-down"])
    def test_dead_instance_fails_at_once(self, state):
        sleeps: list[float] = []
        ec2 = _client([_describe(state, mapped=False)])
        with pytest.raises(RuntimeError, match=rf"i-abc \(state: {state}\)"):
            providers_aws._get_root_volume_info(ec2, "i-abc", sleep=sleeps.append)
        assert sleeps == []
        assert ec2.describe_instances.call_count == 1

    def test_default_sleep_is_time_sleep_resolved_at_call_time(self, mocker):
        slept = mocker.patch("remo_provider_ec2.provider.time.sleep")
        ec2 = _client([_describe(mapped=False), _describe(mapped=True)])
        providers_aws._get_root_volume_info(ec2, "i-abc")
        slept.assert_called_once_with(1)


class TestSnapshotListMapsExhaustion:
    def test_snapshot_list_raises_operation_failed(self, mocker):
        mocker.patch("remo_provider_ec2.provider.time.sleep")
        ec2 = MagicMock()
        mocker.patch("remo_provider_ec2.provider.get_aws_region", return_value="us-east-1")
        session = MagicMock()
        session.client.return_value = ec2
        mocker.patch("remo_provider_ec2.provider._boto3_session", return_value=session)

        def describe(InstanceIds=None, Filters=None):
            return _describe("running", mapped=False)

        ec2.describe_instances.side_effect = describe
        entry = KnownHost(type="ec2", name="dev1", host="1.2.3.4", user="remo", region="us-east-1")
        with pytest.raises(OperationFailedError, match=r"i-abc \(state: running\)"):
            providers_aws.snapshot_list(entry)
