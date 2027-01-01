"""The loopback HTTP server behind ``remo home`` (spec 042).

Layer: core. Generic mechanics only: a closed route table, the request
validation order of research R8, response headers, JSON envelopes and the
static page. What Home *does* is a :class:`HomeBackend` it is given, so core
never imports providers.

Security posture (FR-040..FR-044): the listener is bound to ``127.0.0.1`` only;
every request is checked for ``Host``, route, session cookie, anti-forgery
token, ``Origin`` and body shape, in that order, before any handler runs; no
CORS header is ever sent; nothing is cacheable; no secret is logged.

The anti-forgery token is never part of a response a cookie alone can obtain
(#383). Cookies are not scoped by port, so another server on ``127.0.0.1`` that
the person visits receives Home's cookie; were the token in the page, that
server could fetch ``/`` and read it. The token is handed over once, at sign-in,
in the fragment of the redirect (``/#t=TOKEN``): a fragment is never sent to a
server, never logged and never part of a ``Referer``. The page keeps it in that
tab's ``sessionStorage`` (scoped to Home's exact origin, port included) and
removes it from the address bar. At most ``MAX_CONCURRENT_REQUESTS`` requests
are handled at once; a connection beyond that is answered 503 without a thread.
"""

from __future__ import annotations

import json
import re
import socket
import sys
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any, Protocol, TextIO
from urllib.parse import parse_qs, urlsplit

from remo_cli.core.errors import (
    ConsentRequiredError,
    OperationFailedError,
    PreconditionError,
    ProviderError,
    TargetChangedError,
    UnknownTargetError,
)
from remo_cli.core.home_security import HomeSession, redact

__all__ = [
    "ACTIONS",
    "ASSETS",
    "BIND_ADDRESS",
    "CONTENT_SECURITY_POLICY",
    "MAX_BODY_BYTES",
    "MAX_CONCURRENT_REQUESTS",
    "TOKEN_FRAGMENT_KEY",
    "HomeBackend",
    "HomeServer",
]

#: Loopback only (FR-001, FR-046): never ``0.0.0.0``, never ``::``.
BIND_ADDRESS = "127.0.0.1"
MAX_BODY_BYTES = 4096
#: The closed set of actions the browser may ask for (FR-042).
ACTIONS = ("open", "start-and-open")
#: Socket timeout per request: a stalled client never holds a thread for long.
REQUEST_TIMEOUT_S = 15.0
#: Requests handled at once (#383). Every Home request is short (a launch is a
#: background job polled by short requests), so this is far above what one page
#: needs; it bounds the threads a local process can make Home hold.
MAX_CONCURRENT_REQUESTS = 32

CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)

#: Static assets of the page: URL path -> (package file, content type).
ASSETS: dict[str, tuple[str, str]] = {
    "/assets/home.js": ("home.js", "text/javascript; charset=utf-8"),
    "/assets/home.css": ("home.css", "text/css; charset=utf-8"),
    "/assets/remo-icon.svg": ("remo-icon.svg", "image/svg+xml"),
    "/assets/remo-wordmark.svg": ("remo-wordmark.svg", "image/svg+xml"),
}
_HTML_TYPE = "text/html; charset=utf-8"
#: The fragment key that carries the token from the sign-in redirect to the page.
TOKEN_FRAGMENT_KEY = "t"
#: How long a connection over the cap waits for a slot before it is answered 503.
_SLOT_GRACE_S = 0.05
_BUSY_BODY = b"Home is busy. Retry in a moment.\n"
#: The whole answer to a connection over the cap: written by the accept loop, no thread.
_BUSY_RESPONSE = (
    b"HTTP/1.0 503 Service Unavailable\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n"
    b"Cache-Control: no-store\r\n"
    b"Retry-After: 1\r\n"
    b"Connection: close\r\n"
    b"Content-Length: " + str(len(_BUSY_BODY)).encode() + b"\r\n\r\n" + _BUSY_BODY
)

_TARGET_RE = re.compile(r"^t_[A-Za-z0-9_-]{22}$")
_LAUNCH_ID_RE = re.compile(r"^l_[A-Za-z0-9_-]{22}$")
_LAUNCH_POLL_RE = re.compile(r"^/api/launch/([^/]+)$")

