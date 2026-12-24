"""The real-sshd fixture itself (spec 037 T004): it connects through remo's own
SSH argv builder, and a required-but-missing toolchain fails instead of skipping."""

from __future__ import annotations

import subprocess
from pathlib import Path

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


def test_shell_startup_files_cannot_replace_the_session_path(tmp_path: Path) -> None:
    """#406: a login shell whose startup files rebuild PATH on every start
    (fish's config.fish on a Mac) overrode ``SetEnv PATH=`` and the wrong
    rsync was tested. The startup file of each common shell is pointed at
    one that resets PATH; the double in ``bin_dir`` must still be found."""
    sshd_fixture.require_or_skip(sshd_fixture.missing_tools())
    # The "remote" side gets a home of its own whose startup files reset PATH.
    home = tmp_path / "home"
    reset = "PATH=/usr/bin:/bin\nexport PATH\n"
    (home / ".config" / "fish").mkdir(parents=True)
    (home / ".bashrc").write_text(reset)  # bash run by sshd reads ~/.bashrc
    (home / "bash_env").write_text(reset)  # other non-interactive bash: $BASH_ENV
    (home / ".zshenv").write_text(reset)  # zsh -c reads ~/.zshenv
    (home / ".config" / "fish" / "config.fish").write_text("set -gx PATH /usr/bin /bin\n")
    server = sshd_fixture.start_sshd(
        tmp_path / "sshd",
        session_env={"HOME": str(home), "BASH_ENV": str(home / "bash_env")},
    )
    try:
        double = server.bin_dir / "remo-fixture-double"
        double.write_text("#!/bin/sh\necho double-found\n")
        double.chmod(0o755)
        result = subprocess.run(
            server.ssh_argv("remo-fixture-double"), capture_output=True, text=True, timeout=20
        )
        assert result.stdout.strip() == "double-found", result.stderr
    finally:
        sshd_fixture.stop_sshd(server)


def test_default_session_path_finds_the_workstation_rsync_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both ends of a fixture copy run the same rsync: the far side's PATH
    puts the workstation rsync's directory right after ``bin_dir``."""
    fake = tmp_path / "brew" / "bin"
    fake.mkdir(parents=True)
    (fake / "rsync").write_text("#!/bin/sh\n")
    (fake / "rsync").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake}:/usr/bin:/bin")
    parts = sshd_fixture.default_session_path(tmp_path / "bin").split(":")
    assert parts[:2] == [str(tmp_path / "bin"), str(fake)]
    assert parts[-3:] == ["/usr/local/bin", "/usr/bin", "/bin"]
