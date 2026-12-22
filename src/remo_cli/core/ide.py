"""Workstation side of the browser editor (spec 032): addresses, the port
forward to the door, and the browser.

No provider knowledge and no Click. The host-side half is
``remo-host ide ...`` (``ansible/roles/user_setup/templates/remo-ide.sh.j2``);
this module builds what runs on the workstation: the address the person opens
(``http://<label>.<host id>.localhost:<port>/``), the ``ssh -L`` that carries
it, a probe that proves the forward reaches the door, and the browser launch.

The login secret is a single-use credential (FR-012): it only ever lives in the
URL handed to the browser launcher. Nothing here prints, logs or stores it,
and no function here returns it inside a message.
"""

from __future__ import annotations

import http.client
import os
import re
import socket
import subprocess
import threading
import time
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import quote

from remo_cli.core.errors import OperationFailedError, PreconditionError
from remo_cli.core.ssh import TUNNEL_BIND_ADDRESS, build_ssh_base_cmd, check_local_port
from remo_cli.models.host import KnownHost

__all__ = [
    "FORWARD_READY_TIMEOUT_S",
    "Forward",
    "LOGIN_LINK_TTL_S",
    "choose_port",
    "editor_address",
    "forward_argv",
    "forwarding_refusal_hint",
    "login_url",
    "open_in_browser",
    "origin",
    "probe_door",
    "validate_door_port",
    "validate_host_id",
    "validate_label",
    "validate_secret",
    "workspace_choice_problem",
]

LABEL_RE = re.compile(r"^p[0-9a-f]{12}$")
HOST_ID_RE = re.compile(r"^h[0-9a-f]{10}$")
SECRET_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
FORWARD_READY_TIMEOUT_S = 15.0
#: How long a minted login link stays valid: the door's ``LOGIN_TTL_SECONDS``.
LOGIN_LINK_TTL_S = 120
#: Where the door answers a liveness question without a project cookie.
PROBE_PATH = "/_remo/"

#: What an sshd that does not allow the forward says, lazily, on the first
#: connection through a ``-L`` to a unix socket (research R12).
_REFUSAL_MARKERS = (
    "administratively prohibited",
    "open failed",
    "streamlocal",
    "forwarding is not allowed",
    "forwarding disabled",
)
_FORWARD_SETTINGS = "AllowStreamLocalForwarding, AllowTcpForwarding or DisableForwarding"
#: How much of ssh's stderr is kept for an error message (the tail).
_STDERR_TAIL_BYTES = 8192


def validate_label(value: object) -> str:
    """A project label (``p`` + 12 hex digits) from the host, or raise."""
    if not isinstance(value, str) or not LABEL_RE.match(value):
        raise OperationFailedError("the host returned an invalid editor label")
    return value


def validate_host_id(value: object) -> str:
    """The door's host id (``h`` + 10 hex digits) from the host, or raise."""
    if not isinstance(value, str) or not HOST_ID_RE.match(value):
        raise OperationFailedError("the host returned an invalid host id")
    return value


def validate_secret(value: object) -> str:
    """A login secret from the host (URL-safe, bounded), or raise.

    The message never carries the value."""
    if not isinstance(value, str) or not SECRET_RE.match(value):
        raise OperationFailedError("the host returned an invalid login secret")
    return value


def validate_door_port(value: object) -> int:
    """The host's own loopback door port (local hosts), or raise."""
    if isinstance(value, bool) or not isinstance(value, int) or not 1024 <= value <= 65535:
        raise OperationFailedError("the host returned an invalid door port")
    return value


def origin(label: str, host_id: str, port: int) -> str:
    """``http://<label>.<host id>.localhost:<port>`` — the project's origin.

    ``*.localhost`` resolves to loopback in every current browser, and a
    distinct origin per project keeps one editor's page from reading another's
    cookie or storage (FR-013)."""
    return f"http://{validate_label(label)}.{validate_host_id(host_id)}.localhost:{int(port)}"


def editor_address(origin_: str, *, workspace: str | None = None, folder: str | None = None) -> str:
    """The address that opens *workspace* (or *folder*) in a browser that
    already holds the project's cookie: *origin_* plus code-server's own
    ``/?workspace=`` / ``/?folder=`` parameter, the path percent-encoded
    whole. Without either, *origin_* itself."""
    if workspace is not None:
        return f"{origin_}/?workspace={quote(workspace, safe='/')}"
    if folder is not None:
        return f"{origin_}/?folder={quote(folder, safe='/')}"
    return origin_


