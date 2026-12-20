"""remo_ide_bridge.py — the macOS local host's exec bridge (spec 032, slice 3)."""

from __future__ import annotations

import os
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

BRIDGE = (
    Path(__file__).resolve().parents[2]
    / "ansible"
    / "roles"
    / "ide"
    / "files"
    / "remo_ide_bridge.py"
)
ECHO = [
    sys.executable,
    "-c",
    "import sys\nwhile True:\n    d = sys.stdin.buffer.read1(4096)\n    if not d: break\n    sys.stdout.buffer.write(d); sys.stdout.buffer.flush()",
]


@pytest.fixture
def folder() -> Iterator[Path]:
    d = Path(tempfile.mkdtemp(prefix="rb", dir="/tmp"))
    try:
        yield d
    finally:
        import shutil

        shutil.rmtree(d, ignore_errors=True)


def start(sock: Path, *command: str) -> subprocess.Popen[bytes]:
    proc = subprocess.Popen([sys.executable, str(BRIDGE), "--socket", str(sock), "--", *command])
    deadline = time.time() + 10
    while time.time() < deadline:
        assert proc.poll() is None
        try:
            st = sock.lstat()
        except FileNotFoundError:
            st = None
        # A stale socket of a test is mode 0644; the bridge's own is 0600 and listening.
        if st is not None and stat.S_ISSOCK(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600:
            break
        time.sleep(0.05)
    return proc


def stop(proc: subprocess.Popen[bytes]) -> int:
    proc.send_signal(signal.SIGTERM)
    return proc.wait(timeout=10)


def roundtrip(sock: Path, payload: bytes) -> bytes:
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(10)
        c.connect(str(sock))
        out = b""
        try:
            c.sendall(payload)
            c.shutdown(socket.SHUT_WR)
            while chunk := c.recv(4096):
                out += chunk
        except (ConnectionResetError, BrokenPipeError):
            pass  # the bridge closed the connection first
        return out


def test_the_socket_is_private_and_bytes_are_relayed_both_ways(folder: Path) -> None:
    sock = folder / "u.sock"
    proc = start(sock, *ECHO)
    try:
        mode = stat.S_IMODE(sock.stat().st_mode)
        assert mode == 0o600
        assert roundtrip(sock, b"GET / HTTP/1.1\r\n\r\n" + b"x" * 200_000)[-10:] == b"x" * 10
        assert len(roundtrip(sock, b"y" * 200_000)) == 200_000
    finally:
        assert stop(proc) == 0
    assert not sock.exists()  # the socket is removed when the bridge ends


def test_each_connection_runs_the_fixed_command_afresh(folder: Path) -> None:
    sock = folder / "u.sock"
    log = folder / "runs"
    proc = start(sock, "sh", "-c", f'echo run >>"{log}"; cat')
    try:
        assert roundtrip(sock, b"a") == b"a"
        assert roundtrip(sock, b"b") == b"b"
    finally:
        stop(proc)
    assert log.read_text().splitlines() == ["run", "run"]


def test_a_command_that_cannot_start_just_closes_the_connection(folder: Path) -> None:
    sock = folder / "u.sock"
    proc = start(sock, str(folder / "no-such-command"))
    try:
        assert roundtrip(sock, b"x") == b""
        assert proc.poll() is None  # one bad connection never ends the bridge
    finally:
        stop(proc)


def test_a_stale_socket_is_replaced(folder: Path) -> None:
    sock = folder / "u.sock"
    stale = socket.socket(socket.AF_UNIX)
    stale.bind(str(sock))
    stale.close()
    proc = start(sock, *ECHO)
    try:
        assert roundtrip(sock, b"ok") == b"ok"
    finally:
        stop(proc)


@pytest.mark.parametrize("kind", ["file", "dir", "link"])
def test_anything_that_is_not_a_socket_is_never_replaced(folder: Path, kind: str) -> None:
    path = folder / "u.sock"
    other = folder / "precious"
    other.write_text("keep")
    if kind == "file":
        path.write_text("data")
    elif kind == "dir":
        path.mkdir()
    else:
        path.symlink_to(other)
    r = subprocess.run(
        [sys.executable, str(BRIDGE), "--socket", str(path), "--", *ECHO],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert r.returncode == 1
    assert "not a socket" in r.stderr
    assert other.read_text() == "keep"
    assert os.path.lexists(path)


@pytest.mark.parametrize(
    "argv",
    [
        ["--socket", "relative.sock", "--", "cat"],
        ["--socket", "/tmp/x.sock"],
        ["--socket", "/tmp/x.sock", "--"],
    ],
)
def test_usage_errors_are_exit_2(argv: list[str]) -> None:
    r = subprocess.run(
        [sys.executable, str(BRIDGE), *argv], capture_output=True, text=True, timeout=10
    )
    assert r.returncode == 2


def test_a_missing_folder_is_exit_1(folder: Path) -> None:
    r = subprocess.run(
        [sys.executable, str(BRIDGE), "--socket", str(folder / "nope" / "u.sock"), "--", "cat"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert r.returncode == 1


def test_the_bridge_never_calls_the_container_engine_itself() -> None:
    import ast

    tree = ast.parse(BRIDGE.read_text())
    strings = {
        n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
    }
    for engine in ("docker", "podman", "deacon", "devcontainer"):
        assert not any(s.strip() == engine for s in strings), engine


# ------------------------------------------------------------------ --probe (#374)

HTTP_ANSWER = [
    sys.executable,
    "-c",
    "import sys\nsys.stdin.buffer.read1(4096)\n"
    "sys.stdout.buffer.write(b'HTTP/1.1 302 Found\\r\\nContent-Length: 0\\r\\n\\r\\n')",
]


def probe(sock: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(BRIDGE), "--probe", "--socket", str(sock), *extra],
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_probe_succeeds_when_the_editor_answers_http_through_the_relay(folder: Path) -> None:
    sock = folder / "u.sock"
    proc = start(sock, *HTTP_ANSWER)
    try:
        r = probe(sock)
        assert r.returncode == 0
        assert r.stdout == "" and r.stderr == ""  # nothing of the answer is printed
    finally:
        stop(proc)


@pytest.mark.parametrize(
    "command",
    [
        ["sh", "-c", "exit 1"],  # the relay could not reach the editor
        ["sh", "-c", "cat >/dev/null"],  # reaches something that never answers
        ["sh", "-c", "head -c 1 >/dev/null; printf 'SSH-2.0-x\\r\\n'"],  # not HTTP
        ["sh", "-c", "head -c 1 >/dev/null; printf 'HTTP/1.1 '"],  # cut short
    ],
    ids=["relay-fails", "mute", "not-http", "truncated"],
)
def test_probe_fails_when_nothing_answers_http(folder: Path, command: list[str]) -> None:
    sock = folder / "u.sock"
    proc = start(sock, *command)
    try:
        started = time.monotonic()
        r = probe(sock, "--timeout", "1")
        assert r.returncode == 1
        assert time.monotonic() - started < 10  # bounded by the timeout
        assert proc.poll() is None  # a failed probe never ends the bridge
    finally:
        stop(proc)


def test_probe_of_a_missing_socket_fails(folder: Path) -> None:
    assert probe(folder / "nope.sock", "--timeout", "1").returncode == 1


@pytest.mark.parametrize(
    "extra",
    [["--timeout", "0"], ["--timeout", "61"], ["--timeout", "nan"], ["--", "cat"]],
)
def test_probe_usage_errors_are_exit_2(folder: Path, extra: list[str]) -> None:
    assert probe(folder / "u.sock", *extra).returncode == 2
