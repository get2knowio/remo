"""``remo home`` against a real loopback server (spec 042 SC-005): every refusal of
research R8, in order, with the backend recording that nothing reached it; the
response headers of every response class; the cookie's attributes."""

from __future__ import annotations

import socket
from collections.abc import Iterator

import pytest

from remo_cli.core.home_server import CONTENT_SECURITY_POLICY, HomeServer
from tests.home_http import LAUNCH, TARGET, Client, FakeBackend, Response, make_server

LAUNCH_BODY = {"target": TARGET, "action": "open"}
PROJECT_ORIGIN = "http://p0123456789ab.h0123456789.localhost:41234"


@pytest.fixture
def home() -> Iterator[tuple[HomeServer, FakeBackend, Client]]:
    server, backend, client = make_server()
    yield server, backend, client
    server.stop()


def test_the_listening_socket_is_loopback_only(home) -> None:  # noqa: ANN001
    server, _, _ = home
    assert server.socket_address[0] == "127.0.0.1"
    assert server.socket_address[0] not in ("0.0.0.0", "::", "")  # noqa: S104
    # and nothing answers on the machine's other addresses
    others = {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)} - {
        "127.0.0.1"
    }
    for address in others:
        with socket.socket() as s:
            s.settimeout(1)
            assert s.connect_ex((address, server.port)) != 0


def _refused(backend: FakeBackend) -> bool:
    """The backend was never reached by the refused request."""
    return not backend.calls


# ---------------------------------------------------------------------------
# R8, step by step: each refusal reaches no handler
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host",
    [
        "localhost:{port}",
        "evil.test",
        "p0123456789ab.h0123456789.localhost:{port}",
        "127.0.0.1",
        "127.0.0.1:1",
        "[::1]:{port}",
    ],
)
def test_step_1_a_wrong_host_is_421(home, host: str) -> None:  # noqa: ANN001
    server, backend, client = home
    wrong = host.format(port=server.port)
    for method, path in (
        ("GET", "/"),
        ("GET", "/api/inventory"),
        ("POST", "/api/launch"),
        ("GET", "/login?c=x"),
    ):
        res = client.request(method, path, host=wrong, body={} if method == "POST" else None)
        assert res.status == 421, (method, path)
    assert _refused(backend)


def test_a_missing_host_header_is_refused(home) -> None:  # noqa: ANN001
    server, backend, _ = home
    with socket.create_connection(("127.0.0.1", server.port), timeout=5) as s:
        s.sendall(b"GET / HTTP/1.0\r\n\r\n")
        data = s.recv(200)
    assert data.startswith(b"HTTP/1.") and b" 421 " in data.split(b"\r\n")[0]
    assert _refused(backend)


def test_step_2_unknown_paths_are_404(home) -> None:  # noqa: ANN001
    _, backend, client = home
    for path in (
        "/nope",
        "/api",
        "/api/",
        "/api/other",
        "/assets/other.js",
        "/../etc/passwd",
        "/assets/",
        "//nope",
        "/login/x",
        "/api/launch/a/b",
    ):
        assert client.request("GET", path).status == 404, path
    assert _refused(backend)


def test_step_2_wrong_methods_are_405_with_allow(home) -> None:  # noqa: ANN001
    _, backend, client = home
    for method, path, allow in (
        ("GET", "/api/launch", "POST"),
        ("PUT", "/api/launch", "POST"),
        ("DELETE", "/api/launch", "POST"),
        ("GET", "/api/refresh", "POST"),
        ("POST", "/api/inventory", "GET"),
        ("POST", "/", "GET"),
        ("PUT", "/api/inventory", "GET"),
        ("POST", f"/api/launch/{LAUNCH}", "GET"),
        ("PATCH", "/", "GET"),
        ("OPTIONS", "/api/launch", "POST"),
        ("HEAD", "/api/launch", "POST"),
    ):
        res = client.request(method, path, body={} if method in ("POST", "PUT", "PATCH") else None)
        assert res.status == 405, (method, path)
        assert res.headers["allow"] == allow
    assert _refused(backend)


def test_launching_by_get_never_launches(home) -> None:  # noqa: ANN001
    _, backend, client = home
    res = client.request("GET", f"/api/launch?target={TARGET}&action=open")
    assert res.status == 405
    assert not [c for c in backend.calls if c[0] == "launch"]


