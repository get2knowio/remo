"""Shared helpers for the tests that run a real tmux (spec 033).

Every server these helpers start lives on a private socket in a short temp
folder (``/tmp/rt...``; pytest's ``tmp_path`` can exceed the socket path limit)
and is killed in teardown. Nothing here touches tmux's default socket, a real
project, a container engine or a remo session.

tmux is required: a missing or too old tmux FAILS the test (CI installs it)
rather than skipping it, per Constitution VI.
"""

from __future__ import annotations

import fcntl
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import jinja2
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TMUX_TEMPLATES = REPO_ROOT / "ansible" / "roles" / "tmux" / "templates"


def require_tmux() -> str:
    path = shutil.which("tmux")
    if path is None:
        pytest.fail("tmux (3.4 or later) is required by this test and is not installed; CI installs it")
    out = subprocess.run([path, "-V"], capture_output=True, text=True, check=False).stdout
    m = re.match(r"tmux [^0-9]*(\d+)\.(\d+)", out)
    if m is None or (int(m[1]), int(m[2])) < (3, 4):
        pytest.fail(f"tmux 3.4 or later is required by this test, found {out.strip()!r}")
    return path


def render_template(name: str, **variables: object) -> str:
    env = jinja2.Environment(keep_trailing_newline=True, undefined=jinja2.StrictUndefined)
    return env.from_string((TMUX_TEMPLATES / name).read_text(encoding="utf-8")).render(**variables)


def make_tools(root: Path, *, tmux: str | None = None) -> Path:
    """A container-tools folder: tmux.conf, remo-term and a tmux binary."""
    tools = root / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    (tools / "tmux.conf").write_text(render_template("tmux.conf.j2"), encoding="utf-8")
    term = tools / "remo-term"
    term.write_text(render_template("remo-term.sh.j2"), encoding="utf-8")
    term.chmod(0o755)
    link = tools / "tmux"
    if not link.exists():
        link.symlink_to(tmux or require_tmux())
    return tools


@contextmanager
def short_dir() -> Iterator[Path]:
    """A short private folder under /tmp (socket paths have a length limit)."""
    d = Path(tempfile.mkdtemp(prefix="rt", dir="/tmp"))
    d.chmod(0o700)
    try:
        yield d
    finally:
        # Kill any server on a socket here, whatever the test did.
        for sock in d.rglob("*.sock"):
            subprocess.run([require_tmux(), "-S", str(sock), "kill-server"], capture_output=True, check=False)
        for sock in d.rglob("s"):
            if sock.is_socket():
                subprocess.run([require_tmux(), "-S", str(sock), "kill-server"], capture_output=True, check=False)
        shutil.rmtree(d, ignore_errors=True)


