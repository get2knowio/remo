"""SSH readiness after EC2 auto-start (spec 036, FR-020, #10).

``auto_start_aws_if_stopped`` starts a stopped instance before `remo shell`
connects. For direct access it must also wait for sshd on the new public IP,
so the first SSH attempt does not race the boot; SSM access keeps its agent
wait and never probes a port.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import remo_provider_ec2.provider as providers_aws
from remo_cli.core.errors import PreconditionError
from remo_cli.models.host import KnownHost


def _describe(state: str, ip: str = "") -> dict:
    inst = {"InstanceId": "i-abc", "State": {"Name": state}}
    if ip:
        inst["PublicIpAddress"] = ip
    return {"Reservations": [{"Instances": [inst]}]}


@pytest.fixture
def aws(mocker, monkeypatch, tmp_config_dir):
    """A fake boto3 whose ec2 client reports *state* first and *new_ip* after
    start; the SSM agent is online at once and sleeps are no-ops."""
    ec2 = MagicMock()
    ssm = MagicMock()
    ssm.describe_instance_information.return_value = {
        "InstanceInformationList": [{"PingStatus": "Online"}]
    }
    session = MagicMock()
    session.client.side_effect = lambda name: {"ec2": ec2, "ssm": ssm}[name]
    fake_boto3 = SimpleNamespace(Session=MagicMock(return_value=session))
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
    mocker.patch("remo_provider_ec2.provider.get_aws_region", return_value="us-east-1")
    mocker.patch("remo_provider_ec2.provider.time.sleep")
    wait = mocker.patch("remo_provider_ec2.provider.wait_for_tcp_port", return_value=True)
    return SimpleNamespace(ec2=ec2, ssm=ssm, wait=wait)


def _host(access_mode: str) -> KnownHost:
    return KnownHost(
        type="ec2",
        name="dev1",
        host="198.51.100.1",
        user="remo",
        instance_id="i-abc",
        access_mode=access_mode,
        region="us-east-1",
    )


def _stopped_then(aws, ip: str) -> None:
    aws.ec2.describe_instances.side_effect = [_describe("stopped"), _describe("running", ip)]


def test_direct_access_waits_for_ssh_on_the_new_ip(aws):
    _stopped_then(aws, "203.0.113.9")
    refreshed = providers_aws.auto_start_aws_if_stopped(_host("direct"))
    aws.ec2.start_instances.assert_called_once_with(InstanceIds=["i-abc"])
    aws.wait.assert_called_once()
    args, kwargs = aws.wait.call_args
    assert args[:2] == ("203.0.113.9", 22)
    assert kwargs["timeout"] == 120.0
    assert refreshed.host == "203.0.113.9"
    assert refreshed.access_mode == "direct"


def test_wait_timeout_warns_and_still_returns_the_host(aws, capsys):
    _stopped_then(aws, "203.0.113.9")
    aws.wait.return_value = False
    refreshed = providers_aws.auto_start_aws_if_stopped(_host("direct"))
    assert refreshed.host == "203.0.113.9"
    out = capsys.readouterr()
    assert "SSH on 203.0.113.9:22 did not answer within 120s; connecting anyway." in (
        out.out + out.err
    )


@pytest.mark.parametrize("access_mode", ["ssm", ""])
def test_ssm_access_never_probes_a_port(aws, access_mode):
    _stopped_then(aws, "203.0.113.9")
    refreshed = providers_aws.auto_start_aws_if_stopped(_host(access_mode))
    aws.wait.assert_not_called()
    assert refreshed.access_mode == "ssm"


def test_direct_access_without_a_public_ip_does_not_probe(aws):
    _stopped_then(aws, "")
    providers_aws.auto_start_aws_if_stopped(_host("direct"))
    aws.wait.assert_not_called()


def test_running_instance_is_neither_started_nor_probed(aws):
    aws.ec2.describe_instances.side_effect = [_describe("running", "198.51.100.1")]
    host = _host("direct")
    assert providers_aws.auto_start_aws_if_stopped(host) is host
    aws.ec2.start_instances.assert_not_called()
    aws.wait.assert_not_called()


def test_stopping_instance_is_a_precondition_error(aws):
    aws.ec2.describe_instances.side_effect = [_describe("stopping")]
    with pytest.raises(PreconditionError, match="currently stopping"):
        providers_aws.auto_start_aws_if_stopped(_host("direct"))
    aws.wait.assert_not_called()


# ---------------------------------------------------------------------------
# The explicit `remo ec2 start` takes the same wait (#10): a user who starts
# an instance and then runs `remo shell` must not race sshd either.
# ---------------------------------------------------------------------------


@pytest.fixture
def started(mocker, tmp_config_dir):
    ec2 = MagicMock()
    ssm = MagicMock()
    ssm.describe_instance_information.return_value = {
        "InstanceInformationList": [{"PingStatus": "Online"}]
    }
    session = MagicMock()
    session.client.side_effect = lambda name: {"ec2": ec2, "ssm": ssm}[name]
    mocker.patch("remo_provider_ec2.provider._require_boto3")
    mocker.patch("remo_provider_ec2.provider.get_aws_region", return_value="us-east-1")
    mocker.patch("remo_provider_ec2.provider._boto3_session", return_value=session)
    mocker.patch("remo_provider_ec2.provider.time.sleep")
    wait = mocker.patch("remo_provider_ec2.provider.wait_for_tcp_port", return_value=True)
    ec2.describe_instances.return_value = _describe("running", "203.0.113.9")

    def find(access_mode: str) -> None:
        mocker.patch(
            "remo_provider_ec2.provider._find_remo_instance",
            return_value={
                "InstanceId": "i-abc",
                "State": {"Name": "stopped"},
                "Tags": [{"Key": "remo_access_mode", "Value": access_mode}],
            },
        )

    return SimpleNamespace(ec2=ec2, wait=wait, find=find)


def test_explicit_start_waits_for_ssh_with_direct_access(started):
    started.find("direct")
    providers_aws.start("dev1")
    started.ec2.start_instances.assert_called_once_with(InstanceIds=["i-abc"])
    args, kwargs = started.wait.call_args
    assert args[:2] == ("203.0.113.9", 22)
    assert kwargs["timeout"] == 120.0


def test_explicit_start_with_ssm_access_never_probes_a_port(started):
    started.find("ssm")
    providers_aws.start("dev1")
    started.wait.assert_not_called()
