#!/usr/bin/env python3
"""remo-ide-door: the checks behind the editor's front door (spec 032).

Caddy is the door (owner decision OQ-3, 2026-12-15). This helper answers the
questions a static Caddy configuration cannot:

* the single-use, 120-second login link (FR-012) and the door cookie it is
  exchanged for (FR-013, FR-014);
* the Host and Origin rules that keep each project on its own loopback origin
  (FR-015, FR-016);
* whether the project is still enabled (FR-020, User Story 6 scenario 4);
* whether the project's adopted editor socket is a socket owned by this
  account and not a link (FR-019, research R3).

It listens on two unix sockets in the door's state folder, both mode 0600 in
a folder of mode 0700 that this account owns (FR-011):

* ``auth.sock``: HTTP, reached only by Caddy (``forward_auth`` and the
  ``/_remo/`` routes). Contract: specs/032-browser-session/contracts/door.md.
* ``ctl.sock``: one JSON line in, one JSON line out, for the host scripts:
  ``ping``, ``mint`` (a login secret, returned only on this socket and kept
  only in memory, as a SHA-256), ``logout`` (a new cookie key).

Python 3.8+ standard library only: it runs on every remote host remo
configures (Ansible already needs python3 there) and on local hosts.
Nothing here ever logs a secret, a cookie or a query string.
"""

from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import errno
import fcntl
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import signal
import socket
import socketserver
import stat
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from typing import Any, Dict, Iterator, Optional, Tuple
from urllib.parse import parse_qs, quote, urlsplit

LOGIN_TTL_SECONDS = 120
COOKIE_MAX_AGE_SECONDS = 30 * 24 * 3600
PENDING_LIMIT = 64
LOG_LIMIT_BYTES = 1024 * 1024
MARKER = ".remo-ide"

LABEL_RE = re.compile(r"^p[0-9a-f]{12}$")
HOST_ID_RE = re.compile(r"^h[0-9a-f]{10}$")
HOST_RE = re.compile(r"^(p[0-9a-f]{12})\.(h[0-9a-f]{10})\.localhost(?::([0-9]{1,5}))?$")
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
# ASCII digits only: str.isdigit() also accepts "²", which int() refuses.
EXPIRY_RE = re.compile(r"[0-9]{1,12}")
LENGTH_RE = re.compile(r"[0-9]{1,18}")
# What a login link may open (code-server's own query parameters): a path the
# HOST chose when it minted the link, never one the browser supplies.
OPEN_KINDS = ("folder", "workspace")
OPEN_PATH_LIMIT = 4096


class DoorError(Exception):
    """A refusal the command line reports as one line and exit status 1."""


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------


def project_label(name: str) -> str:
    """The loopback host label of a project (FR-016, reconciliation ruling 6).

    Derived, never the name itself: a project name may hold spaces and other
    characters a host name cannot.
    """
    return "p" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------------------
# The state folder (FR-011)
# ---------------------------------------------------------------------------


def check_private_dir(path: str, create: bool = False) -> None:
    """Refuse a folder that is a link, someone else's, or open to others."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        if not create:
            raise DoorError(f"the door's folder {path} does not exist")
        os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
        st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise DoorError(f"refusing the door's folder {path}: it is not a plain folder")
    if st.st_uid != os.getuid():
        raise DoorError(
            f"refusing the door's folder {path}: it is owned by uid {st.st_uid}, not you"
        )
    if st.st_mode & 0o077:
        raise DoorError(
            f"refusing the door's folder {path}: mode {stat.S_IMODE(st.st_mode):04o} "
            "lets others in; it must be 0700"
        )


def _read_private_file(path: str) -> Optional[bytes]:
    """Read a file only when it is a regular file of ours with mode 0600."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise DoorError(f"refusing {path}: it is a link")
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise DoorError(f"refusing {path}: not a private regular file of yours")
        return os.read(fd, 1 << 20)
    finally:
        os.close(fd)


def _staged_private_file(path: str, data: bytes) -> str:
    """Write *data* to a new 0600 file beside *path*; return its name."""
    tmp = f"{path}.tmp.{os.getpid()}.{secrets.token_hex(4)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        os.unlink(tmp)
        raise
    os.close(fd)
    return tmp


def _write_private_file(path: str, data: bytes) -> None:
    """Atomically replace *path* with a 0600 file holding *data*."""
    os.replace(_staged_private_file(path, data), path)