def workspace_choice_problem(value: str) -> str | None:
    """Why *value* cannot be a ``--workspace`` path, or ``None`` when it can.

    A path relative to the project root, ending ``.code-workspace``, with no
    ``.``, ``..`` or empty part and no control character (the host checks
    the file itself, where the editor sees it)."""
    if not value.endswith(".code-workspace"):
        return "it must name a .code-workspace file"
    if value.startswith("/") or value.startswith("~"):
        return "it must be relative to the project folder"
    if any(ord(c) < 32 or ord(c) == 127 for c in value) or len(value) > 1024:
        return "it must be a plain path"
    if any(part in ("", ".", "..") for part in value.split("/")):
        return "it must stay inside the project folder (no '.', '..' or empty part)"
    return None


def login_url(address: str, secret: str) -> str:
    """The one-shot login link: *address* + ``/_remo/login?s=<secret>``."""
    return f"{address}/_remo/login?s={validate_secret(secret)}"


def choose_port(requested: int | None) -> int:
    """The workstation port to forward.

    ``--port`` is refused when it cannot be bound, exactly as ``remo shell -L``
    does (FR-005); without it, a free loopback port picked by the OS."""
    if requested is not None:
        if not 1 <= requested <= 65535:
            raise PreconditionError(f"--port {requested}: a port is 1 to 65535")
        check_local_port(requested)
        return requested
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((TUNNEL_BIND_ADDRESS, 0))
        except OSError as exc:
            raise PreconditionError(f"No free local port could be found: {exc}") from exc
        return int(probe.getsockname()[1])


def forward_argv(
    host: KnownHost,
    port: int,
    *,
    door_socket: str | None = None,
    door_port: int | None = None,
) -> list[str]:
    """The ``ssh`` argv that carries workstation loopback *port* to the door.

    Exactly one of *door_socket* (a remote host: a unix socket, FR-010) or
    *door_port* (never used for an ssh host: the local host needs no ssh) is
    given. ``ExitOnForwardFailure`` ends ssh when the listener cannot be
    bound; the listener is on loopback only (spec 037)."""
    if (door_socket is None) == (door_port is None):
        raise ValueError("give exactly one of door_socket and door_port")
    target = door_socket if door_socket is not None else f"127.0.0.1:{door_port}"
    if door_socket is not None and (not door_socket.startswith("/") or ":" in door_socket):
        raise OperationFailedError("the host returned an invalid door socket path")
    return build_ssh_base_cmd(
        host,
        multiplex=False,
        extra_opts=[
            "-N",
            "-o",
            "ExitOnForwardFailure=yes",
            "-o",
            "BatchMode=yes",
            "-o",
            "ControlPath=none",
            "-L",
            f"{TUNNEL_BIND_ADDRESS}:{int(port)}:{target}",
        ],
    )


def forwarding_refusal_hint(stderr: str) -> str | None:
    """The actionable line when ssh's stderr says the server refused the forward."""
    low = stderr.lower()
    if any(marker in low for marker in _REFUSAL_MARKERS):
        return (
            "The server refused the port forward to the editor's socket. Allow it "
            f"in the server's sshd_config ({_FORWARD_SETTINGS}) and reload sshd."
        )
    return None


def probe_door(port: int, *, timeout: float = 2.0) -> bool:
    """Whether the door answers through the forward (any HTTP reply counts).

    The ``Host`` header is a name the door knows how to refuse; only that a
    well-formed HTTP answer comes back through the forward matters here."""
    conn = http.client.HTTPConnection(TUNNEL_BIND_ADDRESS, port, timeout=timeout)
    try:
        conn.request("GET", PROBE_PATH, headers={"Host": f"localhost:{port}"})
        conn.getresponse().read(1)
        return True
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