#: Closed route table: path -> allowed methods. ``/api/launch/<id>`` is matched separately.
_ROUTES: dict[str, tuple[str, ...]] = {
    "/login": ("GET",),
    "/": ("GET",),
    "/assets/home.js": ("GET",),
    "/assets/home.css": ("GET",),
    "/assets/remo-icon.svg": ("GET",),
    "/assets/remo-wordmark.svg": ("GET",),
    "/api/inventory": ("GET",),
    "/api/refresh": ("POST",),
    "/api/launch": ("POST",),
}

_FIXED_MESSAGES: dict[int, str] = {
    400: "The request is malformed.",
    401: "Sign in with the link Home printed or opened in your browser.",
    403: "The request was refused.",
    404: "Not found.",
    405: "That method is not allowed here.",
    413: "The request body is too large.",
    415: "The request body must be JSON.",
    421: "Wrong host.",
    500: "Home hit an unexpected error. Run `remo home --verbose` and retry.",
}
_KIND_BY_STATUS: dict[int, str] = {
    400: "bad-request",
    401: "unauthenticated",
    403: "forbidden",
    404: "not-found",
    405: "method-not-allowed",
    413: "bad-request",
    415: "bad-request",
    421: "forbidden",
    500: "failed",
}


class HomeBackend(Protocol):
    """What the server asks of the application (implemented in providers/home.py)."""

    def inventory(self) -> dict[str, Any]:
        """The ``GET /api/inventory`` body."""
        ...

    def refresh(self) -> bool:
        """Start (or join) a discovery; whether one is running."""
        ...

    def launch(self, target: str, action: str, confirm_start: bool) -> str:
        """Start or join a launch job; its id. Raises the typed errors of core/errors.py."""
        ...

    def launch_status(self, launch_id: str) -> dict[str, Any] | None:
        """The ``GET /api/launch/<id>`` body, or ``None`` for an unknown id."""
        ...


def _asset_bytes(name: str) -> bytes:
    return resources.files("remo_cli.core").joinpath("home_assets", name).read_bytes()


