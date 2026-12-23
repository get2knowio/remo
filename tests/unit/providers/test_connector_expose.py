"""`remo connector expose` / `unexpose` (issue #210): change one exposed
host/project pair without re-running enrollment.

The SSH hop is replaced by a fake ``subprocess.run`` that checks the remote
command line and then runs the real connector-side script locally against a
temporary state directory, so these tests cover argument validation, the
command sent, the script and the CLI's text/JSON output together.
"""

from __future__ import annotations

import json
import os
import pwd
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from remo_cli.cli.main import cli
from remo_cli.core.connector import STATE_DIR_DEFAULT
from remo_cli.providers import connector as connector_provider

pytestmark = pytest.mark.usefixtures("ssm_provider")

RUN_AS = pwd.getpwuid(os.getuid()).pw_name

REGISTRY_HOSTS = [
    {
        "type": "ssh",
        "name": "lab",
        "host": "10.0.0.12",
        "user": "remo",
        "access": "direct",
        "ssh": {"port": 22},
    },
    {
        "type": "ssh",
        "name": "nas",
        "host": "10.0.0.13",
        "user": "remo",
        "access": "direct",
        "ssh": {"port": 22},
    },
    {
        "type": "cloudvm",
        "name": "aws1",
        "host": "3.1.4.1",
        "user": "remo",
        "access": "ssm",
        "cloudvm": {"instance_id": "i-0abc123def", "region": "us-west-2"},
    },
    {"type": "local", "name": "local", "host": "localhost", "user": "me", "access": "direct"},
]


@pytest.fixture
def operator_registry(tmp_config_dir):
    (tmp_config_dir / "registry.json").write_text(
        json.dumps({"version": 2, "hosts": REGISTRY_HOSTS}, indent=2) + "\n"
    )
    return tmp_config_dir


@pytest.fixture
def connector_state(tmp_path: Path) -> Path:
    d = tmp_path / "connector-state"
    d.mkdir(mode=0o700)
    (d / "connector.json").write_text(json.dumps({"version": 1, "run_as_user": RUN_AS}))
    (d / "registry.json").write_text(
        json.dumps(
            {
                "version": 2,
                "hosts": [
                    {"type": "ssh", "name": "lab", "host": "localhost"},
                    {"type": "ssh", "name": "nas", "host": "10.0.0.13"},
                ],
            }
        )
    )
    (d / "exposure.json").write_text(
        json.dumps({"version": 1, "exposures": [{"host": "lab", "projects": ["remo"]}]})
    )
    return d


@pytest.fixture
def remote(monkeypatch, connector_state: Path) -> list[list[str]]:
    """Stand in for SSH to the connector: assert the remote command's shape,
    then run the piped script here against *connector_state*."""
    calls: list[list[str]] = []
    real_run = subprocess.run

    def _fake_run(argv, **kwargs):
        if argv[0] != "ssh":  # e.g. timezone detection while building ssh options
            return real_run(argv, **kwargs)
        assert kwargs["capture_output"] and kwargs["text"] and kwargs["timeout"]
        assert argv[0] == "ssh" and "BatchMode=yes" in argv
        words = shlex.split(argv[-1])
        calls.append(words)
        assert words[:5] == ["sudo", "-n", "python3", "-I", "-"]
        assert words[6] == STATE_DIR_DEFAULT
        local = [sys.executable, "-I", "-", words[5], str(connector_state), *words[7:]]
        return real_run(local, input=kwargs["input"], capture_output=True, text=True, check=False)

    monkeypatch.setattr(connector_provider.subprocess, "run", _fake_run)
    return calls


def _invoke(monkeypatch, tmp_path, *args: str):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    return CliRunner().invoke(cli, ["connector", *args], catch_exceptions=False)


def _exposures(state: Path) -> list[dict]:
    return json.loads((state / "exposure.json").read_text())["exposures"]


# ---------------------------------------------------------------------------
# changes and no-ops
# ---------------------------------------------------------------------------


def test_expose_adds_one_pair(
    operator_registry, remote, connector_state, monkeypatch, tmp_path
) -> None:
    result = _invoke(monkeypatch, tmp_path, "expose", "lab", "nas/media")
    assert result.exit_code == 0, result.output
    assert "Exposed nas/media on connector lab." in result.output
    assert remote == [
        ["sudo", "-n", "python3", "-I", "-", "expose", STATE_DIR_DEFAULT, "nas", "media"]
    ]
    assert _exposures(connector_state) == [
        {"host": "lab", "projects": ["remo"]},
        {"host": "nas", "projects": ["media"]},
    ]


