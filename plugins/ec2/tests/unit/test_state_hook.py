"""EC2 `state_hook` for `remo home` (spec 042): read-only, never starts anything."""

from __future__ import annotations

import dataclasses
from unittest.mock import MagicMock

import pytest

import remo_provider_ec2.provider as provider
from remo_cli.core.provider_registry import ConnectionSpec
from remo_cli.models.host import KnownHost

HOST = KnownHost("ec2", "dev", "203.0.113.5", "remo", instance_id="i-abc")


def _describe(state: str) -> dict:
    return {"Reservations": [{"Instances": [{"InstanceId": "i-abc", "State": {"Name": state}}]}]}


@pytest.fixture
def ec2(mocker, monkeypatch):
    monkeypatch.setattr(provider, "get_aws_region", lambda name: "us-west-2")
    client = MagicMock()
    mocker.patch("boto3.Session").return_value.client.return_value = client
    return client


@pytest.mark.parametrize(
    ("aws_state", "expected"),
    [
        ("running", "running"),
        ("pending", "running"),
        ("stopped", "stopped"),
        ("stopping", "stopped"),
        ("terminated", "unknown"),
        ("shutting-down", "unknown"),
    ],
)
def test_state_mapping(ec2, aws_state, expected):
    ec2.describe_instances.return_value = _describe(aws_state)
    assert provider.instance_state(HOST) == expected
    ec2.start_instances.assert_not_called()
    ec2.stop_instances.assert_not_called()


def test_missing_instance_is_unknown(ec2):
    ec2.describe_instances.return_value = {"Reservations": []}
    assert provider.instance_state(HOST) == "unknown"


def test_api_error_is_unknown(ec2):
    ec2.describe_instances.side_effect = RuntimeError("boom")
    assert provider.instance_state(HOST) == "unknown"
    ec2.start_instances.assert_not_called()


def test_missing_credentials_are_unknown(mocker, monkeypatch):
    from botocore.exceptions import NoCredentialsError

    monkeypatch.setattr(provider, "get_aws_region", lambda name: "us-west-2")
    client = MagicMock()
    client.describe_instances.side_effect = NoCredentialsError()
    mocker.patch("boto3.Session").return_value.client.return_value = client
    assert provider.instance_state(HOST) == "unknown"


def test_a_host_without_an_instance_id_is_unknown(ec2):
    bare = KnownHost("ec2", "dev", "203.0.113.5", "remo")
    assert provider.instance_state(bare) == "unknown"
    ec2.describe_instances.assert_not_called()


def test_descriptor_declares_the_hook():
    from remo_provider_ec2.descriptor import DESCRIPTOR

    assert DESCRIPTOR.connection.state_hook == "remo_provider_ec2.provider.instance_state"
    assert DESCRIPTOR.connection.pre_connect_hook


def test_descriptor_loads_on_a_core_without_the_field(monkeypatch):
    import importlib

    import remo_cli.core.provider_registry as registry
    import remo_provider_ec2.descriptor as descriptor

    fields = {k: v for k, v in ConnectionSpec.__dataclass_fields__.items() if k != "state_hook"}
    monkeypatch.setattr(ConnectionSpec, "__dataclass_fields__", fields, raising=False)
    try:
        reloaded = importlib.reload(descriptor)
        assert reloaded.DESCRIPTOR.connection.state_hook is None
    finally:
        monkeypatch.undo()
        importlib.reload(descriptor)
    assert registry is not None
    assert dataclasses.is_dataclass(ConnectionSpec)


def test_the_query_is_one_short_attempt(mocker, monkeypatch):
    # Discovery is bounded: no SDK-default 60 s timeouts, no retries.
    monkeypatch.setattr(provider, "get_aws_region", lambda name: "us-west-2")
    session = mocker.patch("boto3.Session")
    session.return_value.client.return_value.describe_instances.return_value = _describe("stopped")
    assert provider.instance_state(HOST) == "stopped"
    config = session.return_value.client.call_args.kwargs["config"]
    assert config.connect_timeout <= 5 and config.read_timeout <= 5
    assert config.retries["max_attempts"] == 1
