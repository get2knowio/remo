#!/usr/bin/env python3
"""Drive `remo shell` through a real pseudo-terminal (spec 039 FR-062, #15).

Run by the per-PR Incus smoke job against a live container; standard library
only, so it runs anywhere remo does. It:

1. starts `remo shell NAME -p PROJECT [-L LOCAL:REMOTE --no-open]` on a PTY;
2. waits for an interactive shell (a computed marker, never the echo of what
   was typed);
3. checks the session's user, TERM and REMO_PROJECT;
4. with --forward, fetches http://127.0.0.1:LOCAL/ through the tunnel while
   the session is open;
5. detaches with the tmux key (Ctrl-] d) and requires `remo shell` to exit 0.

Exit 0 on success; on failure prints what it saw and exits 1.
"""

from __future__ import annotations

import argparse
import os
import pty
import re
import select
import sys
import time
import urllib.request

DETACH = b"\x1d"  # Ctrl-]


class Session:
    def __init__(self, argv: list[str], timeout: float) -> None:
        self.timeout = timeout
        self.buffer = b""
        env = dict(os.environ, TERM=os.environ.get("TERM", "xterm-256color"))
        self.pid, self.fd = pty.fork()
        if self.pid == 0:  # child
            os.execvpe(argv[0], argv, env)

    def read_for(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            ready, _, _ = select.select([self.fd], [], [], 0.2)
            if not ready:
                continue
            try:
                chunk = os.read(self.fd, 4096)
            except OSError:
                return
            if not chunk:
                return
            self.buffer += chunk

    def expect(self, pattern: str, what: str) -> re.Match[bytes]:
        regex = re.compile(pattern.encode())
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            match = regex.search(self.buffer)
            if match:
                return match
            self.read_for(0.5)
        fail(f"timed out waiting for {what} ({pattern!r})", self.buffer)
        raise AssertionError  # unreachable

    def wait_ready(self, probe: bytes, answer: bytes, every: float = 3.0) -> None:
        regex = re.compile(answer)
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            self.send(probe)
            self.read_for(every)
            if regex.search(self.buffer):
                return
        fail("timed out waiting for an interactive shell", self.buffer)

    def send(self, data: bytes) -> None:
        os.write(self.fd, data)

    def wait_exit(self) -> int:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            self.read_for(0.5)
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                return os.waitstatus_to_exitcode(status)
        fail("remo shell did not exit after the detach key", self.buffer)
        return 1


def fail(message: str, seen: bytes) -> None:
    tail = seen[-3000:].decode("utf-8", "replace")
    print(f"FAIL: {message}\n--- last output ---\n{tail}\n---", file=sys.stderr)
    sys.exit(1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--remo", default="remo", help="the remo command (e.g. 'uv run remo')")
    parser.add_argument("--name", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--user", default="remo", help="expected login user")
    parser.add_argument("--forward", default=None, help="LOCAL:REMOTE port pair to check")
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()

    argv = [*args.remo.split(), "shell", args.name, "-p", args.project, "--no-update-check"]
    if args.forward:
        argv += ["-L", args.forward, "--no-open"]
    session = Session(argv, args.timeout)

    # Input typed before the terminal switches to raw mode can be flushed (ssh
    # and tmux both switch), so ask again until the shell answers.
    session.wait_ready(b"echo READY-$((40+2))\r", rb"READY-42")
    print("PTY: interactive shell: PASS")

    # "C%sK" + HEC: the echo of the typed line never contains the marker.
    session.send(
        b'printf \'C%sK user=%s term=%s project=%s\\n\' HEC "$(whoami)" "$TERM" "$REMO_PROJECT"\r'
    )
    match = session.expect(r"CHECK user=(\S+) term=(\S+) project=(\S*)", "the environment line")
    user, term, project = (g.decode() for g in match.groups())
    if user != args.user or project != args.project or term in ("", "dumb"):
        fail(f"unexpected environment: user={user} term={term} project={project}", session.buffer)
    print(f"PTY: environment (user={user}, TERM={term}, REMO_PROJECT={project}): PASS")

    if args.forward:
        local = args.forward.split(":", 1)[0]
        url = f"http://127.0.0.1:{local}/"
        body = b""
        for _ in range(20):
            try:
                with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 — loopback only
                    body = response.read()
                    break
            except OSError:
                time.sleep(1)
        if not body:
            fail(f"nothing answered through the forward at {url}", session.buffer)
        print(f"PTY: port forward {args.forward}: PASS")

    session.send(DETACH)
    time.sleep(0.3)
    session.send(b"d")
    code = session.wait_exit()
    if code != 0:
        fail(f"remo shell exited {code} after detaching", session.buffer)
    print("PTY: detach (Ctrl-] d): PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
