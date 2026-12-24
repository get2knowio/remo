"""US3: connector enrollment (specs/025-ssm-connector, contracts/cli.md).

Covers the secret-safety guarantees (SC-005: the activation code appears in
no argv element and no surviving file), every pre-flight refusal (no
playbook run), the self-target -> localhost mapping, the registry.json the
role receives, and the exposures HOST/PROJECT split.
"""

from __future__ import annotations

import json
import os
import stat

import pytest

from remo_cli.core.errors import OperationFailedError, PreconditionError
from remo_cli.core.version import ReleaseLookupError, ReleaseWheel
from remo_cli.providers import connector as connector_provider

#: The SSM-routed sample provider these tests use (tests/ssm_provider.py; AWS is a
#: plugin since #258).
pytestmark = pytest.mark.usefixtures("ssm_provider")

#: The real probe, kept before the autouse fixture below stubs it per test.
REAL_REGISTRATION_STATE = connector_provider.registration_state

REGISTRY_HOSTS = [
    {
        "type": "ssh",
        "name": "lxc1",
        "host": "10.0.0.12",
        "user": "remo",
        "access": "direct",
        "ssh": {"port": 22, "identity_file": "~/.ssh/k"},
    },
    {
        "type": "proxmox",
        "name": "proxmox-1/dev",
        "host": "10.0.0.20",
        "user": "remo",
        "access": "direct",
    },
    {
        "type": "cloudvm",
        "name": "aws1",
        "host": "3.1.4.1",
        "user": "remo",
        "access": "ssm",
        "cloudvm": {"instance_id": "i-0abc123def", "region": "us-west-2"},
    },
]


@pytest.fixture
def operator_registry(tmp_config_dir):
    (tmp_config_dir / "registry.json").write_text(
        json.dumps({"version": 2, "hosts": REGISTRY_HOSTS}, indent=2) + "\n"
    )
    return tmp_config_dir


@pytest.fixture(autouse=True)
def mock_release_wheel(monkeypatch):
    def resolve(version):
        filename = f"remo_cli-{version}-py3-none-any.whl"
        return ReleaseWheel(filename, f"https://example.invalid/{filename}", "a" * 64)

    monkeypatch.setattr(connector_provider, "get_release_cli_wheel", resolve)


@pytest.fixture(autouse=True)
def released_unregistered(monkeypatch):
    """Default world for these tests (spec 037): this CLI is an installed
    release newer than the connector's install-contract floor, and the
    connector is not registered yet. Tests that need otherwise override."""
    import remo_cli
    from remo_cli.core.install_record import InstallOrigin

    monkeypatch.setattr(remo_cli, "__version__", "5.0.0")
    monkeypatch.setattr(connector_provider, "detect_origin", lambda: InstallOrigin.PYPI)
    monkeypatch.setattr(
        connector_provider,
        "registration_state",
        lambda host: connector_provider.RegistrationState.UNREGISTERED,
    )


@pytest.fixture
def captured_playbook(monkeypatch):
    calls: list[dict] = []

    def _fake_run_playbook(playbook, extra_vars=None, inventory=None, verbose=False):
        extra_vars = list(extra_vars or [])
        vars_file_content = None
        path = None
        for value in extra_vars:
            if value.startswith("@"):
                path = value[1:]
                with open(path, encoding="utf-8") as fh:
                    vars_file_content = json.load(fh)
                break
        calls.append(
            {
                "playbook": playbook,
                "extra_vars": extra_vars,
                "inventory": inventory,
                "verbose": verbose,
                "vars_file_path": path,
                "vars_file_content": vars_file_content,
            }
        )
        return 0

    monkeypatch.setattr(connector_provider, "run_playbook", _fake_run_playbook)
    return calls


def _vars_file_path(extra_vars: list[str]) -> str:
    for value in extra_vars:
        if value.startswith("@"):
            return value[1:]
    raise AssertionError(f"no '@<path>' vars-file entry found in {extra_vars!r}")


def _base_kwargs(**overrides):
    kwargs = dict(
        name="lxc1",
        activation_id="act-123",
        region="eu-central-1",
        expose=("lxc1/remo",),
        run_as_user="remo-connector",
        remo_version=None,
        remo_source=None,
        code="SECRETCODE123",
        verbose=False,
    )
    kwargs.update(overrides)
    return kwargs


def _stub_status(monkeypatch):
    """enroll() ends by calling status(), which does a live SSH round-trip
    we don't want in these unit tests -- stub it to a no-op success."""
    monkeypatch.setattr(connector_provider, "status", lambda name: 0)


