"""Unit tests for remo.core.rsync module."""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock

import pytest

from remo_cli.core.rsync import LocalRsync, transfer


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def modern_local_rsync(mocker):
    """These tests mock subprocess.run for the transfer itself, so the local
    rsync check is answered here: a GNU rsync that protects host paths by
    default (the check has its own tests in test_rsync_local.py)."""
    return mocker.patch(
        "remo_cli.core.rsync.local_rsync", return_value=LocalRsync((3, 2, 8))
    )


@pytest.fixture
def basic_ssh_opts():
    """Minimal SSH options list."""
    return ["-o", "StrictHostKeyChecking=no"]


@pytest.fixture
def ssh_target():
    return "remo@5.6.7.8"


def _fake_popen(mocker, stdout: bytes = b"", returncode: int = 0, stderr: bytes = b""):
    """A Popen stand-in whose stdout/stderr pipes yield the given bytes."""
    import io
    import os

    read_fd, write_fd = os.pipe()
    os.write(write_fd, stdout)
    os.close(write_fd)
    process = MagicMock()
    process.stdout = os.fdopen(read_fd, "rb")
    process.stderr = io.BytesIO(stderr)
    process.wait.return_value = returncode
    process.__enter__.return_value = process
    process.__exit__.return_value = False
    return mocker.patch("remo_cli.core.rsync.subprocess.Popen", return_value=process)


# ---------------------------------------------------------------------------
# transfer() - command construction
# ---------------------------------------------------------------------------


class TestTransferCommandBuilding:
    """Tests for how transfer() constructs the rsync command."""

    def test_basic_transfer_builds_correct_command(
        self, mocker, basic_ssh_opts, ssh_target, tmp_path
    ):
        """A basic transfer builds rsync -az with correct -e ssh options."""
        mock_run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        mock_run.return_value = MagicMock(returncode=0, stdout=b"", stderr=b"")

        sources = [f"{ssh_target}:/home/remo/file.txt"]
        dest = str(tmp_path / "file.txt")

        rc = transfer(basic_ssh_opts, ssh_target, sources, dest)

        assert rc == 0
        mock_run.assert_called_once()
        cmd = mock_run.call_args[0][0]

        # First two args are rsync -az
        assert cmd[0] == "rsync"
        assert "-az" in cmd

        # -e option contains quoted SSH opts
        e_index = cmd.index("-e")
        e_value = cmd[e_index + 1]
        assert e_value.startswith("ssh")
        assert '"-o"' in e_value
        assert '"StrictHostKeyChecking=no"' in e_value

        # Sources and dest are at the end
        assert cmd[-2] == sources[0]
        assert cmd[-1] == dest

    def test_paths_follow_end_of_options(self, mocker, basic_ssh_opts, ssh_target):
        """A local path starting with ``-`` (``--rsh=CMD`` from a glob) must
        never be parsed as an rsync option: every path follows ``--``."""
        mock_run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        mock_run.return_value = MagicMock(returncode=0, stdout=b"", stderr=b"")

        transfer(basic_ssh_opts, ssh_target, ["--rsh=touch x", "-v"], f"{ssh_target}:/d/")

        cmd = mock_run.call_args[0][0]
        assert cmd[-4:] == ["--", "--rsh=touch x", "-v", f"{ssh_target}:/d/"]
        assert cmd.index("--") > cmd.index("-e") + 1

    def test_recursive_relies_on_archive_mode(self, mocker, basic_ssh_opts, ssh_target, tmp_path):
        """recursive=True: ``-a`` already recurses, so neither a redundant
        ``-r`` nor ``--no-recursive`` appears (spec 037 research R6)."""
        mock_run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        mock_run.return_value = MagicMock(returncode=0, stdout=b"", stderr=b"")

        sources = ["/local/dir"]
        dest = f"{ssh_target}:/remote/dir"

        transfer(basic_ssh_opts, ssh_target, sources, dest, recursive=True)

        cmd = mock_run.call_args[0][0]
        assert "-r" not in cmd
        assert "--no-recursive" not in cmd

    def test_no_recursive_flag_when_false(self, mocker, basic_ssh_opts, ssh_target, tmp_path):
        """recursive=False turns off the recursion ``-a`` implies (the
        pre-037 argv copied a remote directory without -r)."""
        mock_run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        mock_run.return_value = MagicMock(returncode=0, stdout=b"", stderr=b"")

        sources = ["/local/file.txt"]
        dest = f"{ssh_target}:/remote/file.txt"

        transfer(basic_ssh_opts, ssh_target, sources, dest, recursive=False)

        cmd = mock_run.call_args[0][0]
        assert "-r" not in cmd
        assert "--no-recursive" in cmd

    def test_ownership_is_never_recreated(self, mocker, basic_ssh_opts, ssh_target):
        mock_run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        mock_run.return_value = MagicMock(returncode=0, stdout=b"", stderr=b"")

        transfer(basic_ssh_opts, ssh_target, ["/src"], "/dst")

        cmd = mock_run.call_args[0][0]
        assert cmd[:4] == ["rsync", "-az", "--no-owner", "--no-group"]

    def test_progress_flag_adds_progress(self, mocker, basic_ssh_opts, ssh_target, tmp_path):
        """When progress=True, --progress is added to rsync command."""
        popen = _fake_popen(mocker)

        sources = ["/local/file.txt"]
        dest = f"{ssh_target}:/remote/file.txt"

        transfer(basic_ssh_opts, ssh_target, sources, dest, progress=True)

        cmd = popen.call_args[0][0]
        assert "--progress" in cmd

    def test_no_progress_flag_when_false(self, mocker, basic_ssh_opts, ssh_target, tmp_path):
        """When progress=False, no --progress flag appears."""
        mock_run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        mock_run.return_value = MagicMock(returncode=0, stdout=b"", stderr=b"")

        sources = ["/local/file.txt"]
        dest = f"{ssh_target}:/remote/file.txt"

        transfer(basic_ssh_opts, ssh_target, sources, dest, progress=False)

        cmd = mock_run.call_args[0][0]
        assert "--progress" not in cmd