def test_expose_already_exposed_says_so_and_exits_0(
    operator_registry, remote, connector_state, monkeypatch, tmp_path
) -> None:
    result = _invoke(monkeypatch, tmp_path, "expose", "lab", "lab/remo")
    assert result.exit_code == 0
    assert "already exposed" in result.output and "nothing changed" in result.output


def test_unexpose_removes_one_pair(
    operator_registry, remote, connector_state, monkeypatch, tmp_path
) -> None:
    result = _invoke(monkeypatch, tmp_path, "unexpose", "lab", "lab/remo")
    assert result.exit_code == 0, result.output
    assert "Unexposed lab/remo on connector lab." in result.output
    assert _exposures(connector_state) == []


def test_unexpose_absent_pair_says_so_and_exits_0(
    operator_registry, remote, connector_state, monkeypatch, tmp_path
) -> None:
    result = _invoke(monkeypatch, tmp_path, "unexpose", "lab", "nas/media")
    assert result.exit_code == 0
    assert "is not exposed" in result.output and "nothing changed" in result.output


def test_unexpose_accepts_a_host_no_longer_registered_here(
    operator_registry, remote, connector_state, monkeypatch, tmp_path
) -> None:
    """Withdrawing a pair must not depend on this machine still knowing the host."""
    (connector_state / "exposure.json").write_text(
        json.dumps({"version": 1, "exposures": [{"host": "gone", "projects": ["old"]}]})
    )
    result = _invoke(monkeypatch, tmp_path, "unexpose", "lab", "gone/old")
    assert result.exit_code == 0, result.output
    assert _exposures(connector_state) == []


def test_host_name_with_slash_splits_on_the_last_one(
    operator_registry, remote, monkeypatch, tmp_path
) -> None:
    _invoke(monkeypatch, tmp_path, "unexpose", "lab", "proxmox-1/dev/api")
    assert remote[0][7:] == ["proxmox-1/dev", "api"]


# ---------------------------------------------------------------------------
# --json
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("verb", "pair", "outcome", "changed"),
    [
        ("expose", "nas/media", "exposed", True),
        ("expose", "lab/remo", "already-exposed", False),
        ("unexpose", "lab/remo", "unexposed", True),
        ("unexpose", "nas/media", "not-exposed", False),
    ],
)
def test_json_document(
    operator_registry, remote, monkeypatch, tmp_path, verb, pair, outcome, changed
) -> None:
    result = _invoke(monkeypatch, tmp_path, verb, "lab", pair, "--json")
    assert result.exit_code == 0
    doc = json.loads(result.stdout)
    host, _, project = pair.rpartition("/")
    assert doc["schema"] == 1
    assert doc["exposure"]["connector"] == "lab"
    assert doc["exposure"]["host"] == host
    assert doc["exposure"]["project"] == project
    assert doc["exposure"]["outcome"] == outcome
    assert doc["exposure"]["changed"] is changed
    assert isinstance(doc["exposure"]["exposures"], list)


def test_json_refusal_is_an_error_document(
    operator_registry, remote, connector_state, monkeypatch, tmp_path
) -> None:
    (connector_state / "exposure.json").write_text("{broken")
    result = _invoke(monkeypatch, tmp_path, "expose", "lab", "nas/media", "--json")
    assert result.exit_code == 1
    doc = json.loads(result.stdout)
    assert doc["error"]["kind"] == "PreconditionError"
    assert "nothing was changed" in doc["error"]["message"]


# ---------------------------------------------------------------------------
# refusals before SSH (validated as enroll --expose validates)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("verb", "name", "pair", "match"),
    [
        ("expose", "ghost", "lab/remo", "No environment named 'ghost'"),
        ("unexpose", "ghost", "lab/remo", "No environment named 'ghost'"),
        ("expose", "lab", "labremo", "expected HOST/PROJECT"),
        ("unexpose", "lab", "lab/", "both HOST and PROJECT are required"),
        ("expose", "lab", "lab/.hidden", "invalid project"),
        ("unexpose", "lab", "lab/..", "invalid project"),
        ("expose", "lab", "ghost/remo", "unknown host 'ghost'"),
        ("expose", "lab", "aws1/remo", "directly reachable"),
        ("expose", "lab", "local/remo", "local host"),
    ],
)
def test_refused_before_contacting_the_connector(
    operator_registry, remote, monkeypatch, tmp_path, verb, name, pair, match
) -> None:
    result = _invoke(monkeypatch, tmp_path, verb, name, pair)
    assert result.exit_code == 1
    assert match in result.output
    assert remote == [], "the connector was contacted for an invalid request"