# ---------------------------------------------------------------------------
# (a) secret safety
# ---------------------------------------------------------------------------


def test_code_never_in_argv_and_vars_file_0600_then_deleted(
    operator_registry, monkeypatch
) -> None:
    captured: dict = {}

    def _fake_run_playbook(playbook, extra_vars=None, inventory=None, verbose=False):
        del playbook, inventory, verbose
        path = _vars_file_path(list(extra_vars or []))
        captured["path"] = path
        captured["extra_vars"] = list(extra_vars or [])
        mode = stat.S_IMODE(os.stat(path).st_mode)
        captured["mode"] = mode
        with open(path, encoding="utf-8") as fh:
            captured["vars_file_content"] = json.load(fh)
        return 0

    monkeypatch.setattr(connector_provider, "run_playbook", _fake_run_playbook)
    _stub_status(monkeypatch)

    connector_provider.enroll(**_base_kwargs())

    assert "SECRETCODE123" not in " ".join(captured["extra_vars"])
    assert captured["mode"] == 0o600
    assert captured["vars_file_content"]["ssm_activation_code"] == "SECRETCODE123"
    assert captured["vars_file_content"]["remo_release_wheel"]["sha256"] == "a" * 64
    assert captured["vars_file_content"]["remo_required_host_key_policy"] == "verified-ed25519-v1"
    assert not os.path.exists(captured["path"]), "vars file must be deleted after the run"


# ---------------------------------------------------------------------------
# (b) code input (CLI layer)
# ---------------------------------------------------------------------------


def _raw_enroll_cmd():
    """The plain Python function `cli/connector.py::enroll_cmd` wraps —
    reached via `__wrapped__` (set by `functools.wraps` inside
    `provider_command`) so it can be called directly with keyword args,
    bypassing both Click's argv parsing AND `provider_command`'s
    exception/int -> `sys.exit` translation (CliRunner also replaces
    `sys.stdin` wholesale on `invoke()`, which defeats monkeypatching
    `sys.stdin.isatty` beforehand — calling the function directly sidesteps
    that entirely)."""
    import remo_cli.cli.connector as cli_connector

    return cli_connector.enroll_cmd.callback.__wrapped__


def _fake_plan(needs_code: bool):
    class _Plan:
        pass

    plan = _Plan()
    plan.needs_code = needs_code  # type: ignore[attr-defined]
    return plan


def _cli_kwargs():
    return dict(
        name="lxc1",
        activation_id="act-1",
        region="eu-central-1",
        expose=("lxc1/remo",),
        run_as_user=None,
        remo_version=None,
        remo_source=None,
        verbose=False,
    )


def _patch_provider(monkeypatch, needs_code: bool) -> dict:
    captured: dict = {}

    def _prepare(name, **kwargs):
        captured["prepared"] = (name, kwargs)
        return _fake_plan(needs_code)

    def _run(plan, *, code, verbose):
        captured["code"] = code
        return 0

    monkeypatch.setattr("remo_cli.providers.connector.prepare_enroll", _prepare)
    monkeypatch.setattr("remo_cli.providers.connector.run_enroll", _run)
    return captured


def test_code_from_stdin_when_not_tty(operator_registry, monkeypatch) -> None:
    import io

    captured = _patch_provider(monkeypatch, needs_code=True)
    monkeypatch.setattr("sys.stdin", io.StringIO("PIPEDCODE\n"))

    rc = _raw_enroll_cmd()(**_cli_kwargs())
    assert rc == 0
    assert captured["code"] == "PIPEDCODE"


def test_code_from_hidden_prompt_when_tty(operator_registry, monkeypatch) -> None:
    import click

    prompt_calls: list[dict] = []

    def _fake_prompt(text, hide_input=False, **kwargs):
        prompt_calls.append({"text": text, "hide_input": hide_input})
        return "PROMPTEDCODE"

    captured = _patch_provider(monkeypatch, needs_code=True)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr(click, "prompt", _fake_prompt)

    rc = _raw_enroll_cmd()(**_cli_kwargs())
    assert rc == 0
    assert captured["code"] == "PROMPTEDCODE"
    assert prompt_calls and prompt_calls[0]["hide_input"] is True


