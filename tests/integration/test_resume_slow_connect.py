"""`remo resume`'s lookup over a slow transport (spec 037 US5, issue #246).

A test-only provider routes the fixture host through a ProxyCommand that
waits 6 s before relaying — longer than the 5 s lookup budget, as connection
setup over SSM often is. A fake ``remo-host`` on the fixture's session PATH
answers the lookup. With the connection made first under its own budget the
lookup succeeds; held to 5 s for connection + lookup together (the pre-037
behavior) it times out.
"""

from __future__ import annotations

import dataclasses
import json
import time

import pytest

from remo_cli.core import resume
from remo_cli.core.provider_registry import ConnectionSpec, SshProxyPlan, temporary_registration
from remo_cli.core.remo_host_client import ZellijState
from remo_cli.models.host import KnownHost
from tests.integration.sshd_fixture import SshdServer, slow_proxy_command
from tests.ssm_provider import SSM_DESCRIPTOR

SLOW_TYPE = "slowlink"
DELAY_S = 6.0
KEY = "0123456789abcdef0123456789abcdef"

#: Set per test: the plan the hook below hands to the SSH layer.
_PLAN: dict[str, SshProxyPlan] = {}


def slow_proxy_hook(host: KnownHost) -> SshProxyPlan | None:
    return _PLAN.get(host.name)


FAKE_REMO_HOST = """\
#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
if args[:2] != ["sessions", "lookup"] or "--key" not in args:
    sys.exit(4)
key = args[args.index("--key") + 1]
print(json.dumps({"protocol_version": 1, "key": key, "project": "A",
                  "recorded_at": 1700000000, "zellij_state": "active"}))
"""


@pytest.fixture
def slow_host(sshd_env: SshdServer, monkeypatch):
    descriptor = dataclasses.replace(
        SSM_DESCRIPTOR,
        type_name=SLOW_TYPE,
        display_name="Slow link",
        connection=ConnectionSpec(
            proxy_hook="tests.integration.test_resume_slow_connect.slow_proxy_hook"
        ),
    )
    host = KnownHost(SLOW_TYPE, "slowbox", "127.0.0.1", sshd_env.user)
    _PLAN[host.name] = SshProxyPlan(
        proxy_command=slow_proxy_command(sshd_env, DELAY_S),
        ssh_target=f"{sshd_env.user}@127.0.0.1",
        extra_opts=("-o", f"Port={sshd_env.port}"),
    )
    monkeypatch.setenv("REMO_SSH_IDENTITY_FILE", str(sshd_env.identity))
    fake = sshd_env.bin_dir / "remo-host"
    fake.write_text(FAKE_REMO_HOST)
    fake.chmod(0o755)
    try:
        with temporary_registration(descriptor):
            yield host
    finally:
        fake.unlink(missing_ok=True)
        _PLAN.pop(host.name, None)


def test_lookup_succeeds_when_connecting_takes_longer_than_the_budget(slow_host):
    started = time.monotonic()
    lookup, status = resume.run_lookup(slow_host, KEY)
    elapsed = time.monotonic() - started
    assert status == "ok"
    assert lookup is not None and lookup.project == "A"
    assert lookup.zellij_state is ZellijState.ACTIVE
    assert DELAY_S <= elapsed < resume.CONNECT_TIMEOUT_S
    # The liveness check that may follow rides the same master: no new delay.
    started = time.monotonic()
    resume.is_project_live(slow_host, "A")
    assert time.monotonic() - started < DELAY_S


def test_without_the_warm_up_the_lookup_times_out(slow_host, monkeypatch):
    """Regression for #246: connection + lookup inside 5 s cannot succeed."""
    monkeypatch.setattr(resume, "warm_connection", lambda host: True)
    assert resume.run_lookup(slow_host, KEY) == (None, "unreachable")


def test_fake_remo_host_speaks_the_protocol():
    """Guard the fixture's own reply against the client's expectations."""
    import subprocess
    import sys

    out = subprocess.run(
        [sys.executable, "-c", FAKE_REMO_HOST, "sessions", "lookup", "--key", KEY, "--json"],
        capture_output=True, text=True, check=True,
    ).stdout
    assert json.loads(out)["key"] == KEY
