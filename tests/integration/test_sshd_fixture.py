"""The real-sshd fixture itself (spec 037 T004): it connects through remo's own
SSH argv builder, and a required-but-missing toolchain fails instead of skipping."""

from __future__ import annotations

import subprocess

import pytest

from remo_cli.core.ssh import build_ssh_base_cmd
from tests.integration import sshd_fixture
from tests.integration.sshd_fixture import SshdServer


def test_remo_argv_reaches_the_fixture_server(sshd_env: SshdServer) -> None:
    argv = build_ssh_base_cmd(sshd_env.host_entry(), extra_opts=["-o", "BatchMode=yes"])
    result = subprocess.run([*argv, "echo", "remo-fixture-ok"], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "remo-fixture-ok"


def test_session_path_puts_the_double_dir_first(sshd_env: SshdServer) -> None:
    double = sshd_env.bin_dir / "remo-fixture-double"
    double.write_text("#!/bin/sh\necho double-found\n")
    double.chmod(0o755)
    result = subprocess.run(
        sshd_env.ssh_argv("remo-fixture-double"), capture_output=True, text=True, timeout=20
    )
    assert result.stdout.strip() == "double-found", result.stderr


def test_missing_tools_skip_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(sshd_fixture.REQUIRE_ENV, raising=False)
    with pytest.raises(pytest.skip.Exception):
        sshd_fixture.require_or_skip(["sshd"])


def test_missing_tools_fail_when_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(sshd_fixture.REQUIRE_ENV, "1")
    with pytest.raises(pytest.fail.Exception, match="sshd"):
        sshd_fixture.require_or_skip(["sshd"])


def test_nothing_missing_is_a_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(sshd_fixture.REQUIRE_ENV, "1")
    sshd_fixture.require_or_skip([])


def test_missing_tools_detects_an_absent_sshd(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sshd_fixture, "find_sshd", lambda: None)
    assert "sshd" in sshd_fixture.missing_tools()
