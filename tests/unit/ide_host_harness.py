"""A throwaway host for the browser editor's launcher (spec 032).

``IdeHost`` renders ``remo-ide`` and ``remo-lib.sh`` into a temp HOME and runs
the real scripts against fakes: a fake ``deacon`` whose ``up`` records the
mounts it was given and whose ``exec`` runs the container-side fixed scripts on
this machine with ``/opt/remo*`` mapped into a temp folder; a fake ``docker``
that reports the container state the test sets; a fake ``code-server`` that
opens the socket it is told to; a fake ``caddy`` that opens the door's socket or
port. The door helper is the REAL ``remo_ide_door.py``.

On a macOS host (a test's ``uname`` shim) the editor listens on the
container's loopback port: the fake code-server listens on a free port of this
machine instead, records it in ``editor_port``, and answers HTTP the way
``FAKE_EDITOR_HTTP`` says (``ok``, the default; ``silent``: accepts and never
answers; ``closed``: accepts and hangs up), after ``FAKE_EDITOR_HTTP_DELAY``
seconds. The fake deacon's ``exec`` of the editor's node relay is a relay to
that port, so the launcher's HTTP probe goes through the real bridge.

Everything lives in a short folder under ``/tmp`` (unix socket paths have a
length limit) and every process a test started is ended in :meth:`close`.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from jinja2 import Environment

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = REPO_ROOT / "ansible" / "roles" / "user_setup" / "templates"
IDE_FILES = REPO_ROOT / "ansible" / "roles" / "ide" / "files"
BASH = shutil.which("bash")
RELEASE = "3.8-r1"
CS = "4.150.0"
CADDY = "2.11.9"
PYTHON = shutil.which("python3") or "python3"

TOOLS = (
    "bash sh sed grep awk cat cut date dirname basename mktemp mv rm mkdir find sort tr tail "
    "head sleep id hostname env nohup printf chmod stat kill wc cp touch ln uname ls ps tar "
    "sha256sum setsid timeout git pkill cksum"
).split()


def _render(name: str, **ctx: str) -> str:
    ctx.setdefault("dev_workspace_dir", "")
    ctx.setdefault("devcontainer_cli_bin", "deacon")
    ctx.setdefault("devcontainer_up_extra_args", "")
    return Environment(autoescape=False).from_string((TEMPLATES / name).read_text()).render(**ctx)


FAKE_CODE_SERVER = """#!/usr/bin/env python3
import os, signal, socket, sys, time
a = sys.argv[1:]
log = os.environ.get("FAKE_LOG")
def note(s):
    if log:
        with open(log, "a") as f:
            f.write(s + "\\n")
if "--install-extension" in a:
    note("code-server install " + a[a.index("--install-extension") + 1])
    sys.exit(int(os.environ.get("FAKE_INSTALL_RC", "0")))
note("code-server serve " + " ".join(a))
note("code-server term " + os.environ.get("REMO_IDE_TERM", ""))
note("code-server auth " + ("--auth none" if "--auth" in a and a[a.index("--auth") + 1] == "none" else "other"))
if os.environ.get("FAKE_EDITOR_EXIT"):
    sys.exit(int(os.environ["FAKE_EDITOR_EXIT"]))
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
if "--socket" in a:
    path = a[a.index("--socket") + 1]
    s = socket.socket(socket.AF_UNIX)
    s.bind(path)
    os.chmod(path, 0o600)
    s.listen(4)
elif "--bind-addr" in a:
    time.sleep(float(os.environ.get("FAKE_EDITOR_HTTP_DELAY", "0")))
    mode = os.environ.get("FAKE_EDITOR_HTTP", "ok")
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(8)
    port_file = os.path.join(os.environ["FAKE_ROOT"], "editor_port")
    with open(port_file + ".tmp", "w") as f:
        f.write(str(s.getsockname()[1]))
    os.rename(port_file + ".tmp", port_file)
    note("code-server http " + mode)
    held = []
    while True:
        c, _ = s.accept()
        if mode == "silent":
            held.append(c)
            continue
        if mode == "ok":
            try:
                c.settimeout(5)
                c.recv(4096)
                c.sendall(b"HTTP/1.1 302 Found\\r\\nLocation: ./\\r\\nContent-Length: 0\\r\\n\\r\\n")
            except OSError:
                pass
        c.close()