def test_registered_connector_reads_no_code(operator_registry, monkeypatch, capsys) -> None:
    """Spec 037 FR-025: a re-run on a registered connector neither prompts
    nor reads stdin, and hands the provider no code."""
    import click

    class _Untouchable:
        def isatty(self):
            raise AssertionError("stdin must not be consulted")

        def readline(self):
            raise AssertionError("stdin must not be read")

    def _no_prompt(*_a, **_k):
        raise AssertionError("must not prompt")

    captured = _patch_provider(monkeypatch, needs_code=False)
    monkeypatch.setattr("sys.stdin", _Untouchable())
    monkeypatch.setattr(click, "prompt", _no_prompt)

    rc = _raw_enroll_cmd()(**_cli_kwargs())
    assert rc == 0
    assert captured["code"] is None
    assert "already registered: no activation code needed" in capsys.readouterr().out


def test_refusal_happens_before_any_code_is_read(operator_registry, monkeypatch) -> None:
    """Every pre-flight refusal (including the registration probe) precedes
    reading the secret."""

    def _prepare(name, **kwargs):
        raise PreconditionError("refused")

    def _never(*_a, **_k):
        raise AssertionError("stdin must not be read")

    monkeypatch.setattr("remo_cli.providers.connector.prepare_enroll", _prepare)
    monkeypatch.setattr("sys.stdin.readline", _never, raising=False)
    monkeypatch.setattr("sys.stdin.isatty", _never, raising=False)
    with pytest.raises(PreconditionError, match="refused"):
        _raw_enroll_cmd()(**_cli_kwargs())


def test_preview_notice_once_on_stderr(operator_registry, monkeypatch, capsys) -> None:
    from remo_cli.core.connector import PREVIEW_NOTICE

    _patch_provider(monkeypatch, needs_code=False)
    _raw_enroll_cmd()(**_cli_kwargs())
    out, err = capsys.readouterr()
    assert err.count(PREVIEW_NOTICE) == 1
    assert PREVIEW_NOTICE not in out


# ---------------------------------------------------------------------------
# (c)/(d) pre-flight refusals
# ---------------------------------------------------------------------------


def test_empty_code_is_precondition_error_before_playbook(
    operator_registry, captured_playbook
) -> None:
    with pytest.raises(PreconditionError):
        connector_provider.enroll(**_base_kwargs(code="   "))
    assert captured_playbook == []


def test_unknown_connector_name(operator_registry, captured_playbook) -> None:
    with pytest.raises(PreconditionError):
        connector_provider.enroll(**_base_kwargs(name="nope", expose=("nope/remo",)))
    assert captured_playbook == []


def test_unknown_exposed_host(operator_registry, captured_playbook) -> None:
    with pytest.raises(PreconditionError):
        connector_provider.enroll(**_base_kwargs(expose=("ghost-host/remo",)))
    assert captured_playbook == []


def test_ssm_mode_host_refused(operator_registry, captured_playbook) -> None:
    with pytest.raises(PreconditionError, match="directly reachable"):
        connector_provider.enroll(**_base_kwargs(expose=("aws1/remo",)))
    assert captured_playbook == []


def test_local_host_cannot_be_exposed(operator_registry, captured_playbook) -> None:
    """The local host's address is `localhost`: from the connector that is the
    connector itself (spec 029), so exposing it would mis-target."""
    doc = json.loads((operator_registry / "registry.json").read_text())
    doc["hosts"].append(
        {"type": "local", "name": "local", "host": "localhost", "user": "paul", "access": "direct"}
    )
    (operator_registry / "registry.json").write_text(json.dumps(doc, indent=2) + "\n")
    with pytest.raises(PreconditionError, match="local host"):
        connector_provider.enroll(**_base_kwargs(expose=("local/remo",)))
    assert captured_playbook == []


def test_invalid_project_in_expose(operator_registry, captured_playbook) -> None:
    with pytest.raises(PreconditionError):
        connector_provider.enroll(**_base_kwargs(expose=("lxc1/../etc",)))
    assert captured_playbook == []


def test_run_as_user_root_or_ssm_user_refused(operator_registry, captured_playbook) -> None:
    with pytest.raises(PreconditionError):
        connector_provider.enroll(**_base_kwargs(run_as_user="root"))
    with pytest.raises(PreconditionError):
        connector_provider.enroll(**_base_kwargs(run_as_user="ssm-user"))
    assert captured_playbook == []


def test_remo_version_and_source_mutually_exclusive(operator_registry, captured_playbook) -> None:
    with pytest.raises(PreconditionError):
        connector_provider.enroll(
            **_base_kwargs(remo_version="4.4.0", remo_source="git+https://x@y")
        )
    assert not captured_playbook


