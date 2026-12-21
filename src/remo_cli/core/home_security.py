"""Sign-in codes, sessions, the anti-forgery token and request checks for
``remo home`` (spec 042 FR-004, FR-004a, FR-040, FR-041, FR-044).

Layer: core (pure, stdlib only). Everything lives in the memory of one Home
process: nothing here is written to disk, and two Home processes share nothing
(each has its own port, cookie name, token and codes).
"""

from __future__ import annotations

import hmac
import re
import secrets
import time
from collections.abc import Callable

__all__ = [
    "CODE_TTL_S",
    "MAX_CODES",
    "HomeSession",
    "redact",
]

#: A sign-in code is valid this long, and only until first use (FR-004).
CODE_TTL_S = 300.0
#: At most this many codes are outstanding; the oldest is dropped (data-model.md).
MAX_CODES = 8

#: ``c=`` (sign-in code), ``s=`` (editor login secret), ``t=`` (the token in the
#: sign-in redirect's fragment, #383).
_QUERY_SECRET = re.compile(r"(?i)\b([cst])=[^&\s\"'<>]+")


def redact(text: str, *, token: str | None = None) -> str:
    """Remove sign-in codes, editor login secrets and the token from *text* (FR-044).

    Layered on top of ``core.diagnostics.sanitize`` (which Home also applies to
    every message): this hides the ``c=`` and ``s=`` query values of the two
    kinds of link Home handles, the ``t=`` fragment value of the sign-in
    redirect, and the anti-forgery token when given."""
    from remo_cli.core.diagnostics import sanitize

    out = _QUERY_SECRET.sub(lambda m: f"{m.group(1)}=[redacted]", text)
    if token:
        out = out.replace(token, "[redacted]")
    return sanitize(out)


class HomeSession:
    """The authentication state of one running Home (data-model.md HomeSession).

    ``issue_code()`` hands out a single-use sign-in code; ``redeem(code)``
    turns it into a session id; ``check_session(cookie_header)`` tells whether
    a request carries a session of this run. ``csrf_token`` is the per-run
    anti-forgery token every ``/api/*`` request must present.
    """

    def __init__(self, port: int, *, clock: Callable[[], float] = time.monotonic) -> None:
        if not 1 <= port <= 65535:
            raise ValueError(f"port {port} is outside 1-65535")
        self.port = port
        self.origin = f"http://127.0.0.1:{port}"
        self.host_header = f"127.0.0.1:{port}"
        # 256 bits each: unguessable by another user of this workstation's loopback.
        self.csrf_token = secrets.token_urlsafe(32)
        # Cookies are not scoped by port, so the port is part of the name: a
        # session of another Home on this machine is simply not seen (FR-004a).
        self.cookie_name = f"remo_home_{port}"
        self.codes: dict[str, float] = {}
        self.sessions: set[str] = set()
        self._clock = clock

    # ------------------------------------------------------------------ codes

    def issue_code(self) -> str:
        """A fresh single-use sign-in code (256 bits), valid for ``CODE_TTL_S``."""
        self._expire()
        code = secrets.token_urlsafe(32)
        self.codes[code] = self._clock() + CODE_TTL_S
        while len(self.codes) > MAX_CODES:
            del self.codes[next(iter(self.codes))]  # dicts keep insertion order: the oldest
        return code

    def login_link(self, code: str) -> str:
        """The link a person opens (or is given) to sign in; carries the secret code."""
        return f"{self.origin}/login?c={code}"

    def redeem(self, code: str | None) -> str | None:
        """Consume *code*; a new session id, or ``None`` (unknown, used or expired)."""
        if not code:
            return None
        self._expire()
        match = None
        for known in self.codes:
            if hmac.compare_digest(known.encode(), code.encode()):
                match = known
        if match is None:
            return None
        del self.codes[match]  # single use: gone before anything else happens
        sid = secrets.token_urlsafe(32)
        self.sessions.add(sid)
        return sid

    def _expire(self) -> None:
        now = self._clock()
        for code in [c for c, expires in self.codes.items() if expires <= now]:
            del self.codes[code]

    # --------------------------------------------------------------- sessions

    def cookie_header(self, session_id: str) -> str:
        """The ``Set-Cookie`` value: HttpOnly, SameSite=Strict, no Domain, no Max-Age (FR-004)."""
        return f"{self.cookie_name}={session_id}; HttpOnly; SameSite=Strict; Path=/"

    def session_from_cookies(self, cookie_header: str | None) -> str | None:
        """The first value of this Home's cookie in a ``Cookie`` header, if any."""
        values = self._session_values(cookie_header)
        return values[0] if values else None

    def check_session(self, cookie_header: str | None) -> bool:
        """Whether *cookie_header* carries a session of this run.

        Every value under this Home's cookie name is considered, not only the
        first: another server on this loopback address can set a cookie of the
        same name (cookies are not scoped by port) with a longer path, which the
        browser sends first; it must not hide the real session."""
        candidates = self._session_values(cookie_header)
        ok = False
        for sid in candidates:
            for known in self.sessions:
                if hmac.compare_digest(known.encode(), sid.encode()):
                    ok = True
        return ok

    def _session_values(self, cookie_header: str | None) -> list[str]:
        if not cookie_header:
            return []
        values = []
        for part in cookie_header.split(";"):
            name, sep, value = part.strip().partition("=")
            if sep and name == self.cookie_name and value:
                values.append(value)
        return values

    # ----------------------------------------------------------- request checks

    def check_token(self, supplied: str | None) -> bool:
        """The anti-forgery token, compared in constant time; empty or missing fails."""
        if not supplied:
            return False
        return hmac.compare_digest(self.csrf_token.encode(), supplied.encode())

    def check_host(self, host: str | None) -> bool:
        """``Host`` must be exactly Home's loopback address and port (DNS-rebinding defense)."""
        return host == self.host_header

    def check_origin(self, origin: str | None, sec_fetch_site: str | None) -> bool:
        """For state-changing requests: ``Origin`` is Home's own and ``Sec-Fetch-Site``,
        when sent, says ``same-origin``. A missing, ``null`` or foreign Origin
        (including any project IDE origin) is refused (FR-041).

        Same origin, not same site: a page on another ``127.0.0.1`` port is
        same-site with Home (sites ignore the port), so ``same-site`` is refused
        and the Origin must match scheme, host and port exactly. A browser always
        sends its page's true Origin on a POST, so a missing ``Sec-Fetch-Site``
        with Home's exact Origin can only be Home's page in a browser without
        Fetch metadata. A non-browser client can forge both headers; it is kept
        out by the token, which it cannot obtain with the cookie alone (#383)."""
        if origin != self.origin:
            return False
        return sec_fetch_site is None or sec_fetch_site == "same-origin"