# ---------------------------------------------------------------------------
# transfer() - return codes
# ---------------------------------------------------------------------------


class TestTransferReturnCodes:
    """Tests for transfer() exit code handling."""

    def test_returns_zero_on_success(self, mocker, basic_ssh_opts, ssh_target):
        """Returns 0 when rsync succeeds."""
        mock_run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        mock_run.return_value = MagicMock(returncode=0, stdout=b"", stderr=b"")

        rc = transfer(basic_ssh_opts, ssh_target, ["/src"], "/dst")

        assert rc == 0

    def test_returns_nonzero_on_failure(self, mocker, basic_ssh_opts, ssh_target):
        """Returns non-zero exit code when rsync fails."""
        mock_run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        mock_run.return_value = MagicMock(returncode=23, stdout=b"", stderr=b"")

        rc = transfer(basic_ssh_opts, ssh_target, ["/src"], "/dst")

        assert rc == 23

    def test_handles_file_not_found_error(self, mocker, basic_ssh_opts, ssh_target):
        """When rsync is not installed (FileNotFoundError), returns 1."""
        mock_run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        mock_run.side_effect = FileNotFoundError("No such file or directory: 'rsync'")
        mocker.patch("remo_cli.core.rsync.print_error")

        rc = transfer(basic_ssh_opts, ssh_target, ["/src"], "/dst")

        assert rc == 1


# ---------------------------------------------------------------------------
# transfer() - progress mode stdout handling
# ---------------------------------------------------------------------------


class TestTransferProgressMode:
    """stdout handling: streamed live with --progress, captured otherwise —
    and scanned for skipped directories either way (spec 037 R6)."""

    def test_progress_mode_streams_stdout(self, mocker, basic_ssh_opts, ssh_target, capsysbinary):
        """With progress=True rsync's stdout reaches the terminal as it arrives."""
        _fake_popen(mocker, stdout=b"file.txt\r 50%\r100%\n")

        rc = transfer(basic_ssh_opts, ssh_target, ["/src"], "/dst", progress=True)

        assert rc == 0
        assert b"file.txt\r 50%\r100%\n" in capsysbinary.readouterr().out

    def test_progress_mode_still_detects_skipped_directories(
        self, mocker, basic_ssh_opts, ssh_target, capsys
    ):
        _fake_popen(mocker, stdout=b"skipping directory logs\n")

        rc = transfer(basic_ssh_opts, ssh_target, ["/logs"], "/dst", progress=True)

        assert rc == 1
        assert "'logs' is a directory: use -r" in capsys.readouterr().err

    def test_non_progress_mode_captures_stdout(self, mocker, basic_ssh_opts, ssh_target):
        """With progress=False stdout is captured (to be scanned), not shown."""
        mock_run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        mock_run.return_value = MagicMock(returncode=0, stdout=b"", stderr=b"")

        transfer(basic_ssh_opts, ssh_target, ["/src"], "/dst", progress=False)

        kwargs = mock_run.call_args[1]
        assert kwargs.get("stdout") == subprocess.PIPE