def test_missing_release_manifest_stops_before_enrollment(
    operator_registry, captured_playbook, monkeypatch
):
    def fail_lookup(version):
        raise ReleaseLookupError(f"{version} has no manifest")

    monkeypatch.setattr(connector_provider, "get_release_cli_wheel", fail_lookup)
    with pytest.raises(PreconditionError, match="has no manifest"):
        connector_provider.enroll(**_base_kwargs(remo_version="5.0.0"))
    assert not captured_playbook


# ---------------------------------------------------------------------------
# (e) self-target -> localhost
# ---------------------------------------------------------------------------


def test_self_target_uses_localhost(operator_registry, captured_playbook, monkeypatch) -> None:
    _stub_status(monkeypatch)
    connector_provider.enroll(**_base_kwargs(expose=("lxc1/remo",)))

    call = captured_playbook[0]
    payload = call["vars_file_content"]
    registry_doc = json.loads(payload["connector_registry_json"])
    lxc1_entries = [h for h in registry_doc["hosts"] if h["name"] == "lxc1"]
    assert len(lxc1_entries) == 1
    assert lxc1_entries[0]["host"] == "localhost"


# ---------------------------------------------------------------------------
# (f) registry.json is v2, round-trips through core.registry
# ---------------------------------------------------------------------------


def test_registry_json_is_v2_from_core_serializer(
    operator_registry, captured_playbook, monkeypatch
) -> None:
    _stub_status(monkeypatch)
    connector_provider.enroll(
        **_base_kwargs(name="proxmox-1/dev", expose=("proxmox-1/dev/remo",))
    )

    call = captured_playbook[0]
    payload = call["vars_file_content"]
    registry_doc = json.loads(payload["connector_registry_json"])

    assert registry_doc["version"] == 2
    from remo_cli.core.registry import entry_to_known_host

    hosts = [entry_to_known_host(e) for e in registry_doc["hosts"]]
    assert all(h is not None for h in hosts)
    exposed = [h for h in hosts if h is not None and h.name == "proxmox-1/dev"]
    assert len(exposed) == 1
    assert exposed[0].type == "ssh"
    assert exposed[0].ssh_port == 22
    assert exposed[0].ssh_identity == "/var/lib/remo-connector/id_ed25519"


# ---------------------------------------------------------------------------
# (g) exposures split on the LAST '/'
# ---------------------------------------------------------------------------


def test_exposures_split_on_last_slash() -> None:
    parsed = connector_provider.parse_expose(("proxmox-1/dev/remo",))
    assert parsed == {"proxmox-1/dev": ["remo"]}


# ---------------------------------------------------------------------------
# (h) playbook failure -> OperationFailedError; vars file still deleted
# ---------------------------------------------------------------------------


def test_playbook_failure_is_operation_failed_error(operator_registry, monkeypatch) -> None:
    captured: dict = {}

    def _failing_run_playbook(playbook, extra_vars=None, inventory=None, verbose=False):
        del playbook, inventory, verbose
        captured["path"] = _vars_file_path(list(extra_vars or []))
        return 2

    monkeypatch.setattr(connector_provider, "run_playbook", _failing_run_playbook)

    with pytest.raises(OperationFailedError):
        connector_provider.enroll(**_base_kwargs())

    assert not os.path.exists(captured["path"])


# ---------------------------------------------------------------------------
# (i) remo_version default is the running CLI version
# ---------------------------------------------------------------------------


def test_remo_version_default_is_running_version(
    operator_registry, captured_playbook, monkeypatch
) -> None:
    import remo_cli

    _stub_status(monkeypatch)
    connector_provider.enroll(**_base_kwargs(remo_version=None, remo_source=None))

    extra_vars = captured_playbook[0]["extra_vars"]
    assert f"remo_version={remo_cli.__version__}" in extra_vars


# ---------------------------------------------------------------------------
# (j) free-form connection vars travel in the JSON vars file, never as
#     `-e key=value` (ansible-playbook splits key=value on whitespace)
# ---------------------------------------------------------------------------