def wait_for(cond: Callable[[], bool], timeout: float = 10.0, what: str | Callable[[], str] = "condition") -> None:
    """Poll until cond() holds; ``what`` may be a callable, to report state seen at the deadline."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return
        time.sleep(0.05)
    raise AssertionError(f"timed out after {timeout}s waiting for {what() if callable(what) else what}")


class PtyClient:
    """A command run on a pseudo-terminal, so a real tmux client can attach.

    The test types into it (``send``) the way a person would, and the bytes go
    through tmux's key tables. The pty is the test's own, never a real
    terminal.
    """

    def __init__(self, argv: list[str], *, env: dict[str, str], rows: int = 30, cols: int = 100) -> None:
        self.output = bytearray()
        pid, fd = pty.fork()
        if pid == 0:  # pragma: no cover - child
            os.execvpe(argv[0], argv, env)
        self.pid = pid
        self.fd = fd
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        self._alive = True
        self._status: int | None = None
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _pump(self) -> None:
        while True:
            try:
                r, _, _ = select.select([self.fd], [], [], 0.1)
                if not r:
                    if self._reaped():
                        return
                    continue
                data = os.read(self.fd, 65536)
            except OSError:
                return
            if not data:
                return
            self.output.extend(data)

    def _reaped(self) -> bool:
        if self._status is not None:
            return True
        try:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
        except ChildProcessError:
            self._status = -1
            return True
        if pid:
            self._status = os.waitstatus_to_exitcode(status)
            return True
        return False

    def send(self, data: bytes) -> None:
        os.write(self.fd, data)

    def resize(self, rows: int, cols: int) -> None:
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        os.kill(self.pid, signal.SIGWINCH)

    def wait_exit(self, timeout: float = 10.0) -> int:
        wait_for(self._reaped, timeout, "the client to exit")
        assert self._status is not None
        return self._status

    def close(self) -> None:
        if self._status is None:
            try:
                os.kill(self.pid, signal.SIGHUP)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + 5
            while not self._reaped() and time.monotonic() < deadline:
                time.sleep(0.05)
            if self._status is None:
                try:
                    os.kill(self.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                self._reaped()
        try:
            os.close(self.fd)
        except OSError:
            pass


class ControlClient:
    """A tmux control-mode client (``tmux -C``) of a given size: commands in,
    their output out. Never a real terminal."""

    def __init__(self, tmux: str, sock: Path, target: str, size: tuple[int, int] | None = None) -> None:
        self.proc = subprocess.Popen(
            [tmux, "-S", str(sock), "-C", "attach", "-t", target],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        self._pending = b""
        if size is not None:
            self.resize(*size)
        else:
            self.cmd("display -p ready")

    def resize(self, width: int, height: int) -> None:
        self.cmd(f"refresh-client -C {width}x{height}")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self.cmd("display -p '#{client_width}'").strip() == str(width):
                return
            time.sleep(0.05)
        raise AssertionError(f"the control client did not take size {width}x{height}")

    def cmd(self, text: str, timeout: float = 10.0) -> str:
        """Run one tmux command; return its output lines (control-mode
        notifications and %begin/%end framing removed). A sentinel command
        marks where the answer ends."""
        assert self.proc.stdin is not None and self.proc.stdout is not None
        sentinel = "@@END@@"
        self.proc.stdin.write(f"{text}\ndisplay -p {sentinel}\n".encode())
        self.proc.stdin.flush()
        lines: list[str] = []
        errors: list[str] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            r, _, _ = select.select([self.proc.stdout], [], [], 0.2)
            if not r:
                continue
            chunk = os.read(self.proc.stdout.fileno(), 65536)
            if not chunk:
                break
            self._pending += chunk
            while b"\n" in self._pending:
                raw, self._pending = self._pending.split(b"\n", 1)
                done = self._take(raw.decode(errors="replace"), lines, errors, sentinel, text)
                if done is not None:
                    return done
        raise AssertionError(f"no answer to {text!r}")

    @staticmethod
    def _take(line: str, lines: list[str], errors: list[str], sentinel: str, text: str) -> str | None:
        if True:
            if line == sentinel:
                if errors:
                    raise AssertionError(f"tmux said error for {text!r}: {' '.join(errors)}")
                return "\n".join(lines)
            if line.startswith("%error"):
                errors.append("(error)")
            elif not line.startswith("%"):
                lines.append(line)
        return None

    def exited(self, timeout: float = 5.0) -> bool:
        try:
            self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return False
        return True

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                assert self.proc.stdin is not None
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()


def clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"TMUX", "TMUX_PANE", "REMO_TERMINAL", "REMO_PROJECT", "REMO_INSTANCE", "TERMINFO_DIRS"}
    }
    env["TERM"] = "xterm-256color"
    env["SHELL"] = shutil.which("bash") or "/bin/sh"
    if extra:
        env.update(extra)
    return env


def tmux_release_fixture(root: Path, release: str = "3.8-r1") -> list[str]:
    """``-e`` arguments that point the tmux role at a local ``file://`` release
    built here, with its real digest, so a play can run offline and with
    verification ON. (The role's shipped digests are placeholders until the
    owner supplies them, tasks.md T054.)"""
    import hashlib
    import io
    import json
    import platform
    import tarfile

    arch = "aarch64" if platform.machine().lower() in {"aarch64", "arm64"} else "x86_64"
    asset = root / "tmux-dl" / f"tmux-{release}" / f"tmux-{release}-linux-{arch}.tar.gz"
    asset.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, data, mode in (
            ("bin/tmux", b"#!/bin/sh\necho 'tmux 3.8'\n", 0o755),
            ("terminfo/t/tmux-256color", b"terminfo\n", 0o644),
            ("licenses/tmux-LICENSE", b"ISC\n", 0o644),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            info.mtime = 0
            tar.addfile(info, io.BytesIO(data))
    asset.write_bytes(buffer.getvalue())
    digest = hashlib.sha256(buffer.getvalue()).hexdigest()
    variables = {
        "tmux_download_base": f"file://{root / 'tmux-dl'}",
        "tmux_sha256": {release: {"x86_64": digest, "aarch64": digest}},
    }
    return ["-e", json.dumps(variables)]