# ---------------------------------------------------------------------------
# transfer() - multiple sources
# ---------------------------------------------------------------------------


class TestTransferMultipleSources:
    """Tests for multi-source transfers."""

    def test_multiple_sources_all_included(self, mocker, basic_ssh_opts, ssh_target):
        """All source paths are included in the rsync command."""
        mock_run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        mock_run.return_value = MagicMock(returncode=0, stdout=b"", stderr=b"")

        sources = ["/local/a.txt", "/local/b.txt", "/local/c.txt"]
        dest = f"{ssh_target}:/remote/"

        transfer(basic_ssh_opts, ssh_target, sources, dest)

        cmd = mock_run.call_args[0][0]
        # All sources should appear in the command before the destination
        for src in sources:
            assert src in cmd
        # Destination is last
        assert cmd[-1] == dest


# ---------------------------------------------------------------------------
# rsync_e_command() - the -e string rsync splits itself (spec 037 R7)
# ---------------------------------------------------------------------------


def rsync_split(command: str) -> list[str]:
    """rsync's documented ``-e`` splitting (rsync(1) ``--rsh``): spaces
    separate arguments, single or double quotes group, and a doubled quote
    inside a quoted string is one literal quote. No backslash escapes."""
    args: list[str] = []
    current: str | None = None
    in_quote: str | None = None
    i = 0
    while i < len(command):
        char = command[i]
        if in_quote is None and char == " ":
            if current is not None:
                args.append(current)
                current = None
            i += 1
            continue
        if current is None:
            current = ""
        if char in "'\"":
            if in_quote is None:
                in_quote = char
                i += 1
                continue
            if char == in_quote:
                if i + 1 < len(command) and command[i + 1] == in_quote:
                    current += char
                    i += 2
                    continue
                in_quote = None
                i += 1
                continue
        current += char
        i += 1
    if current is not None:
        args.append(current)
    return args


EC2_PROXY = (
    "ProxyCommand=env AWS_PROFILE='team dev' aws ssm start-session --region us-west-2"
    " --target %h --document-name AWS-StartSSHSession --parameters 'portNumber=%p'"
)

E_CORPUS = [
    ["-o", "StrictHostKeyChecking=no"],
    ["-o", "UserKnownHostsFile=/plain/known_hosts"],
    # build_ssh_opts wraps a known_hosts path containing whitespace like this:
    ["-o", 'UserKnownHostsFile="/dir with space/known_hosts"'],
    ["-o", 'UserKnownHostsFile="/a "quoted" dir/kh"'],
    ["-o", EC2_PROXY],
    ["-o", "IdentityFile=/k/id rsa", "-o", "Port=2222", "-o", "IdentitiesOnly=yes"],
    ["-o", "SetEnv=A='x y' B=\"z\""],
    ["-o", "ControlPath=~/.ssh/remo-%r@%h-%p"],
    [""],
]


class TestRsyncECommand:
    @pytest.mark.parametrize("opts", E_CORPUS)
    def test_round_trips_through_rsync_splitting(self, opts):
        from remo_cli.core.rsync import rsync_e_command

        assert rsync_split(rsync_e_command(opts)) == ["ssh", *opts]

    def test_pre_037_builder_broke_on_a_double_quote(self):
        """Regression: the old builder wrapped each option in quotes without
        doubling inner ones, so ssh received a split argument."""
        opts = ["-o", 'UserKnownHostsFile="/dir with space/known_hosts"']
        old = "ssh" + "".join(f' "{opt}"' for opt in opts)
        assert rsync_split(old) != ["ssh", *opts]

    def test_transfer_uses_it(self, mocker, ssh_target):
        from remo_cli.core.rsync import rsync_e_command

        opts = ["-o", 'UserKnownHostsFile="/a b/kh"']
        mock_run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        mock_run.return_value = MagicMock(returncode=0, stdout=b"", stderr=b"")
        transfer(opts, ssh_target, ["/src"], "/dst")
        cmd = mock_run.call_args[0][0]
        assert cmd[cmd.index("-e") + 1] == rsync_e_command(opts)


# ---------------------------------------------------------------------------
# Non-recursive copies of a directory (spec 037 R6, POSIX cp semantics)
# ---------------------------------------------------------------------------