def test_connection_vars_and_remo_source_travel_in_vars_file(
    operator_registry, captured_playbook, monkeypatch
) -> None:
    import shlex

    from remo_cli.core import ssh as core_ssh

    monkeypatch.setenv("TZ", "UTC")  # build_ssh_opts exports TZ; restore it afterward
    monkeypatch.setattr(core_ssh, "detect_timezone", lambda: "Europe/Berlin")
    _stub_status(monkeypatch)
    connector_provider.enroll(
        **_base_kwargs(remo_source="remo-cli @ git+https://example.invalid/remo@abc")
    )

    call = captured_playbook[0]
    assert not any(
        v.startswith(("remo_ssh_", "remo_source=", "remo_version=")) for v in call["extra_vars"]
    ), call["extra_vars"]
    payload = call["vars_file_content"]
    assert payload["remo_source"] == "remo-cli @ git+https://example.invalid/remo@abc"
    assert payload["remo_ssh_host"] == "10.0.0.12"
    assert payload["remo_ssh_user"] == "remo"
    assert payload["remo_ssh_port"] == "22"
    assert payload["remo_ssh_identity"] == "~/.ssh/k"
    assert shlex.split(payload["remo_ssh_common_args"]) == ["-o", "SendEnv=TZ"]
    exposed = payload["connector_exposed_hosts"]
    assert exposed == [
        {
            "name": "lxc1",
            "address": "localhost",
            "user": "remo",
            "port": "22",
            "identity": "~/.ssh/k",
            "common_args": "-o SendEnv=TZ",
        }
    ]


def test_ssm_connector_host_common_args_round_trip_proxycommand(operator_registry) -> None:
    import shlex

    from remo_cli.core.known_hosts import get_known_hosts

    aws = next(h for h in get_known_hosts() if h.name == "aws1")
    conn = connector_provider._connection_vars(aws)
    args = shlex.split(conn["common_args"])
    assert "ControlMaster=auto" not in " ".join(args)
    proxy = [a for a in args if a.startswith("ProxyCommand=")]
    assert len(proxy) == 1
    assert "start-session" in proxy[0]
    assert conn["host"] == "i-0abc123def"  # the ProxyCommand's %h


def test_unenroll_passes_connection_vars_via_deleted_vars_file(
    operator_registry, captured_playbook, monkeypatch
) -> None:
    monkeypatch.setattr(
        connector_provider.subprocess,
        "run",
        lambda *a, **k: connector_provider.subprocess.CompletedProcess(a, 1, "", ""),
    )
    rc = connector_provider.unenroll("lxc1", purge=True, assume_yes=True, confirm=lambda _p: False)

    assert rc == 0
    call = captured_playbook[0]
    assert call["playbook"] == "ssm_connector_unenroll.yml"
    assert "connector_purge=true" in call["extra_vars"]
    assert not any(v.startswith("remo_ssh_") for v in call["extra_vars"])
    assert call["vars_file_content"]["remo_ssh_host"] == "10.0.0.12"
    assert call["vars_file_content"]["remo_ssh_identity"] == "~/.ssh/k"
    assert not os.path.exists(call["vars_file_path"])


def test_unenroll_without_yes_asks_and_aborts(operator_registry, captured_playbook) -> None:
    from remo_cli.core.errors import UserAbortedError

    with pytest.raises(UserAbortedError):
        connector_provider.unenroll("lxc1", purge=False, assume_yes=False, confirm=lambda _p: False)
    assert captured_playbook == []


# ---------------------------------------------------------------------------
# Spec 037 (US4): install pin — origin gate and version floor (FR-022..FR-024)
# ---------------------------------------------------------------------------


def _forbid_lookup(monkeypatch):
    def _lookup(version):
        raise AssertionError(f"no release lookup expected (asked for {version})")

    monkeypatch.setattr(connector_provider, "get_release_cli_wheel", _lookup)


def _forbid_probe(monkeypatch):
    def _probe(host):
        raise AssertionError("no registration probe expected")

    monkeypatch.setattr(connector_provider, "registration_state", _probe)


@pytest.mark.parametrize("origin_name", ["PYPI", "RECORDED"])
def test_installed_release_defaults_to_its_own_version(
    operator_registry, captured_playbook, monkeypatch, origin_name
) -> None:
    from remo_cli.core import install_record
    from remo_cli.core.install_record import InstallOrigin

    origin = InstallOrigin[origin_name]
    monkeypatch.setattr(connector_provider, "detect_origin", lambda: origin)
    if origin is InstallOrigin.RECORDED:
        record = install_record.InstallRecord(
            repo="r", channel="stable", version="5.0.0", installer="uv",
            extras=(), plugins=(), with_pkg=(), with_url=(), updated_at="t",
        )
        monkeypatch.setattr(connector_provider, "load_record", lambda: (record, None))
    _stub_status(monkeypatch)
    connector_provider.enroll(**_base_kwargs())
    assert "remo_version=5.0.0" in captured_playbook[0]["extra_vars"]