while True:
    time.sleep(0.2)
"""

FAKE_CADDY = """#!/usr/bin/env python3
import os, re, signal, socket, sys, time
a = sys.argv[1:]
log = os.environ.get("FAKE_LOG")
if log:
    with open(log, "a") as f:
        f.write("caddy " + " ".join(a) + "\\n")
text = open(a[a.index("--config") + 1]).read()
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
m = re.search(r"bind unix/([^|\\s]+)\\|0600", text)
if m:
    s = socket.socket(socket.AF_UNIX)
    s.bind(m.group(1))
    os.chmod(m.group(1), 0o600)
    s.listen(4)
else:
    p = re.search(r"http://:(\\d+)", text)
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", int(p.group(1))))
    s.listen(4)
while True:
    time.sleep(0.2)
"""

FAKE_DEACON = """#!/usr/bin/env python3
import os, subprocess, sys
root = os.environ["FAKE_ROOT"]
log = os.environ["FAKE_LOG"]
def note(s):
    with open(log, "a") as f:
        f.write(s + "\\n")
args = sys.argv[1:]
if args[:1] == ["--user-data-folder"]:
    args = args[2:]
note("deacon " + " ".join(args))
if args[0] == "up":
    if os.environ.get("FAKE_UP_RC"):
        sys.exit(int(os.environ["FAKE_UP_RC"]))
    mounts = []
    i = 0
    while i < len(args):
        if args[i] == "--mount":
            spec = dict(p.split("=", 1) if "=" in p else (p, "") for p in args[i + 1].split(","))
            mounts.append(spec)
            i += 1
        i += 1
    recreate = "--remove-existing-container" in args
    state = open(os.path.join(root, "container_state")).read().strip()
    if state == "absent" or recreate:
        lines = []
        for m in mounts:
            dest = m["target"]
            lines.append(dest + " " + ("false" if "readonly" in m else "true"))
            real = os.path.join(root, "fs" + dest)
            if os.path.isdir(real) and not os.path.islink(real):
                continue  # the fixture already stands in for this folder (read-only tools, code-server)
            os.makedirs(os.path.dirname(real), exist_ok=True)
            if os.path.lexists(real):
                os.remove(real)
            os.symlink(m["source"], real)
        open(os.path.join(root, "mounts.txt"), "w").write("\\n".join(lines) + "\\n")
    open(os.path.join(root, "container_state"), "w").write("running\\n")
    sys.exit(0)
if args[0] == "exec":
    i = args.index("--workspace-folder")
    rest = args[i + 2:]
    env = dict(os.environ)
    while rest and rest[0] == "env":
        rest = rest[1:]
        while rest and "=" in rest[0] and not rest[0].startswith("-"):
            k, v = rest.pop(0).split("=", 1)
            env[k] = v
    if rest == ["pwd"]:
        print("/workspaces/" + os.path.basename(args[i + 1]))
        sys.exit(0)
    if len(rest) >= 4 and rest[0].endswith("/code-server/lib/node") and rest[1] == "-e":
        # The editor's node relay to the container's loopback port: here, to
        # the port the fake code-server recorded.
        import socket, threading
        try:
            port = int(open(os.path.join(root, "editor_port")).read())
            conn = socket.create_connection(("127.0.0.1", port), timeout=5)
        except (OSError, ValueError):
            sys.exit(1)
        conn.settimeout(None)
        def upstream():
            while True:
                data = os.read(0, 65536)
                if not data:
                    try:
                        conn.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                    return
                conn.sendall(data)
        threading.Thread(target=upstream, daemon=True).start()
        while True:
            data = conn.recv(65536)
            if not data:
                break
            os.write(1, data)
        sys.exit(0)
    if rest[:2] == ["sh", "-c"]:
        script = rest[2]
        if "ld-musl" in script:
            print(os.environ.get("FAKE_IMAGE_OUT", "glibc 2.36\\n" + str(os.getuid())))
            sys.exit(int(os.environ.get("FAKE_IMAGE_RC", "0")))
        script = script.replace("/opt/remo-ide", root + "/fs/opt/remo-ide").replace("/opt/remo/", root + "/fs/opt/remo/")
        fixed = [a.replace("/opt/remo-ide", root + "/fs/opt/remo-ide") for a in rest[3:]]
        sys.exit(subprocess.call(["sh", "-c", script] + fixed, env=env, cwd=args[i + 1]))
    sys.exit(0)