# ---------------------------------------------------------------------------
# refusals from the connector
# ---------------------------------------------------------------------------


def test_host_not_in_connector_registry_points_at_enroll(
    operator_registry, remote, connector_state, monkeypatch, tmp_path
) -> None:
    (connector_state / "registry.json").write_text(json.dumps({"version": 2, "hosts": []}))
    result = _invoke(monkeypatch, tmp_path, "expose", "lab", "nas/media")
    assert result.exit_code == 1
    assert "only enrollment does" in result.output
    assert "remo connector enroll lab" in result.output


def test_not_enrolled_connector_is_refused(
    operator_registry, remote, connector_state, monkeypatch, tmp_path
) -> None:
    (connector_state / "connector.json").unlink()
    result = _invoke(monkeypatch, tmp_path, "unexpose", "lab", "lab/remo")
    assert result.exit_code == 1
    assert "'lab' is not an enrolled connector" in result.output


@pytest.mark.parametrize("verb", ["expose", "unexpose"])
def test_invalid_exposure_file_is_left_alone(
    operator_registry, remote, connector_state, monkeypatch, tmp_path, verb
) -> None:
    bad = json.dumps({"version": 1, "exposures": "lab"})
    (connector_state / "exposure.json").write_text(bad)
    result = _invoke(monkeypatch, tmp_path, verb, "lab", "lab/remo")
    assert result.exit_code == 1
    assert "no usable exposure file" in result.output
    assert (connector_state / "exposure.json").read_text() == bad


def test_missing_exposure_file_is_refused(
    operator_registry, remote, connector_state, monkeypatch, tmp_path
) -> None:
    (connector_state / "exposure.json").unlink()
    result = _invoke(monkeypatch, tmp_path, "expose", "lab", "lab/api")
    assert result.exit_code == 1
    assert "no usable exposure file" in result.output
    assert not (connector_state / "exposure.json").exists()


@pytest.mark.parametrize(
    ("returncode", "stdout", "stderr", "match"),
    [
        (1, "", "sudo: a password is required", "a password is required"),
        (255, "", "ssh: connect to host 10.0.0.12 port 22: Connection refused", "refused"),
        (127, "", "sudo: python3: command not found", "python3 is installed"),
        (0, "not json\n", "", "exit status 0"),
    ],
)
def test_transport_failures_are_operation_failed(
    operator_registry, monkeypatch, tmp_path, returncode, stdout, stderr, match
) -> None:
    real_run = subprocess.run

    def _fake_run(argv, **kwargs):
        if argv[0] != "ssh":
            return real_run(argv, **kwargs)
        return subprocess.CompletedProcess(argv, returncode, stdout, stderr)

    monkeypatch.setattr(connector_provider.subprocess, "run", _fake_run)
    result = _invoke(monkeypatch, tmp_path, "expose", "lab", "lab/api")
    assert result.exit_code == 1
    assert "Could not change the exposure on 'lab'" in result.output
    assert match in result.output


def test_timeout_is_operation_failed(operator_registry, monkeypatch, tmp_path) -> None:
    real_run = subprocess.run

    def _fake_run(argv, **kwargs):
        if argv[0] != "ssh":
            return real_run(argv, **kwargs)
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(connector_provider.subprocess, "run", _fake_run)
    result = _invoke(monkeypatch, tmp_path, "unexpose", "lab", "lab/api")
    assert result.exit_code == 1
    assert "no answer within" in result.output


def test_values_reach_the_connector_as_quoted_arguments() -> None:
    """Every value is one shell word on the connector, never code."""
    cmd = connector_provider.exposure_edit_command("expose", "h; rm -rf /", "p$(x)")
    assert shlex.split(cmd)[-2:] == ["h; rm -rf /", "p$(x)"]


def test_connector_help_lists_expose_and_unexpose(monkeypatch, tmp_path) -> None:
    result = _invoke(monkeypatch, tmp_path, "--help")
    assert "expose" in result.output and "unexpose" in result.output
