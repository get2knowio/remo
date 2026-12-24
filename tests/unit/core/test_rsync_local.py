"""The local rsync check behind ``remo cp`` (#404).

Fake ``rsync`` programs on ``PATH`` print a version and record every call, so
these tests see exactly what would have been run — and that nothing but
``--version`` runs when the rsync is refused.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from remo_cli.core import rsync
from remo_cli.core.errors import LocalRsyncError
from remo_cli.core.rsync import (
    LocalRsync,
    build_rsync_argv,
    classify_rsync_version,
    local_rsync,
    transfer,
)

OPENRSYNC = "openrsync: protocol version 29\nrsync version 2.6.9 compatible\n"
GNU_328 = "rsync  version 3.2.8  protocol version 31\nCopyright (C) 1996-2024 by Andrew Tridgell\n"
GNU_324 = "rsync  version 3.2.4  protocol version 31\n"
GNU_323 = "rsync  version 3.2.3  protocol version 31\n"
GNU_313 = "rsync  version 3.1.3  protocol version 31\n"
GNU_269 = "rsync  version 2.6.9  protocol version 29\n"


@pytest.fixture(autouse=True)
def fresh_probe_cache(monkeypatch):
    monkeypatch.setattr(rsync, "_PROBES", {})


def _fake_rsync(bin_dir: Path, version_text: str) -> Path:
    """An ``rsync`` that prints *version_text* for ``--version`` and logs
    every call (argv and ``RSYNC_OLD_ARGS``) as one JSON line."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    log = bin_dir / "calls.jsonl"
    script = bin_dir / "rsync"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"with open({str(log)!r}, 'a') as f:\n"
        "    f.write(json.dumps({'argv': sys.argv[1:],"
        " 'old_args': os.environ.get('RSYNC_OLD_ARGS')}) + '\\n')\n"
        "if sys.argv[1:] == ['--version']:\n"
        f"    sys.stdout.write({version_text!r})\n"
        "sys.exit(0)\n"
    )
    script.chmod(0o755)
    return log


def _calls(log: Path) -> list[dict]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


@pytest.fixture
def path_with(monkeypatch, tmp_path):
    """Put a fake rsync, and nothing else, on PATH."""

    def install(version_text: str) -> Path:
        bin_dir = tmp_path / "bin"
        log = _fake_rsync(bin_dir, version_text)
        monkeypatch.setenv("PATH", str(bin_dir))
        return log

    return install


class TestClassify:
    def test_openrsync_is_refused_naming_brew(self):
        with pytest.raises(LocalRsyncError) as err:
            classify_rsync_version(OPENRSYNC)
        message = str(err.value)
        assert "brew install rsync" in message
        assert "\n" not in message

    @pytest.mark.parametrize(
        "text",
        [GNU_324, GNU_328, "rsync  version v3.2.7  protocol version 31\n",
         "rsync  version 3.4.1  protocol version 32\n"],
    )
    def test_gnu_324_and_newer_need_nothing_added(self, text):
        assert classify_rsync_version(text).extra_args == ()

    @pytest.mark.parametrize("text", [GNU_323, GNU_313, "rsync  version 3.0.0  protocol version 30\n"])
    def test_gnu_300_to_323_get_protect_args(self, text):
        assert classify_rsync_version(text).extra_args == ("--protect-args",)

    @pytest.mark.parametrize("text", [GNU_269, "", "some-other-sync 1.0\n"])
    def test_older_or_unrecognised_is_refused(self, text):
        with pytest.raises(LocalRsyncError) as err:
            classify_rsync_version(text)
        assert "GNU rsync 3.0.0 or newer" in str(err.value)
        assert "brew install rsync" in str(err.value)


class TestProbe:
    def test_missing_rsync(self, monkeypatch, tmp_path):
        monkeypatch.setenv("PATH", str(tmp_path / "empty"))
        with pytest.raises(LocalRsyncError, match="rsync is not installed"):
            local_rsync()

    def test_probe_runs_once_per_invocation(self, path_with):
        log = path_with(GNU_328)
        assert local_rsync() == LocalRsync((3, 2, 8))
        assert local_rsync() == LocalRsync((3, 2, 8))
        assert _calls(log) == [{"argv": ["--version"], "old_args": None}]

    def test_openrsync_probe_is_refused(self, path_with):
        path_with(OPENRSYNC)
        with pytest.raises(LocalRsyncError, match="brew install rsync"):
            local_rsync()


class TestTransfer:
    OPTS = ["-o", "BatchMode=yes"]
    TARGET = "remo@203.0.113.9"

    def test_openrsync_is_refused_before_any_transfer(self, path_with, tmp_path, capsys):
        log = path_with(OPENRSYNC)
        rc = transfer(self.OPTS, self.TARGET, [str(tmp_path / "a")], f"{self.TARGET}:/d sp/")
        assert rc == 1
        assert "brew install rsync" in capsys.readouterr().err
        assert [c["argv"] for c in _calls(log)] == [["--version"]]

    def test_gnu_324_plus_runs_the_unchanged_argv(self, path_with, tmp_path, monkeypatch):
        log = path_with(GNU_328)
        monkeypatch.setenv("RSYNC_OLD_ARGS", "1")
        sources = [str(tmp_path / "a")]
        dest = f"{self.TARGET}:/d sp/"
        assert transfer(self.OPTS, self.TARGET, sources, dest) == 0
        expected = build_rsync_argv(self.OPTS, sources, dest, recursive=False, progress=False)
        calls = _calls(log)
        assert [c["argv"] for c in calls] == [["--version"], expected[1:]]
        assert "--protect-args" not in expected
        # RSYNC_OLD_ARGS would turn off rsync's own protection of host paths.
        assert calls[1]["old_args"] is None

    def test_gnu_323_gets_protect_args(self, path_with, tmp_path):
        log = path_with(GNU_323)
        sources = [f"{self.TARGET}:/d sp/a b"]
        dest = str(tmp_path)
        assert transfer(self.OPTS, self.TARGET, sources, dest, progress=True) == 0
        argv = _calls(log)[1]["argv"]
        assert argv == build_rsync_argv(
            self.OPTS, sources, dest, recursive=False, progress=True,
            extra_args=("--protect-args",),
        )[1:]
        assert argv.index("--protect-args") < argv.index("--")

    def test_old_gnu_is_refused_before_any_transfer(self, path_with, tmp_path, capsys):
        log = path_with(GNU_269)
        rc = transfer(self.OPTS, self.TARGET, [f"{self.TARGET}:/x"], str(tmp_path))
        assert rc == 1
        assert "GNU rsync 3.0.0 or newer" in capsys.readouterr().err
        assert [c["argv"] for c in _calls(log)] == [["--version"]]