class _Server(ThreadingHTTPServer):
    """A ``ThreadingHTTPServer`` that runs at most *max_concurrent* handler threads.

    A connection that finds every slot taken (after a grace of
    ``_SLOT_GRACE_S``) is answered ``503`` by the accept loop itself and closed:
    no thread is created for it and the loop never waits longer than that. A
    flood of connections, or clients that stall until the socket timeout, can
    neither exhaust threads nor block a later request once a slot frees, and
    ``shutdown()`` is never held up."""

    daemon_threads = True
    allow_reuse_address = True
    home: HomeServer

    def __init__(
        self,
        server_address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        *,
        max_concurrent: int = MAX_CONCURRENT_REQUESTS,
    ) -> None:
        if max_concurrent < 1:
            raise ValueError("max_concurrent must be at least 1")
        self._slots = threading.BoundedSemaphore(max_concurrent)
        super().__init__(server_address, handler)

    def process_request(self, request: Any, client_address: Any) -> None:
        # A short grace, not an unbounded wait: a handler that has just answered
        # frees its slot a moment after its client reads the response.
        if not self._slots.acquire(timeout=_SLOT_GRACE_S):
            self._refuse_busy(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()  # the thread never started: its slot is free again
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def _refuse_busy(self, request: socket.socket) -> None:
        try:
            request.settimeout(0.05)
            try:
                # Take what the client already sent, so closing does not reset
                # the connection before it can read the 503.
                request.recv(65536)
            except OSError:
                pass
            request.sendall(_BUSY_RESPONSE)
        except OSError:
            pass
        finally:
            self.shutdown_request(request)


class _Handler(BaseHTTPRequestHandler):
    server: _Server  # type: ignore[assignment]
    timeout = REQUEST_TIMEOUT_S
    server_version = "remo-home"
    sys_version = ""

    # ----------------------------------------------------------------- logging

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Protocol errors from http.server (bad request line, ...): never headers or bodies.
        home = self.server.home
        if home.verbose:
            home.log(redact(format % args, token=home.session.csrf_token))

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        home = self.server.home
        if home.verbose:
            path = urlsplit(self.path).path  # never the query: it can carry a code
            home.log(f"{self.command} {redact(path, token=home.session.csrf_token)} {code}")

    # ---------------------------------------------------------------- dispatch

    def do_GET(self) -> None:
        self._dispatch()

    def do_POST(self) -> None:
        self._dispatch()

    def do_PUT(self) -> None:
        self._dispatch()

    def do_DELETE(self) -> None:
        self._dispatch()

    def do_PATCH(self) -> None:
        self._dispatch()

    def do_HEAD(self) -> None:
        self._dispatch()

    def do_OPTIONS(self) -> None:
        self._dispatch()

    def _dispatch(self) -> None:
        home = self.server.home
        try:
            self._route(home)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception as exc:  # noqa: BLE001 - never a traceback to the browser (FR-026)
            home.log_error(exc)
            try:
                self._refuse(500, api=urlsplit(self.path).path.startswith("/api/"))
            except OSError:
                self.close_connection = True

    def _route(self, home: HomeServer) -> None:
        session = home.session
        parts = urlsplit(self.path)
        path = parts.path
        method = self.command
        is_api = path.startswith("/api/")

        # (1) Host: exactly Home's own loopback address and port.
        if not session.check_host(self.headers.get("Host")):
            return self._refuse(421, api=is_api)

        # (2) The route and method are in the closed table.
        poll = _LAUNCH_POLL_RE.match(path)
        allowed: tuple[str, ...] | None
        if path in _ROUTES:
            allowed = _ROUTES[path]
        elif poll is not None:
            allowed = ("GET",)
        else:
            allowed = None
        if allowed is None:
            return self._refuse(404, api=is_api)
        if method not in allowed:
            return self._refuse(405, api=is_api, allow=", ".join(allowed))

        # (3) A session of this run (everything but the sign-in itself).
        if path == "/login":
            return self._login(home, parts.query)
        if not session.check_session(self.headers.get("Cookie")):
            return self._refuse(401, api=is_api)

        # (4) /api/*: the per-run anti-forgery token. This is what keeps a holder of
        # the cookie alone out (another 127.0.0.1 port receives it, #383): the token
        # is in no response a cookie can fetch. It also covers GET /api/*, which
        # step 5 does not: a page on another origin cannot read the token, and
        # cannot add the header without a CORS preflight, which Home refuses (405,
        # no Access-Control-* header ever).
        if is_api and not session.check_token(self.headers.get("X-Remo-Home-Token")):
            return self._refuse(403, api=True)

        # (5) State-changing requests: Home's own Origin, exactly - same ORIGIN, not
        # same site: a page on another 127.0.0.1 port is same-site and is refused,
        # since its browser sends its own Origin. A missing Sec-Fetch-Site passes
        # only with Home's exact Origin (older browsers send no Fetch metadata).
        if method != "GET" and not session.check_origin(
            self.headers.get("Origin"), self.headers.get("Sec-Fetch-Site")
        ):
            return self._refuse(403, api=is_api)

        # (6) The body: JSON, small, only known keys.
        body: dict[str, Any] = {}
        if method == "POST":
            parsed = self._read_body()
            if parsed is None:
                return
            body = parsed
        if poll is not None:
            return self._poll_launch(home, poll.group(1))
        if path == "/":
            return self._page()
        if path in ASSETS:
            return self._asset(path)
        if path == "/api/inventory":
            return self._send_json(200, home.backend.inventory())
        if path == "/api/refresh":
            return self._refresh(home, body)
        return self._launch(home, body)

    # ------------------------------------------------------------------ bodies

    def _read_body(self) -> dict[str, Any] | None:
        """The request's JSON object, or ``None`` after answering a refusal."""
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._refuse(415, api=True)
            return None
        if self.headers.get("Transfer-Encoding"):
            self._refuse(400, api=True)
            return None
        raw_length = self.headers.get("Content-Length")
        try:
            length = int(raw_length) if raw_length is not None else -1
        except ValueError:
            length = -1
        if length < 0:
            self._refuse(400, api=True)
            return None
        if length > MAX_BODY_BYTES:
            self._refuse(413, api=True)
            return None
        data = self.rfile.read(length) if length else b""
        try:
            body = json.loads(data.decode("utf-8")) if data else None
        except (UnicodeDecodeError, ValueError):
            self._refuse(400, api=True)
            return None
        if not isinstance(body, dict):
            self._refuse(400, api=True)
            return None
        return body

    # ---------------------------------------------------------------- handlers

    def _login(self, home: HomeServer, query: str) -> None:
        values = parse_qs(query).get("c", [])
        sid = home.session.redeem(values[0] if len(values) == 1 else None)
        if sid is None:
            self.close_connection = True
            return self._sign_in_page(401)
        # The token travels only here, in the fragment of the redirect (#383): the
        # browser keeps a fragment to itself (never sent, logged or in a Referer),
        # and this response is obtainable only with a fresh sign-in code.
        self.send_response(303)
        self._common_headers()
        self.send_header("Location", f"/#{TOKEN_FRAGMENT_KEY}={home.session.csrf_token}")
        self.send_header("Set-Cookie", home.session.cookie_header(sid))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _page(self) -> None:
        # The same bytes for every session: a cookie alone never yields the token (#383).
        self._send(200, _asset_bytes("index.html"), _HTML_TYPE)

    def _asset(self, path: str) -> None:
        name, ctype = ASSETS[path]
        self._send(200, _asset_bytes(name), ctype)

    def _refresh(self, home: HomeServer, body: dict[str, Any]) -> None:
        if body:
            return self._refuse(400, api=True)
        discovering = self._guarded(home.backend.refresh)
        if discovering is not None:
            self._send_json(202, {"discovering": bool(discovering)})

    def _launch(self, home: HomeServer, body: dict[str, Any]) -> None:
        if not set(body) <= {"target", "action", "confirm_start"}:
            # No command, path, URL, host, port or ssh option is ever accepted (FR-042).
            return self._refuse(400, api=True)
        target = body.get("target")
        action = body.get("action")
        confirm = body.get("confirm_start", False)
        if (
            not isinstance(target, str)
            or not _TARGET_RE.match(target)
            or not isinstance(action, str)
            or action not in ACTIONS
            or not isinstance(confirm, bool)
        ):
            return self._refuse(400, api=True)
        launch_id = self._guarded(lambda: home.backend.launch(target, action, confirm))
        if launch_id is not None:
            self._send_json(202, {"launch": launch_id})

    def _poll_launch(self, home: HomeServer, launch_id: str) -> None:
        if not _LAUNCH_ID_RE.match(launch_id):
            return self._refuse(404, api=True)
        status = home.backend.launch_status(launch_id)
        if status is None:
            return self._refuse(404, api=True, kind="unknown-target", message="Unknown launch.")
        self._send_json(200, status)

    def _guarded(self, call: Callable[[], Any]) -> Any:
        """Run a backend call; answer a typed error with its envelope and return ``None``."""
        home = self.server.home
        try:
            return call()
        except ProviderError as exc:
            status, envelope = home.envelope_for(exc)
            self._send_json(status, envelope)
            return None

    # ----------------------------------------------------------------- output

    def _common_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")

    def _send(
        self, status: int, body: bytes, content_type: str, *, allow: str | None = None
    ) -> None:
        self.send_response(status)
        self._common_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if allow:
            self.send_header("Allow", allow)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        self._send(status, (json.dumps(payload) + "\n").encode("utf-8"), "application/json")

    def _sign_in_page(self, status: int) -> None:
        text = (
            "<!doctype html><meta charset=utf-8><title>remo home</title>"
            "<p>This sign-in link is not valid: it was already used, has expired, or is not Home's. "
            "Press Enter in the terminal running <code>remo home</code> for a fresh link.</p>"
        )
        self._send(status, text.encode("utf-8"), _HTML_TYPE)

    def _refuse(
        self,
        status: int,
        *,
        api: bool = False,
        allow: str | None = None,
        kind: str | None = None,
        message: str | None = None,
    ) -> None:
        """A refusal with a fixed reason and no data. ``/api/*`` gets the envelope."""
        self.close_connection = True
        text = message or _FIXED_MESSAGES.get(status, "Refused.")
        if api:
            envelope = {
                "error": {
                    "kind": kind or _KIND_BY_STATUS.get(status, "failed"),
                    "message": text,
                    "next_step": None,
                }
            }
            self._send(
                status,
                (json.dumps(envelope) + "\n").encode("utf-8"),
                "application/json",
                allow=allow,
            )
            return
        if status == 401:
            return self._sign_in_page(401)
        page = f"<!doctype html><meta charset=utf-8><title>remo home</title><p>{text}</p>"
        self._send(status, page.encode("utf-8"), _HTML_TYPE, allow=allow)


class HomeServer:
    """One Home: a loopback listener, its :class:`HomeSession` and a backend.

    Binding happens in the constructor, so a busy port is refused before
    anything else starts (FR-002). ``port=None`` lets the OS choose.
    """

    def __init__(
        self,
        backend: HomeBackend,
        *,
        port: int | None = None,
        verbose: bool = False,
        stderr: TextIO | None = None,
        max_concurrent_requests: int = MAX_CONCURRENT_REQUESTS,
    ) -> None:
        if port is not None and not 1 <= port <= 65535:
            raise PreconditionError(f"--port {port}: a port is 1 to 65535")
        self.backend = backend
        self.verbose = verbose
        self._stderr = stderr
        self._lock = threading.Lock()
        try:
            self._httpd = _Server(
                (BIND_ADDRESS, 0 if port is None else port),
                _Handler,
                max_concurrent=max_concurrent_requests,
            )
        except OSError as exc:
            raise PreconditionError(
                f"Port {port} cannot be used on {BIND_ADDRESS} ({exc.strerror or exc}). "
                "Omit --port to let Home choose a free port."
            ) from exc
        self._httpd.home = self
        self.port: int = self._httpd.server_address[1]
        self.session = HomeSession(self.port)
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ control

    @property
    def address(self) -> str:
        """Home's address (no secret): the one line printed on stdout (FR-003)."""
        return f"{self.session.origin}/"

    @property
    def socket_address(self) -> tuple[str, int]:
        host, port = self._httpd.server_address[:2]
        return str(host), int(port)

    def issue_login_link(self) -> str:
        """A fresh single-use sign-in link (the only way in)."""
        return self.session.login_link(self.session.issue_code())

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="remo-home-http",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        """Stop accepting requests and release the port. Idempotent."""
        if self._thread is not None:
            self._httpd.shutdown()
            self._thread.join(timeout=5)
            self._thread = None
        try:
            self._httpd.server_close()
        except OSError:
            pass

    # ------------------------------------------------------------------ logging

    def log(self, line: str) -> None:
        stream = self._stderr if self._stderr is not None else sys.stderr
        with self._lock:
            try:
                print(line, file=stream, flush=True)
            except (OSError, ValueError):
                pass

    def log_error(self, exc: BaseException) -> None:
        """An unexpected failure: its details go to stderr under ``--verbose`` only, sanitized."""
        if self.verbose:
            self.log(
                redact(
                    f"unexpected error: {type(exc).__name__}: {exc}", token=self.session.csrf_token
                )
            )

    # ----------------------------------------------------------------- envelopes

    def envelope_for(self, exc: ProviderError) -> tuple[int, dict[str, Any]]:
        """HTTP status and the error envelope of a typed error (FR-026)."""
        token = self.session.csrf_token
        message = redact(str(exc), token=token)
        step: str | None
        if isinstance(exc, UnknownTargetError):
            status, kind, step = 404, "unknown-target", "Refresh the list."
        elif isinstance(exc, TargetChangedError):
            status, kind, step = 409, "target-changed", "Refresh the list."
        elif isinstance(exc, ConsentRequiredError):
            status, kind, step = 409, "consent-required", "Confirm the start in the page."
        elif isinstance(exc, PreconditionError):
            status, kind, step = 409, "blocked", getattr(exc, "next_step", None)
        elif isinstance(exc, OperationFailedError):
            status, kind, step = 502, "failed", getattr(exc, "next_step", None)
        else:
            status, kind, step = 500, "failed", None
        error: dict[str, Any] = {"kind": kind, "message": message, "next_step": step}
        if isinstance(exc, ConsentRequiredError):
            error["cost_notice"] = redact(exc.cost_notice, token=token)
        return status, {"error": error}