def _create_private_file(path: str, data: bytes) -> bool:
    """Atomically create *path* holding *data*; False when it already exists.

    ``link`` never replaces, so of two processes creating the same record at
    once exactly one wins and the other reads what the winner wrote.
    """
    tmp = _staged_private_file(path, data)
    try:
        os.link(tmp, path)
    except FileExistsError:
        return False
    finally:
        os.unlink(tmp)
    return True


@contextmanager
def _locked(path: str, shared: bool = False) -> Iterator[None]:
    """Hold a lock on *path* (created 0600, never through a link)."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


class State:
    """Paths and the small persistent records of one door."""

    def __init__(self, root: str) -> None:
        self.root = os.path.abspath(root)
        self.auth_sock = os.path.join(self.root, "auth.sock")
        self.ctl_sock = os.path.join(self.root, "ctl.sock")
        self.upstream = os.path.join(self.root, "upstream")
        self.projects_file = os.path.join(self.root, "projects.json")
        self.key_file = os.path.join(self.root, "cookie-key")
        self.host_id_file = os.path.join(self.root, "host-id")
        self.log_file = os.path.join(self.root, "refused.log")
        self.lock_file = os.path.join(self.root, "door.lock")
        self.projects_lock = os.path.join(self.root, "projects.lock")
        self.key_lock = os.path.join(self.root, "cookie-key.lock")

    def prepare(self) -> None:
        check_private_dir(self.root, create=True)
        check_private_dir(self.upstream, create=True)

    def host_id(self) -> str:
        raw = _read_private_file(self.host_id_file)
        if raw is None:
            value = "h" + secrets.token_hex(5)
            if _create_private_file(self.host_id_file, (value + "\n").encode("ascii")):
                return value
            raw = _read_private_file(self.host_id_file)  # another process won
        value = (raw or b"").decode("ascii", "replace").strip()
        if HOST_ID_RE.match(value):
            return value
        raise DoorError(f"refusing {self.host_id_file}: not a host id")

    def cookie_key(self) -> bytes:
        raw = _read_private_file(self.key_file)
        if raw is None:
            key = secrets.token_bytes(32)
            if _create_private_file(self.key_file, key):
                return key
            raw = _read_private_file(self.key_file)  # another process won
        if raw is not None and len(raw) == 32:
            return raw
        raise DoorError(f"refusing {self.key_file}: not a cookie key")

    def new_cookie_key(self) -> bytes:
        key = secrets.token_bytes(32)
        _write_private_file(self.key_file, key)
        return key

    def projects(self) -> Dict[str, Dict[str, str]]:
        raw = _read_private_file(self.projects_file)
        if raw is None:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise DoorError(f"refusing {self.projects_file}: not valid JSON")
        if not isinstance(data, dict) or data.get("version") != 1:
            raise DoorError(f"refusing {self.projects_file}: unknown format")
        projects = data.get("projects")
        if not isinstance(projects, dict):
            raise DoorError(f"refusing {self.projects_file}: unknown format")
        clean: Dict[str, Dict[str, str]] = {}
        for label, entry in projects.items():
            if (
                LABEL_RE.match(str(label))
                and isinstance(entry, dict)
                and isinstance(entry.get("name"), str)
                and isinstance(entry.get("dir"), str)
                and os.path.isabs(entry["dir"])
                and project_label(entry["name"]) == label
            ):
                clean[label] = {"name": entry["name"], "dir": entry["dir"]}
        return clean

    def save_projects(self, projects: Dict[str, Dict[str, str]]) -> None:
        body = json.dumps({"version": 1, "projects": projects}, indent=1, sort_keys=True)
        _write_private_file(self.projects_file, (body + "\n").encode("utf-8"))


def project_enabled(entry: Dict[str, str]) -> bool:
    """The marker must be a regular file in the project folder (FR-020)."""
    try:
        st = os.lstat(os.path.join(entry["dir"], MARKER))
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode)


def adopted_socket_ok(state: State, label: str) -> Tuple[bool, str]:
    """FR-019: the adopted socket must be a socket of ours, never a link."""
    path = os.path.join(state.upstream, label + ".sock")
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False, "the editor is not running"
    except OSError:
        return False, "the editor's socket cannot be checked"
    if stat.S_ISLNK(st.st_mode):
        return False, "the editor's socket is a link"
    if not stat.S_ISSOCK(st.st_mode):
        return False, "the editor's socket is not a socket"
    if st.st_uid != os.getuid():
        return False, "the editor's socket belongs to another account"
    return True, ""


def adopt_socket(state: State, label: str, source: str) -> None:
    """Move an editor's socket out of the folder its container can write.

    ``rename`` never follows a link, so what is checked after the move is what
    Caddy will connect to, and the container cannot swap it any more (research
    R3). Called by the launcher once the editor's socket exists.
    """
    if not LABEL_RE.match(label):
        raise DoorError("not a project label")
    check_private_dir(state.upstream)
    parent = os.path.dirname(os.path.abspath(source))
    try:
        st = os.lstat(source)
    except FileNotFoundError:
        raise DoorError(f"no editor socket at {source}")
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISSOCK(st.st_mode):
        raise DoorError(f"refusing {source}: it is not a socket")
    if st.st_uid != os.getuid():
        raise DoorError(f"refusing {source}: it belongs to uid {st.st_uid}, not you")
    target = os.path.join(state.upstream, label + ".sock")
    staging = os.path.join(state.upstream, f".{label}.{secrets.token_hex(4)}")
    os.rename(source, staging)
    ok, reason = _check_staged(staging)
    if not ok:
        try:
            os.unlink(staging)
        finally:
            raise DoorError(f"refusing the editor socket from {parent}: {reason}")
    os.replace(staging, target)


def _check_staged(path: str) -> Tuple[bool, str]:
    try:
        st = os.lstat(path)
    except OSError:
        return False, "it disappeared"
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISSOCK(st.st_mode):
        return False, "it was replaced by something that is not a socket"
    if st.st_uid != os.getuid():
        return False, "it belongs to another account"
    return True, ""


# ---------------------------------------------------------------------------
# Login secrets and cookies (FR-012, FR-013)
# ---------------------------------------------------------------------------


def split_target(uri: str) -> Tuple[str, str]:
    """The path and query of a request target, never raising.

    An origin-form target ("/...") is a path whatever follows its first
    slash: ``urlsplit("//evil/_remo/")`` would read ``evil`` as a host (and
    raises on ``//[x``), so the door would judge a path the editor never
    sees. Only an absolute-form target is parsed as a URL.
    """
    if not uri:
        return "/", ""
    if uri.startswith("/"):
        # A request target has no fragment: a "#" here is part of the path.
        path, _, query = uri.partition("?")
        return path, query
    try:
        parts = urlsplit(uri)
    except ValueError:
        return "/", ""
    return parts.path or "/", parts.query


def open_location(kind: Optional[str], path: Optional[str]) -> str:
    """Where a redeemed login link sends the browser: ``/`` or a same-origin
    ``/?folder=PATH`` / ``/?workspace=PATH`` (code-server's own parameters).

    *path* is the container's absolute path the host script chose when it
    minted the link; it is percent-encoded whole, so it can add no parameter
    and name no other origin. Raises DoorError for anything else."""
    if kind is None and path is None:
        return "/"
    if kind not in OPEN_KINDS or not isinstance(path, str):
        raise DoorError("a login link opens a folder or a workspace file")
    if (
        not path.startswith("/")
        or len(path) > OPEN_PATH_LIMIT
        or _CTRL_RE.search(path)
        or (kind == "workspace" and not path.endswith(".code-workspace"))
    ):
        raise DoorError("a login link opens an absolute folder or .code-workspace path")
    return f"/?{kind}={quote(path, safe='/')}"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


class Door:
    """In-memory login secrets plus the stateless cookie check."""

    def __init__(self, state: State, clock: Any = time.time) -> None:
        self.state = state
        self.clock = clock
        self.lock = threading.Lock()
        self.pending: Dict[str, Tuple[str, float, str]] = {}
        self.host_id = state.host_id()
        # A logout with no helper running writes the key under this lock: a
        # helper starting meanwhile waits for the new key (see _logout).
        with _locked(state.key_lock, shared=True):
            self.key = state.cookie_key()

    @property
    def cookie_name(self) -> str:
        return "remo_ide_" + self.host_id

    def _prune(self, now: float) -> None:
        for digest in [d for d, (_, exp, _) in self.pending.items() if exp <= now]:
            del self.pending[digest]

    def mint(self, label: str, location: str = "/") -> str:
        """A new single-use secret for *label*; redeeming it sends the
        browser to *location* (an ``open_location`` result)."""
        if label not in self.state.projects():
            raise DoorError("that project is not registered with the door")
        secret = secrets.token_urlsafe(32)  # 256 bits
        digest = hashlib.sha256(secret.encode("ascii")).hexdigest()
        now = self.clock()
        with self.lock:
            self._prune(now)
            if len(self.pending) >= PENDING_LIMIT:
                oldest = min(self.pending, key=lambda d: self.pending[d][1])
                del self.pending[oldest]
            self.pending[digest] = (label, now + LOGIN_TTL_SECONDS, location)
        return secret

    def redeem(self, label: str, secret: str) -> bool:
        """Accept a secret once, within its time, for its own project only."""
        return self.take(label, secret) is not None

    def take(self, label: str, secret: str) -> Optional[str]:
        """``redeem``, returning where the link sends the browser (or ``None``)."""
        digest = hashlib.sha256(secret.encode("utf-8", "replace")).hexdigest()
        now = self.clock()
        with self.lock:
            self._prune(now)
            entry = self.pending.pop(digest, None)
        if entry is None:
            return None
        if hmac.compare_digest(entry[0], label) and entry[1] > now:
            return entry[2]
        return None

    def logout(self) -> None:
        with self.lock:
            self.key = self.state.new_cookie_key()
            self.pending.clear()

    def _sign(self, label: str, expiry: int) -> str:
        msg = f"v1|{self.host_id}|{label}|{expiry}".encode("ascii")
        return _b64(hmac.new(self.key, msg, hashlib.sha256).digest())

    def make_cookie(self, label: str) -> str:
        expiry = int(self.clock()) + COOKIE_MAX_AGE_SECONDS
        value = f"v1.{label}.{expiry}.{self._sign(label, expiry)}"
        return (
            f"{self.cookie_name}={value}; Path=/; Max-Age={COOKIE_MAX_AGE_SECONDS}; "
            "HttpOnly; SameSite=Strict"
        )

    def cookie_ok(self, header: Optional[str], label: str) -> bool:
        if not header:
            return False
        values = []
        for part in header.split(";"):
            name, sep, value = part.strip().partition("=")
            if sep and name == self.cookie_name:
                values.append(value)
        for value in values:
            pieces = value.split(".")
            if len(pieces) != 4 or pieces[0] != "v1" or pieces[1] != label:
                continue
            if not EXPIRY_RE.fullmatch(pieces[2]) or int(pieces[2]) <= self.clock():
                continue
            # As bytes: compare_digest() refuses a str that is not ASCII, and
            # a Cookie header is read as latin-1.
            given = pieces[3].encode("utf-8", "surrogateescape")
            if hmac.compare_digest(given, self._sign(label, int(pieces[2])).encode("ascii")):
                return True
        return False


# ---------------------------------------------------------------------------
# The refusal log (FR-019: status and path, never a secret or a cookie)
# ---------------------------------------------------------------------------


_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_log_lock = threading.Lock()


def log_refusal(state: State, status: int, method: str, uri: str, reason: str) -> None:
    path = _CTRL_RE.sub("?", split_target(uri)[0])[:200]
    method = _CTRL_RE.sub("?", method or "-")[:16]
    line = (
        f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {status} {method} {path} {reason}\n"
    )
    with _log_lock:
        try:
            st = os.lstat(state.log_file)
            if stat.S_ISREG(st.st_mode) and st.st_size > LOG_LIMIT_BYTES:
                os.replace(state.log_file, state.log_file + ".1")
        except OSError:
            pass
        try:
            fd = os.open(
                state.log_file, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600
            )
        except OSError:
            return
        try:
            os.write(fd, line.encode("utf-8", "replace"))
        except OSError:
            pass  # best effort: the refusal is answered all the same
        finally:
            os.close(fd)


# ---------------------------------------------------------------------------
# HTTP on auth.sock
# ---------------------------------------------------------------------------


class Decision:
    def __init__(
        self,
        status: int,
        reason: str = "",
        headers: Optional[Dict[str, str]] = None,
        body: bytes = b"",
    ) -> None:
        self.status = status
        self.reason = reason
        self.headers = headers or {}
        self.body = body


def _text(status: int, reason: str) -> Decision:
    return Decision(
        status,
        reason,
        {"Content-Type": "text/plain; charset=utf-8"},
        (reason + "\n").encode("utf-8"),
    )


def decide(door: Door, method: str, uri: str, headers: Dict[str, str]) -> Decision:
    """The whole policy, as a pure function of one request (contracts/door.md).

    *method*/*uri* are the original request's (``X-Forwarded-*`` on the
    ``forward_auth`` call); *headers* holds lower-cased header names.
    """
    host = headers.get("host", "")
    match = HOST_RE.match(host)
    if not match or match.group(2) != door.host_id:
        return _text(403, "unknown host")
    label = match.group(1)
    projects = door.state.projects()
    entry = projects.get(label)
    if entry is None:
        return _text(403, "unknown project")
    own_origin = "http://" + host
    origin = headers.get("origin")
    upgrade = "websocket" in headers.get("upgrade", "").lower()
    if origin is not None and origin != own_origin:
        return _text(403, "foreign origin")
    if (upgrade or method not in SAFE_METHODS) and origin != own_origin:
        return _text(403, "origin required")
    fetch_site = headers.get("sec-fetch-site")
    fetch_mode = headers.get("sec-fetch-mode")
    if fetch_site in ("same-site", "cross-site") and not (
        fetch_mode == "navigate" and method in ("GET", "HEAD")
    ):
        return _text(403, "cross-origin request")

    path, query = split_target(uri)
    if path == "/_remo/login":
        if method not in ("GET", "HEAD"):
            return _text(405, "method not allowed")
        secret = (parse_qs(query).get("s") or [""])[0]
        location = door.take(label, secret) if secret else None
        if location is None:
            return _text(403, "login link refused")
        if not project_enabled(entry):
            return _text(403, "project not enabled")
        return Decision(
            302,
            "",
            {
                "Location": location,
                "Set-Cookie": door.make_cookie(label),
                "Cache-Control": "no-store",
            },
        )

    if not door.cookie_ok(headers.get("cookie"), label):
        return _text(401, "login required")
    if not project_enabled(entry):
        return _text(403, "project not enabled")

    if path in ("/_remo", "/_remo/"):
        rows = "".join(
            f"<li>{html.escape(e['name'])}: <code>remo ide HOST -p {html.escape(e['name'])}</code></li>"
            for e in sorted(projects.values(), key=lambda e: e["name"])
            if project_enabled(e)
        )
        body = (
            "<!doctype html><meta charset=utf-8><title>remo editors</title>"
            f"<h1>Editors on this host</h1><ul>{rows}</ul>"
        ).encode("utf-8")
        return Decision(
            200, "", {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store"}, body
        )
    if path.startswith("/_remo/") and path != "/_remo/auth":
        return _text(404, "no such route")

    ok, why = adopted_socket_ok(door.state, label)
    if not ok:
        return _text(502, why)
    return Decision(200, "", {"X-Remo-Label": label})


class AuthHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "remo-ide-door"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return  # never log requests: a query string can hold a login secret

    def _handle(self) -> None:
        door: Door = self.server.door  # type: ignore[attr-defined]
        headers = {k.lower(): v for k, v in self.headers.items()}
        method, uri = self.command, self.path
        forward_auth = split_target(self.path)[0] == "/_remo/auth"
        if forward_auth:
            method = headers.get("x-forwarded-method", "")
            uri = headers.get("x-forwarded-uri", "")
        length = headers.get("content-length", "0")
        if LENGTH_RE.fullmatch(length) and int(length) <= 65536:
            self.rfile.read(int(length))
        else:
            self.close_connection = True  # a body we will not read
        if "transfer-encoding" in headers:
            self.close_connection = True
        try:
            if forward_auth and not uri:
                # Only Caddy's forward_auth calls /_remo/auth, and it always
                # names the original request; the Caddyfile answers 404 to a
                # browser asking for it.
                decision = _text(404, "no such route")
            else:
                decision = decide(door, method, uri, headers)
        except DoorError as exc:
            decision = _text(500, str(exc))
        except Exception as exc:  # noqa: BLE001 - every request gets a logged refusal
            decision = _text(500, f"internal error ({type(exc).__name__})")
        if decision.status >= 400:
            log_refusal(door.state, decision.status, method, uri, decision.reason)
        self.send_response(decision.status)
        for name, value in decision.headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(decision.body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(decision.body)

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _handle


class _UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def get_request(self) -> Tuple[socket.socket, Any]:
        request, _ = super().get_request()
        return request, ("door", 0)


# ---------------------------------------------------------------------------
# ctl.sock
# ---------------------------------------------------------------------------


class CtlHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        door: Door = self.server.door  # type: ignore[attr-defined]
        line = self.rfile.readline(4096)
        try:
            request = json.loads(line.decode("utf-8"))
            op = request.get("op")
            if op == "ping":
                reply: Dict[str, Any] = {"ok": True, "host_id": door.host_id}
            elif op == "mint":
                label = str(request.get("label", ""))
                target = request.get("open")
                location = (
                    "/"
                    if target is None
                    else open_location(
                        target.get("kind") if isinstance(target, dict) else "",
                        target.get("path") if isinstance(target, dict) else None,
                    )
                )
                reply = {
                    "ok": True,
                    "label": label,
                    "host_id": door.host_id,
                    "secret": door.mint(label, location),
                    "location": location,
                }
            elif op == "logout":
                door.logout()
                reply = {"ok": True}
            else:
                reply = {"ok": False, "error": "unknown operation"}
        except DoorError as exc:
            reply = {"ok": False, "error": str(exc)}
        except (ValueError, AttributeError, UnicodeDecodeError, RecursionError):
            reply = {"ok": False, "error": "bad request"}
        except OSError as exc:
            reply = {"ok": False, "error": exc.strerror or "the door could not do that"}
        self.wfile.write((json.dumps(reply) + "\n").encode("utf-8"))


class _UnixCtlServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def ctl_call(state: State, request: Dict[str, Any], timeout: float = 5.0) -> Dict[str, Any]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(state.ctl_sock)
        sock.sendall((json.dumps(request) + "\n").encode("utf-8"))
        data = b""
        while not data.endswith(b"\n"):
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
    try:
        reply = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise DoorError("the door answered something unexpected")
    if not isinstance(reply, dict):
        raise DoorError("the door answered something unexpected")
    return reply


def _remove_stale_socket(path: str) -> None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(st.st_mode):
        raise DoorError(f"refusing to replace {path}: it is not a socket")
    os.unlink(path)


def _bind(server_cls: Any, path: str, handler: Any) -> Any:
    _remove_stale_socket(path)
    old = os.umask(0o177)
    try:
        server = server_cls(path, handler)
    finally:
        os.umask(old)
    os.chmod(path, 0o600)
    return server


def _take_lock(state: State) -> Optional[int]:
    """Hold ``door.lock`` for the helper's life; None when another holds it."""
    fd = os.open(state.lock_file, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
            return None
        raise
    return fd


def serve(state: State, ready: Optional[threading.Event] = None) -> int:
    """Run the helper; exit 0 at once when one already runs (idempotent)."""
    state.prepare()
    lock = _take_lock(state)
    if lock is None:
        print("remo-ide-door: already running", file=sys.stderr)
        return 0
    try:
        return _serve_locked(state, ready)
    finally:
        os.close(lock)


def _serve_locked(state: State, ready: Optional[threading.Event]) -> int:
    door = Door(state)
    # Check both places before binding either, so a refusal leaves nothing.
    for path in (state.auth_sock, state.ctl_sock):
        _remove_stale_socket(path)
    auth = _bind(_UnixHTTPServer, state.auth_sock, AuthHandler)
    try:
        ctl = _bind(_UnixCtlServer, state.ctl_sock, CtlHandler)
    except BaseException:
        auth.server_close()
        _remove_stale_socket(state.auth_sock)
        raise
    auth.door = door  # type: ignore[attr-defined]
    ctl.door = door  # type: ignore[attr-defined]
    stop = threading.Event()

    def _stop(*_: Any) -> None:
        stop.set()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
    threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (auth, ctl)]
    for t in threads:
        t.start()
    if ready is not None:
        ready.set()
    try:
        while not stop.wait(0.5):
            pass
    finally:
        for s in (auth, ctl):
            s.shutdown()
            s.server_close()
        for path in (state.auth_sock, state.ctl_sock):
            try:
                _remove_stale_socket(path)
            except (OSError, DoorError):
                pass
    return 0


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def _registration(state: State, name: str, directory: Optional[str], remove: bool) -> str:
    # remo's project-name rules (core/validation.py, remo-host): no empty
    # name, no control character, no path separator, no leading dot.
    if (
        not name
        or any(ord(c) < 0x20 or ord(c) == 0x7F for c in name)
        or "/" in name
        or name.startswith(".")
    ):
        raise DoorError("not a project name")
    label = project_label(name)
    if not remove and (not directory or not os.path.isabs(directory)):
        raise DoorError("--dir must be an absolute path")
    state.prepare()
    # Read-modify-write under a lock: two launches registering at once must
    # both be kept (door.lock is the running helper's, so not that one).
    with _locked(state.projects_lock):
        projects = state.projects()
        if remove:
            projects.pop(label, None)
        else:
            projects[label] = {"name": name, "dir": str(directory)}
        state.save_projects(projects)
    return label


def _logout(state: State) -> Dict[str, Any]:
    """End every cookie: through the running helper, else on disk.

    A new key on disk only counts when no helper runs: a running helper keeps
    its key in memory, so writing the file behind its back would report a
    logout while every cookie still works. ``door.lock`` says which it is. It
    is only probed, never held (a helper starting meanwhile would take that
    for another helper and exit); ``cookie-key.lock`` makes such a helper
    wait for the new key instead.
    """
    state.prepare()
    with _locked(state.key_lock):
        probe = _take_lock(state)
        if probe is not None:
            os.close(probe)
            # No helper running: a new key on disk ends every cookie, and no
            # login link outlives a helper.
            state.new_cookie_key()
            return {"ok": True}
    try:
        return ctl_call(state, {"op": "logout"})
    except OSError as exc:
        raise DoorError(
            f"the running door did not answer ({exc.strerror or exc}); nothing was logged out"
        )


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(prog="remo-ide-door")
    parser.add_argument("--state", required=True, help="the door's state folder (mode 0700)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    sub.add_parser("ping")
    sub.add_parser("logout")
    sub.add_parser("host-id")
    p_reg = sub.add_parser("register")
    p_reg.add_argument("--project", required=True)
    p_reg.add_argument("--dir", required=True)
    p_unreg = sub.add_parser("unregister")
    p_unreg.add_argument("--project", required=True)
    p_mint = sub.add_parser("mint")
    p_mint.add_argument("--project", required=True)
    p_open = p_mint.add_mutually_exclusive_group()
    p_open.add_argument("--folder", default=None, help="open this container folder after login")
    p_open.add_argument(
        "--workspace", default=None, help="open this container .code-workspace file after login"
    )
    p_adopt = sub.add_parser("adopt")
    p_adopt.add_argument("--project", required=True)
    p_adopt.add_argument("--socket", required=True)
    args = parser.parse_args(argv)
    state = State(args.state)
    try:
        if args.cmd == "serve":
            return serve(state)
        if args.cmd == "register":
            print(_registration(state, args.project, args.dir, remove=False))
            return 0
        if args.cmd == "unregister":
            _registration(state, args.project, None, remove=True)
            return 0
        if args.cmd == "host-id":
            state.prepare()
            print(state.host_id())
            return 0
        if args.cmd == "adopt":
            state.prepare()
            adopt_socket(state, project_label(args.project), args.socket)
            return 0
        check_private_dir(state.root)
        if args.cmd == "ping":
            reply = ctl_call(state, {"op": "ping"})
        elif args.cmd == "logout":
            reply = _logout(state)
        else:
            request: Dict[str, Any] = {"op": "mint", "label": project_label(args.project)}
            if args.folder is not None or args.workspace is not None:
                kind = "folder" if args.folder is not None else "workspace"
                path = args.folder if args.folder is not None else args.workspace
                open_location(kind, path)  # refuse a bad path before the door sees it
                request["open"] = {"kind": kind, "path": path}
            reply = ctl_call(state, request)
        if not reply.get("ok"):
            raise DoorError(str(reply.get("error", "the door refused")))
        # The minted secret is written to stdout only: the caller reads it
        # through its ssh channel and never prints or stores it (FR-012).
        print(json.dumps(reply))
        return 0
    except DoorError as exc:
        print(f"remo-ide-door: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"remo-ide-door: {exc.strerror or exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