class TestSkippedDirectories:
    def _run(self, mocker, stdout: bytes, rc: int = 0):
        mock_run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        mock_run.return_value = MagicMock(returncode=rc, stdout=stdout, stderr=b"")
        return mock_run

    def test_each_skipped_directory_is_named_and_exit_is_nonzero(
        self, mocker, ssh_target, capsys
    ):
        self._run(mocker, b"skipping directory a\nfile.txt\nskipping directory b c\n")
        rc = transfer([], ssh_target, [f"{ssh_target}:a", f"{ssh_target}:b c"], "/dst")
        err = capsys.readouterr().err
        assert rc == 1
        assert "'a' is a directory: use -r to copy directories" in err
        assert "'b c' is a directory: use -r to copy directories" in err
        assert "Transfer failed" not in err

    def test_trailing_slash_source_is_named_not_dot(self, mocker, ssh_target, capsys):
        self._run(mocker, b"skipping directory .\n")
        rc = transfer([], ssh_target, [f"{ssh_target}:/srv/site/"], "/dst")
        assert rc == 1
        assert "'/srv/site/' is a directory" in capsys.readouterr().err

    def test_rsync_failure_code_is_kept(self, mocker, ssh_target, capsys):
        self._run(mocker, b"skipping directory a\n", rc=23)
        assert transfer([], ssh_target, ["a"], "/dst") == 23

    def test_no_skip_line_means_success(self, mocker, ssh_target, capsys):
        self._run(mocker, b"file.txt\n")
        assert transfer([], ssh_target, ["file.txt"], "/dst") == 0
        assert capsys.readouterr().err == ""

    def test_a_file_named_like_the_message_is_not_a_skip(self, mocker, ssh_target):
        """Only rsync's own line counts, not a file listing that merely
        contains the phrase."""
        self._run(mocker, b"notes/skipping directory x.txt\n")
        assert transfer([], ssh_target, ["notes"], "/dst") == 0


# ---------------------------------------------------------------------------
# Failure hints (spec 037 R9)
# ---------------------------------------------------------------------------