sys.exit(0)
"""

FAKE_DOCKER = """#!/bin/sh
echo "docker $*" >>"$FAKE_LOG"
case "$1" in
  info) exit "${FAKE_DOCKER_INFO_RC:-0}" ;;
  ps)
    state=$(cat "$FAKE_ROOT/container_state")
    case "$*" in
      *" -q "*) [ "$state" = running ] && echo cid1 ;;
      *" -aq "*) [ "$state" != absent ] && echo cid1 ;;
    esac
    exit 0 ;;
  inspect) cat "$FAKE_ROOT/mounts.txt" 2>/dev/null; exit 0 ;;
esac
exit 0
"""


def _write_exec(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    path.chmod(0o755)


class IdeHost:
    def __init__(
        self, *, runtime: str = "deacon", caddy: bool = True, code_server: bool = True
    ) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="ri", dir="/tmp"))
        self.root.chmod(0o700)
        self.home = self.root / "h"
        self.fake = self.root / "f"
        self.fake.mkdir()
        self.log = self.fake / "calls.log"
        self.log.write_text("")
        self.projects = self.root / "p"
        self.projects.mkdir()
        self.bin = self.home / ".local" / "bin"
        self.bin.mkdir(parents=True)
        (self.bin / "remo-lib.sh").write_text(_render("remo-lib.sh.j2"))
        self.script = self.bin / "remo-ide"
        self.script.write_text(
            _render(
                "remo-ide.sh.j2", devcontainer_cli_bin=runtime, dev_workspace_dir=str(self.projects)
            )
        )
        self.script.chmod(0o755)
        self.runtime = runtime
        self.shims = self.root / "s"
        self.shims.mkdir()
        self.tools = self.root / "t"
        self.tools.mkdir()
        for name in (*TOOLS, "python3"):
            real = shutil.which(name) if name != "python3" else PYTHON
            if real and not (self.tools / name).exists():
                (self.tools / name).symlink_to(real)
        _write_exec(self.shims / "deacon", FAKE_DEACON)
        _write_exec(self.shims / "devcontainer", FAKE_DEACON)
        _write_exec(self.shims / "docker", FAKE_DOCKER)
        (self.fake / "container_state").write_text("absent\n")
        self.state = self.home / ".local" / "state" / "remo"
        self.state.mkdir(parents=True)
        self.state.chmod(0o700)
        # remo's tmux tools, as the tmux role leaves them.
        share = self.home / ".local" / "share" / "remo"
        tools = share / "container-tools"
        (tools / RELEASE).mkdir(parents=True)
        (tools / "CURRENT").write_text(RELEASE + "\n")
        (tools / RELEASE / "VERSION").write_text(RELEASE + "\n")
        (tools / RELEASE / "remo-term").write_text("exit 0\n")
        host_tmux = share / "tmux" / RELEASE / "bin" / "tmux"
        host_tmux.parent.mkdir(parents=True)
        host_tmux.write_text("#!/bin/sh\nexit 0\n")
        host_tmux.chmod(0o755)
        # the container's own view of remo's tools (/opt/remo) and the editor (/opt/remo-ide)
        fs = self.fake / "fs" / "opt"
        (fs / "remo" / RELEASE).mkdir(parents=True)
        (fs / "remo" / RELEASE / "remo-term").write_text("exit 0\n")
        (fs / "remo" / RELEASE / "VERSION").write_text(RELEASE + "\n")
        (fs / "remo-ide" / "code-server" / "bin").mkdir(parents=True)
        _write_exec(fs / "remo-ide" / "code-server" / "bin" / "code-server", FAKE_CODE_SERVER)
        self.ide = share / "ide"
        self._install_ide(caddy=caddy, code_server=code_server)

    def _install_ide(self, *, caddy: bool, code_server: bool) -> None:
        import platform

        arch = "aarch64" if platform.machine().lower() in {"aarch64", "arm64"} else "x86_64"
        self.ide.mkdir(parents=True)
        (self.ide / "CURRENT").write_text(f"{CS} {CADDY}\n")
        if code_server:
            cs = self.ide / "code-server" / f"{CS}-{arch}"
            _write_exec(cs / "bin" / "code-server", FAKE_CODE_SERVER)
            (cs / "VERSION").write_text(CS + "\n")
        if caddy:
            cd = self.ide / "caddy" / f"{CADDY}-{arch}"
            _write_exec(cd / "caddy", FAKE_CADDY)
            (cd / "VERSION").write_text(CADDY + "\n")
        door = self.ide / "door"
        door.mkdir()
        shutil.copy(IDE_FILES / "remo_ide_door.py", door / "remo_ide_door.py")
        shutil.copy(IDE_FILES / "remo_ide_bridge.py", door / "remo_ide_bridge.py")
        door_state = self.state / "ide" / "door"
        (self.ide / "Caddyfile").write_text(
            f"{{\n}}\nhttp:// {{\n\tbind unix/{door_state}/door.sock|0600\n}}\n"
        )
        (self.ide / "Caddyfile.loopback").write_text(
            "{\n}\nhttp://:__REMO_IDE_PORT__ {\n\tbind 127.0.0.1\n}\n"
        )
        ext = self.ide / "extension"
        ext.mkdir()
        (ext / "remo-terminals.vsix").write_bytes(b"vsix-bytes")

    # ------------------------------------------------------------------ projects

    def project(
        self, name: str, *, devcontainer: bool = False, marker: bool = True, git: bool = False
    ) -> Path:
        path = self.projects / name
        path.mkdir(parents=True, exist_ok=True)
        if devcontainer:
            (path / ".devcontainer").mkdir(exist_ok=True)
            (path / ".devcontainer" / "devcontainer.json").write_text("{}")
        if marker:
            (path / ".remo-ide").write_text("")
        if git:
            subprocess.run(
                ["git", "init", "-q", str(path)], check=True, env={"PATH": "/usr/bin:/bin"}
            )
        index = self.state / "projects.tsv"
        with index.open("a") as fh:
            fh.write(f"{name}\t{path}\n")
        return path

    def trust_reference(self, path: Path) -> None:
        trust = self.state / "reference-trusted-workspaces"
        with trust.open("a") as fh:
            fh.write(f"{path.resolve()}\n")

    # ------------------------------------------------------------------ running

    def env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        env = {
            "PATH": f"{self.shims}:{self.tools}",
            "HOME": str(self.home),
            "FAKE_ROOT": str(self.fake),
            "FAKE_LOG": str(self.log),
            "REMO_INSTANCE": "testhost",
            "REMO_IDE_IDLE_SECONDS": "1800",
        }
        env.update(extra or {})
        return env

    def run(
        self, *args: str, extra_env: dict[str, str] | None = None, timeout: float = 90
    ) -> subprocess.CompletedProcess[str]:
        assert BASH is not None
        return subprocess.run(
            [BASH, str(self.script), *args],
            capture_output=True,
            text=True,
            env=self.env(extra_env),
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )

    def open(
        self, name: str, *extra: str, extra_env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        return self.run("open", "--project", name, *extra, "--json", extra_env=extra_env)

    def json(self, result: subprocess.CompletedProcess[str]) -> dict:
        assert result.returncode == 0, result.stdout + result.stderr
        return json.loads(result.stdout)

    def calls(self) -> list[str]:
        return [ln for ln in self.log.read_text().splitlines() if ln]

    @property
    def ide_state(self) -> Path:
        return self.state / "ide"

    def procs(self) -> list[int]:
        """Pids recorded in the editor's process folder, still alive."""
        pids = []
        for f in (self.ide_state / "procs").rglob("*"):
            if (
                f.is_file()
                and f.suffix not in (".ready", ".failed", ".mode", ".run")
                and f.name not in ("door.mode", "Caddyfile.run")
            ):
                try:
                    pid = int(f.read_text().split("\t")[0])
                except (ValueError, OSError):
                    continue
                try:
                    os.kill(pid, 0)
                except OSError:
                    continue
                pids.append(pid)
        return pids

    def free_port(self) -> int:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])

    def close(self) -> None:
        try:
            self.run("stop", "--json", timeout=60)
        except Exception:
            pass
        for pid in self.procs():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        # Anything still holding a path under the root.
        subprocess.run(["pkill", "-KILL", "-f", str(self.root)], check=False)
        time.sleep(0.1)
        shutil.rmtree(self.root, ignore_errors=True)