def test_step_3_no_cookie_a_bad_cookie_or_another_ports_cookie_is_401(home) -> None:  # noqa: ANN001
    server, backend, client = home
    name = server.session.cookie_name
    sid = client.cookie.split("=", 1)[1]  # type: ignore[union-attr]
    cookies: list[bool | str] = [
        False,
        f"{name}=wrong",
        f"{name}=",
        f"remo_home_1={sid}",
        f"other={sid}",
        f"{name}={sid}x",
    ]
    for cookie in cookies:
        for method, path in (
            ("GET", "/"),
            ("GET", "/api/inventory"),
            ("POST", "/api/launch"),
            ("GET", "/assets/home.js"),
            ("GET", f"/api/launch/{LAUNCH}"),
        ):
            res = client.request(
                method, path, cookie=cookie, body=LAUNCH_BODY if method == "POST" else None
            )
            assert res.status == 401, (cookie, method, path)
    assert _refused(backend)


def test_step_4_api_without_or_with_a_wrong_token_is_403(home) -> None:  # noqa: ANN001
    server, backend, client = home
    for token in (
        False,
        "",
        "wrong",
        server.session.csrf_token + "x",
        server.session.csrf_token[:-1],
    ):
        for method, path in (
            ("GET", "/api/inventory"),
            ("POST", "/api/refresh"),
            ("POST", "/api/launch"),
            ("GET", f"/api/launch/{LAUNCH}"),
        ):
            res = client.request(
                method, path, token=token, body=LAUNCH_BODY if method == "POST" else None
            )
            assert res.status == 403, (token, method, path)
            assert res.json["error"]["kind"] == "forbidden"
    assert _refused(backend)


@pytest.mark.parametrize(
    ("origin", "extra"),
    [
        (False, {}),  # no Origin at all
        ("http://evil.test", {}),
        (PROJECT_ORIGIN, {}),  # a project's IDE origin
        ("null", {}),
        ("http://localhost:{port}", {}),
        ("https://127.0.0.1:{port}", {}),
        (True, {"Sec-Fetch-Site": "cross-site"}),
        (True, {"Sec-Fetch-Site": "same-site"}),
        (True, {"Sec-Fetch-Site": "none"}),
    ],
)
def test_step_5_foreign_or_missing_origin_is_403_for_every_post(home, origin, extra) -> None:  # noqa: ANN001
    server, backend, client = home
    if isinstance(origin, str):
        origin = origin.format(port=server.port)
    for path, body in (("/api/refresh", {}), ("/api/launch", LAUNCH_BODY)):
        res = client.request("POST", path, body=body, origin=origin, extra=extra)
        assert res.status == 403, (origin, extra, path)
    assert _refused(backend)


def test_step_5_same_origin_posts_pass(home) -> None:  # noqa: ANN001
    _, backend, client = home
    res = client.request(
        "POST", "/api/launch", body=LAUNCH_BODY, extra={"Sec-Fetch-Site": "same-origin"}
    )
    assert res.status == 202
    assert ("launch", TARGET, "open", False) in backend.calls


def test_step_6_the_body_must_be_json_small_and_closed(home) -> None:  # noqa: ANN001
    _, backend, client = home
    assert (
        client.request(
            "POST", "/api/launch", raw=b"target=x", content_type="application/x-www-form-urlencoded"
        ).status
        == 415
    )
    assert client.request("POST", "/api/launch", raw=b"{}", content_type="text/plain").status == 415
    assert client.request("POST", "/api/launch", raw=b"{}", content_type=None).status == 415
    assert client.request("POST", "/api/launch", raw=b"{not json").status == 400
    assert client.request("POST", "/api/launch", raw=b"[1]").status == 400
    assert client.request("POST", "/api/launch", raw=b'"x"').status == 400
    assert client.request("POST", "/api/launch", raw=b"\xff\xfe").status == 400
    big = b'{"target": "' + b"A" * 5000 + b'"}'
    assert client.request("POST", "/api/launch", raw=big).status == 413
    for extra_key in (
        "command",
        "path",
        "url",
        "host",
        "port",
        "ssh_options",
        "user",
        "argv",
        "cwd",
    ):
        res = client.request("POST", "/api/launch", body={**LAUNCH_BODY, extra_key: "x"})
        assert res.status == 400, extra_key
    assert _refused(backend)


def test_a_forged_target_is_a_404_from_the_backends_registry(home) -> None:  # noqa: ANN001
    from remo_cli.core.errors import UnknownTargetError

    _, backend, client = home
    backend.launch_error = UnknownTargetError("not issued")
    res = client.request("POST", "/api/launch", body={"target": "t_" + "Z" * 22, "action": "open"})
    assert res.status == 404 and res.json["error"]["kind"] == "unknown-target"