class TestFailureHints:
    @pytest.mark.parametrize(
        ("rc", "stderr", "expected"),
        [
            (12, "bash: line 1: rsync: command not found", "rsync is missing on devbox"),
            (127, "sh: 1: rsync: not found", "rsync is missing on devbox"),
            (
                23,
                'rsync: [sender] change_dir "/nope" failed: No such file or directory (2)',
                "A source path does not exist",
            ),
            (
                23,
                'rsync: [Receiver] mkdir "/a/b/c" failed: No such file or directory (2)',
                "The destination directory does not exist",
            ),
            (23, 'rsync: [receiver] mkstemp "/root/x" failed: Permission denied (13)',
             "Permission denied at the destination"),
            (255, "ssh: connect to host 10.0.0.5 port 22: Connection refused",
             "check that 'remo shell devbox' works"),
            # An SSH authentication refusal is a connection failure, not a
            # destination permission problem (review finding).
            (255, "remo@10.0.0.5: Permission denied (publickey).",
             "check that 'remo shell devbox' works"),
            (23, 'rsync: [Receiver] mkdir "/root/new" failed: Permission denied (13)',
             "Permission denied at the destination"),
            (3, 'rsync: [Receiver] ERROR: cannot stat destination "/f/sub/": Not a directory (20)',
             "is a file, not a directory"),
        ],
    )
    def test_recognised_failures_get_one_hint(self, mocker, ssh_target, capsys, rc, stderr, expected):
        mocker.patch(
            "remo_cli.core.rsync.subprocess.run",
            return_value=MagicMock(returncode=rc, stdout=b"", stderr=(stderr + "\n").encode()),
        )
        assert transfer([], ssh_target, ["/src"], "/dst", host_label="devbox") == rc
        err = capsys.readouterr().err
        assert "Transfer failed." in err
        assert stderr in err  # rsync's own words are still shown
        assert sum(expected in line for line in err.splitlines()) == 1
        hints = ("rsync is missing", "SSH connection failed", "Permission denied at",
                 "does not exist", "not a directory: check", "could not use a source")
        assert sum(any(h in line for h in hints) for line in err.splitlines()
                   if not line.startswith(stderr[:20])) == 1

    # Exit 12 with ssh's own failure text: rsync raced ssh's exit (#406,
    # measured 12 of 80 tries with GNU rsync 3.5.2 on macOS). Each sample is
    # ssh's line as captured, then rsync's own trailer for that race.
    _RACE_TRAILER = (
        "rsync: connection unexpectedly closed (0 bytes received so far) [sender]\n"
        "rsync error: error in rsync protocol data stream (code 12) at io.c(232) "
        "[sender=3.5.2]"
    )

    @pytest.mark.parametrize(
        "ssh_line",
        [
            "ssh: connect to host 10.0.0.5 port 22: Connection refused",
            "ssh: connect to host 10.0.0.5 port 22: Operation timed out",
            "ssh: connect to host 10.0.0.5 port 22: Connection timed out",
            "ssh: Could not resolve hostname devbox.invalid: "
            "nodename nor servname provided, or not known",
            "remo@10.0.0.5: Permission denied (publickey).",
            "remo@10.0.0.5: Permission denied (publickey,password,keyboard-interactive).",
            "Host key verification failed.",
            "kex_exchange_identification: read: Connection reset by peer",
            "Connection closed by 10.0.0.5 port 22",
        ],
    )
    def test_exit_12_with_ssh_failure_text_gets_the_ssh_hint(
        self, mocker, ssh_target, capsys, ssh_line
    ):
        stderr = f"{ssh_line}\n{self._RACE_TRAILER}"
        mocker.patch(
            "remo_cli.core.rsync.subprocess.run",
            return_value=MagicMock(returncode=12, stdout=b"", stderr=(stderr + "\n").encode()),
        )
        assert transfer([], ssh_target, ["/src"], "/dst", host_label="devbox") == 12
        err = capsys.readouterr().err
        assert ssh_line in err
        assert "SSH connection failed (exit 12): check that 'remo shell devbox' works" in err
        assert "Permission denied at the destination" not in err

    def test_exit_12_without_ssh_text_is_not_an_ssh_failure(self):
        """A protocol error on exit 12 (no ssh words) gets no SSH hint, and
        rsync's own numeric "Permission denied (13)" stays a destination one."""
        from remo_cli.core.rsync import failure_hint

        assert failure_hint(12, self._RACE_TRAILER, "h") is None
        hint = failure_hint(
            12, 'rsync: [Receiver] mkstemp "/root/x" failed: Permission denied (13)', "h"
        )
        assert hint == "Permission denied at the destination: check the path and its owner"

    def test_ssh_text_on_other_exit_codes_keeps_their_meaning(self):
        """Only exit 12 is ambiguous; ssh-looking text under exit 23 is not
        taken as a connection failure."""
        from remo_cli.core.rsync import failure_hint

        hint = failure_hint(23, "rsync: read errors mapping \"/x\": Connection timed out", "h")
        assert hint is None or "SSH connection failed" not in hint

    def test_exit_3_gets_a_hint_even_when_rsync_said_nothing(self, mocker, ssh_target, capsys):
        """rsync can lose the receiver's reason in a race (measured 2/60 under
        load); the exit-3 hint must not depend on it."""
        mocker.patch(
            "remo_cli.core.rsync.subprocess.run",
            return_value=MagicMock(returncode=3, stdout=b"", stderr=b""),
        )
        assert transfer([], ssh_target, ["/src"], "/dst", host_label="devbox") == 3
        err = capsys.readouterr().err
        assert "Transfer failed." in err
        assert "rsync could not use a source or destination path (exit 3)" in err

    def test_unknown_failure_has_no_hint(self, mocker, ssh_target, capsys):
        from remo_cli.core.rsync import failure_hint

        assert failure_hint(5, "rsync error: error starting client-server protocol", "h") is None
        assert failure_hint(0, "Permission denied", "h") is None

    def test_command_not_found_needs_the_matching_exit_code(self):
        from remo_cli.core.rsync import failure_hint

        hint = failure_hint(23, "foo: command not found", "h")
        assert hint is None or "rsync is missing" not in hint

    def test_hint_without_a_host_label(self):
        from remo_cli.core.rsync import failure_hint

        assert "the remote host" in failure_hint(127, "rsync: not found", None)
        assert "'remo shell'" in failure_hint(255, "", None)


class TestStderrCapture:
    def test_stderr_is_read_from_a_pipe(self, mocker, ssh_target):
        """A pipe is read to EOF, so a message ssh relays after rsync exits
        is not lost (a temp file read at rsync's exit could come up empty)."""
        run = mocker.patch("remo_cli.core.rsync.subprocess.run")
        run.return_value = MagicMock(returncode=0, stdout=b"", stderr=b"")
        transfer([], ssh_target, ["/src"], "/dst")
        assert run.call_args.kwargs["stderr"] == subprocess.PIPE

    def test_progress_mode_reports_stderr(self, mocker, ssh_target, capsys):
        _fake_popen(mocker, stdout=b"", returncode=23, stderr=b"rsync: oops No such file or directory\n")
        assert transfer([], ssh_target, ["/src"], "/dst", progress=True) == 23
        err = capsys.readouterr().err
        assert "rsync: oops" in err
        assert "A source path does not exist" in err