@dataclass
class Forward:
    """A running ``ssh -N -L`` for one door; ``with`` ends it (FR-005)."""

    argv: list[str]
    port: int
    popen: subprocess.Popen[bytes] | None = None
    _tail: bytearray = field(default_factory=bytearray, repr=False)
    _tail_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _drain: threading.Thread | None = field(default=None, repr=False)

    def start(self) -> None:
        try:
            self.popen = subprocess.Popen(  # noqa: S603 - argv is a list, never a shell
                self.argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
        except OSError as exc:
            raise OperationFailedError(f"could not start ssh: {exc}") from exc
        # ssh writes to stderr for as long as it runs (a line per connection the
        # server refuses, e.g. once the door is stopped): drain it, or a full
        # pipe blocks ssh and the forward freezes. Only the tail is kept.
        self._drain = threading.Thread(target=self._drain_stderr, args=(self.popen,), daemon=True)
        self._drain.start()

    def _drain_stderr(self, proc: subprocess.Popen[bytes]) -> None:
        if proc.stderr is None:
            return
        fd = proc.stderr.fileno()
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                return
            if not chunk:
                return
            with self._tail_lock:
                self._tail += chunk
                del self._tail[:-_STDERR_TAIL_BYTES]

    def _stderr(self) -> str:
        """The tail of ssh's stderr (all of it once ssh has exited)."""
        if self._drain is not None:
            self._drain.join(timeout=1.0)
        with self._tail_lock:
            data = bytes(self._tail)
        return data.decode("utf-8", errors="replace")

    def wait_ready(
        self,
        *,
        timeout: float = FORWARD_READY_TIMEOUT_S,
        probe: Callable[[int], bool] = probe_door,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Block until the door answers through the forward, or raise.

        ssh exits at once when it cannot bind or authenticate; a refused
        stream-local forward only shows itself on the first connection, so the
        probe is what finds it and ssh's stderr names the setting."""
        proc = self.popen
        if proc is None:
            raise OperationFailedError("the forward was not started")
        deadline = clock() + timeout
        while True:
            code = proc.poll()
            if code is not None:
                text = self._stderr()
                hint = forwarding_refusal_hint(text)
                if hint:
                    raise OperationFailedError(hint)
                detail = text.strip().splitlines()[-1] if text.strip() else f"ssh exited {code}"
                raise OperationFailedError(f"the port forward ended before it was ready: {detail}")
            if probe(self.port):
                return
            if clock() >= deadline:
                self.close()
                text = self._stderr()
                hint = forwarding_refusal_hint(text)
                raise OperationFailedError(
                    hint
                    or f"the editor's door did not answer on 127.0.0.1:{self.port} within "
                    f"{int(timeout)} seconds"
                )
            sleep(0.2)

    def wait(self) -> int:
        """Stay in the foreground until the forward ends; its exit status."""
        proc = self.popen
        return 0 if proc is None else proc.wait()

    def close(self) -> None:
        proc = self.popen
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def __enter__(self) -> Forward:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def open_in_browser(url: str, *, opener: Callable[[str], bool] = webbrowser.open) -> bool:
    """Open *url* in the default browser; ``False`` when there is none.

    A workstation with no browser is not an error (the address is printed)."""
    try:
        return bool(opener(url))
    except webbrowser.Error:
        return False


def open_in_named_browser(
    url: str,
    name: str,
    *,
    platform: str | None = None,
    run: Callable[..., subprocess.CompletedProcess[bytes]] | None = None,
    get: Callable[[str], webbrowser.BaseBrowser] | None = None,
) -> None:
    """Open *url* in the browser *name* (``--browser``), or raise.

    Never falls back to the default browser, and no message carries *url*
    (it holds the single-use login secret).

    macOS: ``open -a NAME`` first, with no URL, finds and starts the
    application ("Google Chrome", "Firefox", "Safari") or fails with a clear
    status; the link is then handed to it through ``osascript`` on stdin
    (``open location``), the way Python's own ``webbrowser`` opens one, so the
    secret is never on a command line. Elsewhere: ``webbrowser.get(NAME)``,
    which takes a registered name (``firefox``, ``chrome``, ``chromium``) or
    a command line with ``%s``; that browser's own command line carries the
    link, as the default browser's does."""
    import sys  # noqa: PLC0415

    name = name.strip()
    if not name:
        raise PreconditionError("--browser needs a browser name")
    if (platform or sys.platform) == "darwin":
        _open_on_macos(url, name, run or subprocess.run)
        return
    try:
        browser = (get or webbrowser.get)(name)
    except webbrowser.Error as exc:
        raise PreconditionError(
            f"No browser named '{name}' was found (tried Python's webbrowser registry and "
            "PATH). Name a browser such as firefox, chrome or chromium, or a command line "
            "with %s; or use --print-link and paste the link yourself."
        ) from exc
    try:
        opened = bool(browser.open(url))
    except (webbrowser.Error, OSError):
        opened = False
    if not opened:
        raise PreconditionError(
            f"The browser '{name}' did not open the login link. The link was not printed; "
            "run remo ide again, or use --print-link."
        )


def _applescript_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _open_on_macos(
    url: str, name: str, run: Callable[..., subprocess.CompletedProcess[bytes]]
) -> None:
    tried = f"tried: open -a '{name}'"
    try:
        found = run(
            ["open", "-a", name],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PreconditionError(f"Could not start the browser '{name}' ({tried}).") from exc
    if found.returncode != 0:
        raise PreconditionError(
            f"macOS has no application named '{name}' ({tried}). Name an installed "
            "browser as Finder shows it, such as 'Google Chrome', 'Firefox' or 'Safari'; "
            "or use --print-link and paste the link yourself."
        )
    script = (
        f"tell application {_applescript_string(name)} to open location "
        f"{_applescript_string(url)}\n"
    )
    try:
        handed = run(
            ["osascript", "-"],
            input=script.encode("utf-8"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise PreconditionError(
            f"Could not hand the login link to '{name}' (tried: osascript)."
        ) from exc
    if handed.returncode != 0:
        raise PreconditionError(
            f"'{name}' did not accept the login link (tried: osascript open location). "
            "The link was not printed; use --print-link to paste it yourself."
        )
