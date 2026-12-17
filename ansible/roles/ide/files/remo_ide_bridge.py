#!/usr/bin/env python3
"""remo-ide-bridge: reach an editor inside a container through the runtime's exec.

Used on a local macOS host (spec 032, slice 3), where the container engine runs
in a virtual machine and cannot share a unix socket with the host. The editor
listens on the container's own loopback port; nothing is published to the
host. This bridge listens on a unix socket in the door's host-only folder
(mode 0600) and, for each connection, runs the fixed command line it was given
(the devcontainer runtime's `exec` of the editor's own node binary running a
one-line TCP relay) and copies bytes both ways. The door connects only to this
socket (FR-019); the bridge never calls the container engine (FR-024).

    remo_ide_bridge.py --socket PATH -- COMMAND [ARG...]

Python 3.8+, standard library only. Exit 0 on SIGTERM/SIGINT, 1 on a failure to
listen, 2 for a usage error.
"""

import argparse
import os
import signal
import socket
import stat
import subprocess
import sys
import threading

BUFFER = 65536


def _pump_in(conn, proc):
    try:
        while True:
            data = conn.recv(BUFFER)
            if not data:
                break
            proc.stdin.write(data)
            proc.stdin.flush()
    except (OSError, ValueError):
        pass
    finally:
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass


def _handle(conn, argv):
    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
    except OSError:
        conn.close()
        return
    threading.Thread(target=_pump_in, args=(conn, proc), daemon=True).start()
    try:
        while True:
            data = proc.stdout.read1(BUFFER)
            if not data:
                break
            conn.sendall(data)
    except (OSError, ValueError):
        pass
    finally:
        try:
            conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        conn.close()
        try:
            proc.kill()
        except OSError:
            pass
        proc.wait()


def _prepare(path):
    """Bind PATH (mode 0600), replacing only a stale socket."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        st = None
    if st is not None:
        if not stat.S_ISSOCK(st.st_mode):
            raise OSError("refusing to replace %s: it is not a socket" % path)
        os.unlink(path)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        server.bind(path)
    finally:
        os.umask(old)
    os.chmod(path, 0o600)
    server.listen(16)
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(prog="remo-ide-bridge")
    parser.add_argument("--socket", required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command or not os.path.isabs(args.socket):
        parser.print_usage(sys.stderr)
        return 2
    try:
        server = _prepare(args.socket)
    except OSError as exc:
        print("remo-ide-bridge: %s" % (exc.strerror or exc), file=sys.stderr)
        return 1
    stop = threading.Event()

    def _stop(*_):
        stop.set()
        try:
            server.close()
        except OSError:
            pass

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        while not stop.is_set():
            try:
                conn, _ = server.accept()
            except OSError:
                break
            threading.Thread(target=_handle, args=(conn, command), daemon=True).start()
    finally:
        try:
            os.unlink(args.socket)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