@pytest.mark.parametrize("origin_name", ["SOURCE", "UNKNOWN"])
def test_non_release_origin_refuses_the_default_pin(
    operator_registry, captured_playbook, monkeypatch, origin_name
) -> None:
    from remo_cli.core.install_record import InstallOrigin

    monkeypatch.setattr(connector_provider, "detect_origin", lambda: InstallOrigin[origin_name])
    _forbid_lookup(monkeypatch)
    _forbid_probe(monkeypatch)
    with pytest.raises(PreconditionError) as exc:
        connector_provider.enroll(**_base_kwargs())
    message = str(exc.value)
    assert "not an installed release" in message
    assert "--remo-version X.Y.Z" in message
    # #224: name a release that actually carries the connector, not just a
    # placeholder — a source checkout's own version (4.4.2) never does.
    assert "5.0.0rc4 or newer" in message
    assert "--remo-source 'remo-cli @ git+https://github.com/get2knowio/remo@<ref>'" in message
    assert captured_playbook == []


@pytest.mark.parametrize("origin_name", ["PYPI", "RECORDED"])
@pytest.mark.parametrize("version", ["5.1.0.dev3", "5.1.0a1", "5.1.0b2", "5.1.0+g1234abc", "5.1"])
def test_installed_non_release_version_refuses_the_default_pin(
    operator_registry, captured_playbook, monkeypatch, origin_name, version
) -> None:
    """FR-023: only an exact final or release-candidate version is a release
    to pin; anything else is refused naming both flags, before any lookup."""
    from remo_cli.core import install_record
    from remo_cli.core.install_record import InstallOrigin

    import remo_cli

    monkeypatch.setattr(remo_cli, "__version__", version)
    origin = InstallOrigin[origin_name]
    monkeypatch.setattr(connector_provider, "detect_origin", lambda: origin)
    record = install_record.InstallRecord(
        repo="r", channel="stable", version=version, installer="uv",
        extras=(), plugins=(), with_pkg=(), with_url=(), updated_at="t",
    )
    monkeypatch.setattr(connector_provider, "load_record", lambda: (record, None))
    _forbid_lookup(monkeypatch)
    _forbid_probe(monkeypatch)
    with pytest.raises(PreconditionError) as exc:
        connector_provider.enroll(**_base_kwargs())
    message = str(exc.value)
    assert "not an installed release" in message
    assert "--remo-version X.Y.Z" in message and "--remo-source" in message
    assert captured_playbook == []


def test_recorded_install_of_another_version_refuses(
    operator_registry, captured_playbook, monkeypatch
) -> None:
    """An install record for 5.0.0 while this process runs 5.1.0 (e.g. a
    source checkout run beside an installed remo) is not this release."""
    from remo_cli.core import install_record
    from remo_cli.core.install_record import InstallOrigin

    import remo_cli

    monkeypatch.setattr(remo_cli, "__version__", "5.1.0")
    monkeypatch.setattr(connector_provider, "detect_origin", lambda: InstallOrigin.RECORDED)
    record = install_record.InstallRecord(
        repo="r", channel="stable", version="5.0.0", installer="uv",
        extras=(), plugins=(), with_pkg=(), with_url=(), updated_at="t",
    )
    monkeypatch.setattr(connector_provider, "load_record", lambda: (record, None))
    _forbid_lookup(monkeypatch)
    with pytest.raises(PreconditionError, match="not an installed release"):
        connector_provider.enroll(**_base_kwargs())
    assert captured_playbook == []


def test_explicit_version_works_from_a_source_checkout(
    operator_registry, captured_playbook, monkeypatch
) -> None:
    from remo_cli.core.install_record import InstallOrigin

    monkeypatch.setattr(connector_provider, "detect_origin", lambda: InstallOrigin.SOURCE)
    _stub_status(monkeypatch)
    connector_provider.enroll(**_base_kwargs(remo_version="5.0.1"))
    assert "remo_version=5.0.1" in captured_playbook[0]["extra_vars"]


@pytest.mark.parametrize("version", ["5.0.0rc3", "4.4.2", "4.4.0rc3"])
def test_release_predating_the_contract_is_refused_before_lookup(
    operator_registry, captured_playbook, monkeypatch, version
) -> None:
    _forbid_lookup(monkeypatch)
    _forbid_probe(monkeypatch)
    with pytest.raises(PreconditionError) as exc:
        connector_provider.enroll(**_base_kwargs(remo_version=version))
    message = str(exc.value)
    assert f"Remo {version} predates the connector's verified install contract" in message
    assert "5.0.0rc3" in message and "--remo-source" in message
    assert "--remo-version 5.0.0rc4" in message  # #224: a runnable flag
    assert captured_playbook == []


