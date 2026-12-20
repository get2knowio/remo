"""Hetzner `state_hook` for `remo home` (spec 042, #378): read-only, never powers anything on."""

from __future__ import annotations

import dataclasses
import json
import urllib.error
from typing import Any
from unittest.mock import MagicMock

import pytest

import remo_provider_hetzner.provider as provider
from remo_cli.core.provider_registry import ConnectionSpec
from remo_cli.models.host import KnownHost

HOST = KnownHost("hetzner", "remo", "203.0.113.5", "remo")


def _response(payload: Any) -> MagicMock:
    resp = MagicMock()
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    resp.read.return_value = json.dumps(payload).encode()
    return resp


def _servers(status: str, name: str = "remo") -> dict:
    return {"servers": [{"id": 1, "name": name, "status": status}]}


@pytest.fixture
def urlopen(mocker, monkeypatch):
    monkeypatch.setenv("HETZNER_API_TOKEN", "test-token")
    return mocker.patch("remo_provider_hetzner.provider.urllib.request.urlopen")


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("running", "running"),
        ("initializing", "running"),
        ("starting", "running"),
        ("off", "stopped"),
        ("stopping", "stopped"),
        ("deleting", "unknown"),
        ("migrating", "unknown"),
        ("rebuilding", "unknown"),
        ("unknown", "unknown"),
    ],
)
def test_state_mapping(urlopen, status, expected):
    urlopen.return_value = _response(_servers(status))
    assert provider.server_state(HOST) == expected


def test_the_query_is_one_short_read_only_get(urlopen):
    urlopen.return_value = _response(_servers("off"))
    assert provider.server_state(HOST) == "stopped"
    # Exactly one request, a GET by name: nothing that powers on, off or changes a server.
    assert urlopen.call_count == 1
    request = urlopen.call_args.args[0]
    assert request.get_method() == "GET"
    assert request.data is None
    assert request.full_url == "https://api.hetzner.cloud/v1/servers?name=remo"
    assert "/actions/" not in request.full_url
    assert 0 < urlopen.call_args.kwargs["timeout"] <= 5


def test_a_missing_token_is_unknown_without_a_request(mocker, monkeypatch):
    monkeypatch.delenv("HETZNER_API_TOKEN", raising=False)
    urlopen = mocker.patch("remo_provider_hetzner.provider.urllib.request.urlopen")
    assert provider.server_state(HOST) == "unknown"
    urlopen.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        urllib.error.URLError("unreachable"),
        TimeoutError("timed out"),
        urllib.error.HTTPError("u", 401, "Unauthorized", {}, None),  # type: ignore[arg-type]
    ],
    ids=["transport", "timeout", "http-error"],
)
def test_api_failures_are_unknown(urlopen, failure):
    urlopen.side_effect = failure
    assert provider.server_state(HOST) == "unknown"


@pytest.mark.parametrize(
    "payload",
    [
        {"servers": []},
        _servers("off", name="remo-other"),
        {"servers": None},
        {},
        ["not", "a", "dict"],
        {"servers": ["not-a-dict"]},
    ],
    ids=["absent", "other-name", "null", "no-key", "not-a-dict", "bad-entry"],
)
def test_unexpected_bodies_are_unknown(urlopen, payload):
    urlopen.return_value = _response(payload)
    assert provider.server_state(HOST) == "unknown"


def test_another_type_is_unknown_without_a_request(urlopen):
    assert provider.server_state(KnownHost("ec2", "remo", "h", "u")) == "unknown"
    urlopen.assert_not_called()


def test_descriptor_declares_the_hook_but_no_start_step():
    from remo_provider_hetzner.descriptor import DESCRIPTOR

    assert DESCRIPTOR.connection.state_hook == "remo_provider_hetzner.provider.server_state"
    # remo never powers a Hetzner server on, so Home never offers "Start and open".
    assert DESCRIPTOR.connection.pre_connect_hook is None


def test_core_reports_stopped_but_not_startable(urlopen):
    from remo_cli.core.inventory import _startable
    from remo_cli.core.ssh import run_state_hook

    urlopen.return_value = _response(_servers("off"))
    assert run_state_hook(HOST) == "stopped"
    assert _startable(HOST) is False


def test_descriptor_loads_on_a_core_without_the_field(monkeypatch):
    import importlib

    import remo_provider_hetzner.descriptor as descriptor

    fields = {k: v for k, v in ConnectionSpec.__dataclass_fields__.items() if k != "state_hook"}
    monkeypatch.setattr(ConnectionSpec, "__dataclass_fields__", fields, raising=False)
    try:
        reloaded = importlib.reload(descriptor)
        assert reloaded.DESCRIPTOR.connection.state_hook is None
    finally:
        monkeypatch.undo()
        importlib.reload(descriptor)
    assert dataclasses.is_dataclass(ConnectionSpec)
