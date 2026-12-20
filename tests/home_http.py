"""A fake ``HomeBackend`` and a tiny HTTP client for the ``remo home`` server tests (spec 042)."""

from __future__ import annotations

import http.client
import json
from dataclasses import dataclass, field
from typing import Any

from remo_cli.core.home_server import HomeServer

TARGET = "t_" + "A" * 22
LAUNCH = "l_" + "B" * 22

INVENTORY: dict[str, Any] = {
    "generated_at": "2026-12-20T10:00:00Z",
    "discovering": False,
    "hosts": [
        {
            "name": "box",
            "context": "remote",
            "state": "reachable",
            "billable": False,
            "observed_at": "2026-12-20T10:00:01Z",
            "error": None,
            "next_step": None,
            "forward": "none",
        }
    ],
    "rows": [
        {
            "target": TARGET,
            "project": "api",
            "host": "box",
            "context": "remote",
            "host_state": "reachable",
            "billable": False,
            "ide": "enabled",
            "container": "running",
            "terminals": 1,
            "freshness": "live",
            "observed_at": "2026-12-20T10:00:01Z",
            "action": "open",
            "reason": None,
            "next_step": None,
        }
    ],
    "unlisted_entries": 0,
    "empty_hint": None,
}


@dataclass
class FakeBackend:
    """Records every call; what it answers is set by the test."""

    calls: list[tuple[Any, ...]] = field(default_factory=list)
    inventory_body: dict[str, Any] = field(
        default_factory=lambda: json.loads(json.dumps(INVENTORY))
    )
    launch_error: BaseException | None = None
    statuses: dict[str, dict[str, Any]] = field(default_factory=dict)

    def inventory(self) -> dict[str, Any]:
        self.calls.append(("inventory",))
        return self.inventory_body

    def refresh(self) -> bool:
        self.calls.append(("refresh",))
        return True

    def launch(self, target: str, action: str, confirm_start: bool) -> str:
        self.calls.append(("launch", target, action, confirm_start))
        if self.launch_error is not None:
            raise self.launch_error
        return LAUNCH

    def launch_status(self, launch_id: str) -> dict[str, Any] | None:
        self.calls.append(("launch_status", launch_id))
        return self.statuses.get(launch_id)


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    raw: bytes

    @property
    def json(self) -> Any:
        return json.loads(self.raw)

    @property
    def text(self) -> str:
        return self.raw.decode("utf-8", "replace")


class Client:
    """Talks to one Home with full control over every header (Host, Origin, Cookie, token)."""

    def __init__(self, server: HomeServer) -> None:
        self.server = server
        self.cookie: str | None = None
        #: The token as a browser receives it: only from the sign-in redirect (#383).
        self.token: str | None = None

    def sign_in(self) -> None:
        code = self.server.session.issue_code()
        res = self.request("GET", f"/login?c={code}", cookie=False)
        assert res.status == 303, res.text
        self.cookie = res.headers["set-cookie"].split(";")[0]
        self.token = res.headers["location"].removeprefix("/#t=")

    def request(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        raw: bytes | None = None,
        host: str | None = None,
        cookie: bool | str = True,
        token: bool | str = True,
        origin: str | bool | None = True,
        content_type: str | None = "application/json",
        extra: dict[str, str] | None = None,
    ) -> Response:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", host if host is not None else self.server.session.host_header)
            if isinstance(cookie, str):
                conn.putheader("Cookie", cookie)
            elif cookie and self.cookie:
                conn.putheader("Cookie", self.cookie)
            if isinstance(token, str):
                conn.putheader("X-Remo-Home-Token", token)
            elif token:
                conn.putheader("X-Remo-Home-Token", self.token or self.server.session.csrf_token)
            if isinstance(origin, str):
                conn.putheader("Origin", origin)
            elif origin is True and method != "GET":
                conn.putheader("Origin", self.server.session.origin)
            payload = (
                raw
                if raw is not None
                else (json.dumps(body).encode() if body is not None else None)
            )
            if method in ("POST", "PUT", "PATCH"):
                if content_type:
                    conn.putheader("Content-Type", content_type)
                conn.putheader("Content-Length", str(len(payload or b"")))
            for key, value in (extra or {}).items():
                conn.putheader(key, value)
            conn.endheaders(payload if method in ("POST", "PUT", "PATCH") else None)
            res = conn.getresponse()
            data = res.read()
            return Response(res.status, {k.lower(): v for k, v in res.getheaders()}, data)
        finally:
            conn.close()


def make_server(
    backend: FakeBackend | None = None, **kwargs: Any
) -> tuple[HomeServer, FakeBackend, Client]:
    backend = backend or FakeBackend()
    server = HomeServer(backend, **kwargs)
    server.start()
    client = Client(server)
    client.sign_in()
    return server, backend, client