def test_the_release_named_in_refusals_passes_the_floor(
    operator_registry, captured_playbook, monkeypatch
) -> None:
    """The version a refusal tells the operator to use must not itself be
    refused by the floor (#224): it reaches the release lookup."""
    from remo_cli.core.connector import FIRST_RELEASE_WITH_CONNECTOR_INSTALL_CONTRACT

    looked_up: list[str] = []

    def _lookup(version):
        looked_up.append(version)
        raise AssertionError("stop after the floor")

    monkeypatch.setattr(connector_provider, "get_release_cli_wheel", _lookup)
    _forbid_probe(monkeypatch)
    with pytest.raises(AssertionError, match="stop after the floor"):
        connector_provider.enroll(
            **_base_kwargs(remo_version=FIRST_RELEASE_WITH_CONNECTOR_INSTALL_CONTRACT)
        )
    assert looked_up == [FIRST_RELEASE_WITH_CONNECTOR_INSTALL_CONTRACT]


def test_default_pin_below_the_floor_is_refused(operator_registry, captured_playbook, monkeypatch):
    import remo_cli

    monkeypatch.setattr(remo_cli, "__version__", "4.4.2")
    _forbid_lookup(monkeypatch)
    with pytest.raises(PreconditionError, match="predates"):
        connector_provider.enroll(**_base_kwargs())
    assert captured_playbook == []


def test_malformed_version_is_refused(operator_registry, captured_playbook, monkeypatch):
    _forbid_lookup(monkeypatch)
    with pytest.raises(PreconditionError, match="exact version"):
        connector_provider.enroll(**_base_kwargs(remo_version="latest"))


def test_source_bypasses_origin_and_floor(operator_registry, captured_playbook, monkeypatch):
    from remo_cli.core.install_record import InstallOrigin

    monkeypatch.setattr(connector_provider, "detect_origin", lambda: InstallOrigin.SOURCE)
    _forbid_lookup(monkeypatch)
    _stub_status(monkeypatch)
    connector_provider.enroll(**_base_kwargs(remo_source="remo-cli @ git+https://x/remo@main"))
    payload = captured_playbook[0]["vars_file_content"]
    assert payload["remo_source"] == "remo-cli @ git+https://x/remo@main"
    assert "remo_release_wheel" not in payload


def test_install_comes_only_from_the_release_manifest(
    operator_registry, captured_playbook, monkeypatch
) -> None:
    """Constitution IX: the install is the checksum-pinned GitHub release
    wheel — never a package-index requirement."""
    _stub_status(monkeypatch)
    connector_provider.enroll(**_base_kwargs(remo_version="5.0.1"))
    call = captured_playbook[0]
    payload = call["vars_file_content"]
    wheel = payload["remo_release_wheel"]
    assert wheel["sha256"] == "a" * 64
    flat = json.dumps(payload) + " ".join(call["extra_vars"])
    assert "remo-cli==" not in flat
    assert "pypi" not in flat.lower()


# ---------------------------------------------------------------------------
# Spec 037 (US4): registration probe and the activation code (FR-025..FR-027)
# ---------------------------------------------------------------------------


def _lxc1():
    from remo_cli.core.known_hosts import get_known_hosts

    return next(h for h in get_known_hosts() if h.name == "lxc1")


@pytest.mark.parametrize(
    ("stdout", "state"),
    [("REGISTERED\n", "REGISTERED"), ("UNREGISTERED\n", "UNREGISTERED"), ("  REGISTERED  ", "REGISTERED")],
)
def test_registration_state_maps_the_token(operator_registry, monkeypatch, stdout, state) -> None:
    seen: dict = {}

    def _run(argv, **kwargs):
        seen["argv"] = argv
        seen["kwargs"] = kwargs
        return connector_provider.subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(connector_provider.subprocess, "run", _run)
    host = _lxc1()
    assert REAL_REGISTRATION_STATE(host) is connector_provider.RegistrationState(state)

    from remo_cli.core.host_access import get_host_access

    assert seen["argv"] == get_host_access(host).probe_argv(
        host, connector_provider.REGISTRATION_PROBE_COMMAND
    )
    assert "BatchMode=yes" in seen["argv"] and "ConnectTimeout=10" in seen["argv"]
    assert seen["kwargs"]["stdin"] == connector_provider.subprocess.DEVNULL


def test_probe_command_is_the_contract_text() -> None:
    assert connector_provider.REGISTRATION_PROBE_COMMAND == (
        "if sudo -n true 2>/dev/null; then if sudo -n test -e /var/lib/amazon/ssm/registration; "
        "then echo REGISTERED; else echo UNREGISTERED; fi; else echo NOSUDO; fi"
    )