def test_the_validation_order_is_host_then_route_then_session_then_token_then_origin(home) -> None:  # noqa: ANN001
    server, _, client = home
    bad_host = "evil.test"
    # everything wrong at once: the first failing step answers
    assert (
        client.request(
            "PUT", "/nope", host=bad_host, cookie=False, token=False, origin=False
        ).status
        == 421
    )
    assert client.request("PUT", "/nope", cookie=False, token=False, origin=False).status == 404
    assert (
        client.request("PUT", "/api/launch", cookie=False, token=False, origin=False).status == 405
    )
    assert (
        client.request(
            "POST", "/api/launch", cookie=False, token=False, origin=False, body={}
        ).status
        == 401
    )
    assert client.request("POST", "/api/launch", token=False, origin=False, body={}).status == 403
    assert client.request("POST", "/api/launch", origin=False, body={}).status == 403
    assert client.request("POST", "/api/launch", body={}).status == 400


# ---------------------------------------------------------------------------
# headers (FR-043, no CORS)
# ---------------------------------------------------------------------------


def _assert_headers(res: Response) -> None:
    h = res.headers
    assert h["content-security-policy"] == CONTENT_SECURITY_POLICY
    assert h["content-security-policy"] == (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    )
    assert h["x-frame-options"] == "DENY"
    assert h["cache-control"] == "no-store"
    assert h["referrer-policy"] == "no-referrer"
    assert h["x-content-type-options"] == "nosniff"
    assert h["cross-origin-opener-policy"] == "same-origin"
    assert h["cross-origin-resource-policy"] == "same-origin"
    assert not [k for k in h if k.startswith("access-control-")]


def test_every_response_class_carries_the_headers(home) -> None:  # noqa: ANN001
    server, backend, client = home
    code = server.session.issue_code()
    backend.launch_error = None
    responses = {
        "page": client.request("GET", "/"),
        "asset-js": client.request("GET", "/assets/home.js"),
        "asset-css": client.request("GET", "/assets/home.css"),
        "api": client.request("GET", "/api/inventory"),
        "api-202": client.request("POST", "/api/launch", body=LAUNCH_BODY),
        "api-error": client.request("POST", "/api/launch", body={"x": 1}),
        "api-404": client.request("GET", f"/api/launch/{LAUNCH}"),
        "api-403": client.request("GET", "/api/inventory", token=False),
        "error-401": client.request("GET", "/", cookie=False),
        "error-404": client.request("GET", "/nope"),
        "error-405": client.request("PUT", "/", body={}),
        "error-421": client.request("GET", "/", host="evil.test"),
        "login-redirect": client.request("GET", f"/login?c={code}", cookie=False),
        "login-invalid": client.request("GET", "/login?c=bad", cookie=False),
    }
    assert responses["login-redirect"].status == 303
    for name, res in responses.items():
        _assert_headers(res)
        assert res.status in (200, 202, 303, 400, 401, 403, 404, 405, 421), name


def test_no_cors_preflight_is_ever_answered(home) -> None:  # noqa: ANN001
    _, backend, client = home
    res = client.request(
        "OPTIONS",
        "/api/launch",
        origin=PROJECT_ORIGIN,
        extra={
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-remo-home-token",
        },
    )
    assert res.status == 405 and not [k for k in res.headers if k.startswith("access-control-")]
    assert _refused(backend)


def test_the_session_cookie_attributes(home) -> None:  # noqa: ANN001
    server, _, client = home
    code = server.session.issue_code()
    res = client.request("GET", f"/login?c={code}", cookie=False)
    attrs = [part.strip() for part in res.headers["set-cookie"].split(";")]
    assert attrs[0].startswith(f"{server.session.cookie_name}=")
    assert attrs[1:] == ["HttpOnly", "SameSite=Strict", "Path=/"]
    assert not [
        a for a in attrs if a.lower().startswith(("domain", "max-age", "expires", "secure"))
    ]


def test_a_stalled_client_does_not_stop_the_server(home) -> None:  # noqa: ANN001
    server, _, client = home
    with socket.create_connection(("127.0.0.1", server.port), timeout=5) as slow:
        slow.sendall(b"POST /api/launch HTTP/1.0\r\nHost: 127.0.0.1\r\n")
        assert client.request("GET", "/api/inventory").status == 200
