"""A real, throwaway OpenSSH server for transport qualification (spec 037).

Starts ``/usr/sbin/sshd`` as the CURRENT user on ``127.0.0.1:<free port>`` with
its own host key, authorized key, and pid file under a temp directory — no
Docker, no root required (a non-root sshd can log in only its own user, which
is all these tests need). Research R12: sshd re-execs itself, so its config
path MUST be absolute or every connection is reset.

Test doubles for the remote side (a fake ``remo-host``) go in ``bin_dir``,
which the server puts first on every session's PATH; nothing is ever written
into the user's real home directory or ``~/.ssh``.

The session PATH is pinned by a ``ForceCommand`` wrapper, not by ``SetEnv``
alone: sshd runs every command through the user's login shell, and a shell
whose startup files rebuild PATH on every start (fish's ``config.fish``,
seen on macOS, #406) replaced the ``SetEnv`` value — so the wrong rsync was
tested on the "remote" side. The wrapper exports PATH itself and runs the
command with ``/bin/sh``, after the user's shell has done whatever it does.
By default the far side finds the same ``rsync`` the workstation side does
(its directory follows ``bin_dir``): the fixture's remote is this machine,
and the two ends should not differ by accident (Homebrew GNU rsync on the
workstation, ``/usr/bin/rsync`` openrsync on the "host").

Missing ``sshd`` or ``rsync``: the tests skip — unless
``REMO_REQUIRE_SSHD_FIXTURE=1`` (set in CI's core Tests job), in which case
they FAIL, so the qualification can never silently skip where it must run.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from remo_cli.models.host import KnownHost

REQUIRE_ENV = "REMO_REQUIRE_SSHD_FIXTURE"
SSHD_CANDIDATES = ("/usr/sbin/sshd", "/usr/local/sbin/sshd", "/opt/homebrew/sbin/sshd")
REQUIRED_TOOLS = ("ssh", "ssh-keygen", "rsync")


def find_sshd() -> str | None:
    for candidate in SSHD_CANDIDATES:
        if os.access(candidate, os.X_OK):
            return candidate
    return shutil.which("sshd")


def missing_tools() -> list[str]:
    """Names of the tools the fixture needs that this machine lacks."""
    missing = [tool for tool in REQUIRED_TOOLS if shutil.which(tool) is None]
    if find_sshd() is None:
        missing.append("sshd")
    return missing


def require_or_skip(missing: list[str]) -> None:
    """Skip when tools are absent, or fail when the environment requires them."""
    if not missing:
        return
    reason = (
        f"real-sshd transport tests need {', '.join(missing)} (apt install openssh-server rsync)"
    )
    if os.environ.get(REQUIRE_ENV) == "1":
        pytest.fail(f"{REQUIRE_ENV}=1 but {reason}")
    pytest.skip(reason)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_port(port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"nothing accepted connections on 127.0.0.1:{port} within {timeout}s")


def port_is_listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


@dataclass
class SshdServer:
    root: Path
    port: int
    user: str
    identity: Path
    known_hosts: Path
    bin_dir: Path
    control_dir: Path
    process: subprocess.Popen[bytes]
    extra: dict[str, str] = field(default_factory=dict)

    def host_entry(self, name: str = "fixture") -> KnownHost:
        """An added (``ssh``-type) registry entry: port in ``instance_id``,
        identity in ``region`` (models/host.py's field overloading)."""
        return KnownHost(
            type="ssh",
            name=name,
            host="127.0.0.1",
            user=self.user,
            instance_id=str(self.port),
            access_mode="direct",
            region=str(self.identity),
        )

    def env(self) -> dict[str, str]:
        """Variables that point remo's SSH layer at this server's trust store
        and a private ControlPath directory."""
        return {
            "REMO_SSH_KNOWN_HOSTS_FILE": str(self.known_hosts),
            "REMO_SSH_CONTROL_DIR": str(self.control_dir),
            "TZ": "UTC",
        }

    def ssh_argv(self, *args: str) -> list[str]:
        """A plain, non-multiplexed ssh to the server (test plumbing only)."""
        return [
            "ssh",
            "-p",
            str(self.port),
            "-i",
            str(self.identity),
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            f"UserKnownHostsFile={self.known_hosts}",
            "-o",
            "BatchMode=yes",
            f"{self.user}@127.0.0.1",
            *args,
        ]


def _session_wrapper(root: Path, path: str) -> Path:
    """The ForceCommand script: pin PATH, then run what the client asked for."""
    wrapper = root / "session-wrapper"
    quoted = "'" + path.replace("'", "'\\''") + "'"
    wrapper.write_text(
        "#!/bin/sh\n"
        f"PATH={quoted}\n"
        "export PATH\n"
        'if [ -n "${SSH_ORIGINAL_COMMAND+set}" ]; then\n'
        '    exec /bin/sh -c "$SSH_ORIGINAL_COMMAND"\n'
        "fi\n"
        "exec /bin/sh\n"
    )
    wrapper.chmod(0o755)
    return wrapper


def default_session_path(bin_dir: Path) -> str:
    """``bin_dir``, then the directory of the workstation's ``rsync`` (so both
    ends of a copy run the same one), then the system directories."""
    parts = [str(bin_dir)]
    rsync = shutil.which("rsync")
    if rsync is not None:
        parts.append(str(Path(rsync).parent))
    parts += ["/usr/local/bin", "/usr/bin", "/bin"]
    return ":".join(dict.fromkeys(parts))


def _write_config(
    root: Path,
    port: int,
    sshd_config_extra: str,
    session_path: str | None,
    session_env: dict[str, str] | None = None,
) -> Path:
    bin_dir = root / "bin"
    path = session_path or default_session_path(bin_dir)
    wrapper = _session_wrapper(root, path)
    # sshd honours only the FIRST SetEnv line, so every variable rides on it.
    extra_env = "".join(f" {key}={value}" for key, value in (session_env or {}).items())
    config = root / "sshd_config"
    config.write_text(
        "\n".join(
            [
                f"Port {port}",
                "ListenAddress 127.0.0.1",
                f"HostKey {root / 'host_ed25519'}",
                f"AuthorizedKeysFile {root / 'authorized_keys'}",
                "PasswordAuthentication no",
                "KbdInteractiveAuthentication no",
                "PubkeyAuthentication yes",
                "PermitRootLogin yes",
                "StrictModes no",
                "UsePAM no",
                "AllowTcpForwarding yes",
                "AcceptEnv TZ REMO_TAB_KEY",
                f"PidFile {root / 'sshd.pid'}",
                f"SetEnv PATH={path}{extra_env}",
                # Must precede any Match block a test appends in *sshd_config_extra*.
                f"ForceCommand '{wrapper}'",
                sshd_config_extra,
                "",
            ]
        )
    )
    return config


def start_sshd(
    root: Path,
    *,
    sshd_config_extra: str = "",
    session_path: str | None = None,
    session_env: dict[str, str] | None = None,
) -> SshdServer:
    """Start the server. *session_path* replaces every session's PATH (the
    default is :func:`default_session_path`);
    *session_env* sets more variables in every session (``HOME`` included,
    so a test can give the "remote" side a home of its own). Values must
    not contain spaces."""
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    sshd = find_sshd()
    assert sshd is not None
    if os.geteuid() == 0:
        # A root sshd insists on its privilege-separation directory.
        Path("/run/sshd").mkdir(mode=0o755, exist_ok=True)
    for key in ("host_ed25519", "client_ed25519"):
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(root / key)],
            check=True,
        )
    (root / "authorized_keys").write_text((root / "client_ed25519.pub").read_text())
    (root / "authorized_keys").chmod(0o600)
    bin_dir = root / "bin"
    bin_dir.mkdir(exist_ok=True)
    control_dir = root / "ctl"
    control_dir.mkdir(mode=0o700, exist_ok=True)
    port = free_port()
    config = _write_config(root, port, sshd_config_extra, session_path, session_env)
    host_key = (root / "host_ed25519.pub").read_text().split()[:2]
    known_hosts = root / "known_hosts"
    known_hosts.write_text(f"[127.0.0.1]:{port} {host_key[0]} {host_key[1]}\n")
    log = root / "sshd.log"
    process = subprocess.Popen(
        [sshd, "-D", "-e", "-f", str(config), "-E", str(log)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_for_port(port)
    except RuntimeError:
        process.terminate()
        detail = log.read_text() if log.exists() else ""
        raise RuntimeError(f"sshd did not start: {detail}") from None
    import getpass

    return SshdServer(
        root=root,
        port=port,
        user=getpass.getuser(),
        identity=root / "client_ed25519",
        known_hosts=known_hosts,
        bin_dir=bin_dir,
        control_dir=control_dir,
        process=process,
    )


def close_masters(control_dir: Path) -> None:
    """Exit every ControlMaster remo left in *control_dir*."""
    for socket_path in control_dir.glob("remo-*"):
        subprocess.run(
            ["ssh", "-o", f"ControlPath={socket_path}", "-O", "exit", "x"],
            capture_output=True,
            timeout=5,
            check=False,
        )


def stop_sshd(server: SshdServer) -> None:
    # Close any ControlMaster this test session left behind first.
    for control_dir in (server.control_dir, *server.root.glob("ctl-*")):
        close_masters(control_dir)
    server.process.terminate()
    try:
        server.process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        server.process.kill()


@pytest.fixture(scope="module")
def sshd_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[SshdServer]:
    require_or_skip(missing_tools())
    # Short base path: ControlPath sockets must fit the AF_UNIX path limit.
    server = start_sshd(tmp_path_factory.mktemp("sshd"))
    try:
        yield server
    finally:
        stop_sshd(server)


@pytest.fixture
def sshd_env(
    sshd_server: SshdServer, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[SshdServer]:
    """Function-scoped: point remo's SSH layer at the fixture server, with a
    ControlPath directory of its own so no test inherits another's master."""
    import tempfile

    control_dir = Path(tempfile.mkdtemp(prefix="ctl-", dir=sshd_server.root))
    for key, value in sshd_server.env().items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("REMO_SSH_CONTROL_DIR", str(control_dir))
    monkeypatch.setenv("REMO_HOME", str(tmp_path / "remo-home"))
    monkeypatch.delenv("REMO_SSH_IDENTITY_FILE", raising=False)
    try:
        yield sshd_server
    finally:
        close_masters(control_dir)


def start_http_server(directory: Path) -> tuple[subprocess.Popen[bytes], int]:
    """A python http.server on a free loopback port, standing in for a
    service on the remote host (the fixture's "remote" is this machine)."""
    port = free_port()
    # Not ``python -m http.server``: its HTTPServer.server_bind looks up the
    # host's name (socket.getfqdn) before it listens, which on macOS runners
    # can outlast the wait below. A plain TCPServer listens straight away.
    process = subprocess.Popen(
        [sys.executable, "-c", HTTP_SERVER_SCRIPT, str(port)],
        cwd=directory,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        wait_for_port(port)
    except RuntimeError as exc:
        process.kill()
        _, err = process.communicate()
        raise RuntimeError(
            f"{exc}; the server exited {process.returncode}: "
            f"{err.decode(errors='replace').strip()[-2000:]}"
        ) from None
    return process, port


HTTP_SERVER_SCRIPT = """\
import http.server, socketserver, sys
socketserver.TCPServer.allow_reuse_address = True
with socketserver.TCPServer(("127.0.0.1", int(sys.argv[1])), http.server.SimpleHTTPRequestHandler) as s:
    s.serve_forever()
"""


RELAY_SCRIPT = """\
import os, select, socket, sys, time
time.sleep(float(sys.argv[3]))
sock = socket.create_connection((sys.argv[1], int(sys.argv[2])))
fds = [0, sock.fileno()]
while True:
    readable, _, _ = select.select(fds, [], [])
    if 0 in readable:
        data = os.read(0, 65536)
        if not data:
            sock.shutdown(socket.SHUT_WR)
            fds.remove(0)
        else:
            sock.sendall(data)
    if sock.fileno() in readable:
        data = sock.recv(65536)
        if not data:
            break
        os.write(1, data)
"""


def slow_proxy_command(server: SshdServer, delay: float) -> str:
    """A ProxyCommand that waits *delay* seconds before relaying to the
    server — simulates a slow transport such as SSH over SSM."""
    relay = server.root / "slow_relay.py"
    relay.write_text(RELAY_SCRIPT)
    return f"{sys.executable} {relay} 127.0.0.1 {server.port} {delay}"