@pytest.mark.parametrize(
    ("rc", "stdout", "stderr", "expected"),
    [
        (0, "NOSUDO\n", "", "passwordless sudo"),
        (0, "", "", "Cannot determine whether 'lxc1' is registered"),
        (0, "garbage\n", "", "Cannot determine whether 'lxc1' is registered"),
        (0, "REGISTERED\nUNREGISTERED\n", "", "Cannot determine"),
        (255, "", "ssh: connect to host 10.0.0.12 port 22: Connection refused\n", "Connection refused"),
        (1, "REGISTERED\n", "", "Cannot determine"),
    ],
)
def test_registration_state_refuses_anything_else(
    operator_registry, monkeypatch, rc, stdout, stderr, expected
) -> None:
    monkeypatch.setattr(
        connector_provider.subprocess,
        "run",
        lambda argv, **k: connector_provider.subprocess.CompletedProcess(argv, rc, stdout, stderr),
    )
    with pytest.raises(PreconditionError) as exc:
        REAL_REGISTRATION_STATE(_lxc1())
    assert expected in str(exc.value)
    assert "lxc1" in str(exc.value)


@pytest.mark.parametrize(
    "error",
    [connector_provider.subprocess.TimeoutExpired(["ssh"], 30), OSError("ssh: not found")],
)
def test_registration_state_timeout_or_spawn_failure(operator_registry, monkeypatch, error) -> None:
    def _run(argv, **kwargs):
        raise error

    monkeypatch.setattr(connector_provider.subprocess, "run", _run)
    with pytest.raises(PreconditionError, match="Cannot determine whether 'lxc1' is registered"):
        REAL_REGISTRATION_STATE(_lxc1())


def _registered(monkeypatch):
    monkeypatch.setattr(
        connector_provider,
        "registration_state",
        lambda host: connector_provider.RegistrationState.REGISTERED,
    )


def test_registered_rerun_needs_and_writes_no_code(
    operator_registry, captured_playbook, monkeypatch
) -> None:
    _registered(monkeypatch)
    _stub_status(monkeypatch)
    assert connector_provider.enroll(**_base_kwargs(code=None)) == 0
    payload = captured_playbook[0]["vars_file_content"]
    assert "ssm_activation_code" not in payload
    assert not os.path.exists(captured_playbook[0]["vars_file_path"])


def test_code_supplied_for_a_registered_node_is_never_written(
    operator_registry, captured_playbook, monkeypatch
) -> None:
    _registered(monkeypatch)
    _stub_status(monkeypatch)
    connector_provider.enroll(**_base_kwargs(code="SPENTCODE"))
    call = captured_playbook[0]
    assert "SPENTCODE" not in json.dumps(call["vars_file_content"])
    assert "SPENTCODE" not in " ".join(call["extra_vars"])


def test_unregistered_without_a_code_asks_for_a_fresh_activation(
    operator_registry, captured_playbook
) -> None:
    with pytest.raises(PreconditionError) as exc:
        connector_provider.enroll(**_base_kwargs(code=None))
    assert "not registered yet" in str(exc.value)
    assert "single-use" in str(exc.value)
    assert captured_playbook == []


def test_vars_file_deleted_when_the_playbook_raises(operator_registry, monkeypatch) -> None:
    captured: dict = {}

    def _raising(playbook, extra_vars=None, inventory=None, verbose=False):
        captured["path"] = _vars_file_path(list(extra_vars or []))
        raise RuntimeError("boom")

    monkeypatch.setattr(connector_provider, "run_playbook", _raising)
    with pytest.raises(RuntimeError):
        connector_provider.enroll(**_base_kwargs())
    assert not os.path.exists(captured["path"])


@pytest.mark.parametrize(
    "overrides",
    [
        {"activation_id": " "},
        {"region": "nowhere"},
        {"run_as_user": "root"},
        {"remo_version": "5.0.1", "remo_source": "x"},
        {"name": "nope", "expose": ("nope/remo",)},
        {"expose": ("ghost/remo",)},
        {"remo_version": "4.4.2"},
    ],
)
def test_argument_and_pin_refusals_precede_the_probe(
    operator_registry, captured_playbook, monkeypatch, overrides
) -> None:
    _forbid_probe(monkeypatch)
    with pytest.raises(Exception) as exc:
        connector_provider.enroll(**_base_kwargs(**overrides))
    assert "no registration probe expected" not in str(exc.value)
    assert captured_playbook == []
