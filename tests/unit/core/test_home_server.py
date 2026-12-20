"""``remo home``'s HTTP server with a fake backend (spec 042): routes, shapes, envelopes, page contract."""

from __future__ import annotations

import io
import re
from collections.abc import Iterator
from importlib import resources
from typing import Any

import pytest

from remo_cli.core.errors import (
    ConsentRequiredError,
    OperationFailedError,
    PreconditionError,
    TargetChangedError,
    UnknownTargetError,
)
from remo_cli.core.home_server import ACTIONS, ASSETS, HomeServer
from tests.home_http import INVENTORY, LAUNCH, TARGET, Client, FakeBackend, make_server

LAUNCH_BODY = {"target": TARGET, "action": "open"}


@pytest.fixture
def home() -> Iterator[tuple[HomeServer, FakeBackend, Client]]:
    server, backend, client = make_server()
    yield server, backend, client
    server.stop()


# ---------------------------------------------------------------------------
# the page and its assets
# ---------------------------------------------------------------------------


def test_the_page_carries_the_token_and_no_placeholder(home) -> None:  # noqa: ANN001
    server, _, client = home
    res = client.request("GET", "/")
    assert res.status == 200 and res.headers["content-type"].startswith("text/html")
    assert f'content="{server.session.csrf_token}"' in res.text
    assert "__REMO_HOME_TOKEN__" not in res.text


@pytest.mark.parametrize("path", sorted(ASSETS))
def test_assets_are_served_from_package_data(home, path: str) -> None:  # noqa: ANN001
    _, _, client = home
    res = client.request("GET", path)
    assert res.status == 200
    assert (
        res.raw
        == resources.files("remo_cli.core").joinpath("home_assets", ASSETS[path][0]).read_bytes()
    )


def test_the_page_and_assets_need_a_session(home) -> None:  # noqa: ANN001
    _, _, client = home
    for path in ("/", *ASSETS):
        assert client.request("GET", path, cookie=False).status == 401


def test_login_redeems_once_and_redirects_home(home) -> None:  # noqa: ANN001
    server, _, client = home
    code = server.session.issue_code()
    ok = client.request("GET", f"/login?c={code}", cookie=False)
    assert ok.status == 303 and ok.headers["location"] == "/"
    assert "HttpOnly" in ok.headers["set-cookie"]
    again = client.request("GET", f"/login?c={code}", cookie=False)
    assert again.status == 401 and "set-cookie" not in again.headers
    assert client.request("GET", "/login", cookie=False).status == 401
    assert client.request("GET", f"/login?c={code}&c=x", cookie=False).status == 401


# ---------------------------------------------------------------------------
# inventory and refresh
# ---------------------------------------------------------------------------


def test_inventory_is_the_backends_document(home) -> None:  # noqa: ANN001
    _, backend, client = home
    res = client.request("GET", "/api/inventory")
    assert res.status == 200 and res.json == INVENTORY
    assert ("inventory",) in backend.calls


def test_refresh_answers_202_and_accepts_only_an_empty_object(home) -> None:  # noqa: ANN001
    _, backend, client = home
    res = client.request("POST", "/api/refresh", body={})
    assert res.status == 202 and res.json == {"discovering": True}
    assert backend.calls.count(("refresh",)) == 1
    assert client.request("POST", "/api/refresh", body={"x": 1}).status == 400
    assert client.request("POST", "/api/refresh", raw=b"").status == 400  # a body is required
    assert backend.calls.count(("refresh",)) == 1


# ---------------------------------------------------------------------------
# launch
# ---------------------------------------------------------------------------


def test_launch_answers_202_with_the_job_id_and_passes_the_request_through(home) -> None:  # noqa: ANN001
    _, backend, client = home
    res = client.request(
        "POST",
        "/api/launch",
        body={**LAUNCH_BODY, "action": "start-and-open", "confirm_start": True},
    )
    assert res.status == 202 and res.json == {"launch": LAUNCH}
    assert res.headers["cache-control"] == "no-store"
    assert ("launch", TARGET, "start-and-open", True) in backend.calls


def test_confirm_start_defaults_to_false(home) -> None:  # noqa: ANN001
    _, backend, client = home
    client.request("POST", "/api/launch", body=LAUNCH_BODY)
    assert ("launch", TARGET, "open", False) in backend.calls


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"target": TARGET},
        {"action": "open"},
        {"target": "t_short", "action": "open"},
        {"target": TARGET, "action": "rm -rf"},
        {"target": TARGET, "action": "open", "confirm_start": "yes"},
        {"target": 5, "action": "open"},
        {"target": TARGET, "action": ["open"]},
        [],
    ],
)
def test_malformed_launch_requests_are_400_and_reach_no_backend(home, body: Any) -> None:  # noqa: ANN001
    _, backend, client = home
    res = client.request("POST", "/api/launch", body=body)
    assert res.status == 400 and res.json["error"]["kind"] == "bad-request"
    assert not [c for c in backend.calls if c[0] == "launch"]


def test_the_action_set_is_closed() -> None:
    assert ACTIONS == ("open", "start-and-open")


def test_poll_returns_the_status_and_never_caches(home) -> None:  # noqa: ANN001
    _, backend, client = home
    running = {
        "launch": LAUNCH,
        "state": "running",
        "stage": "opening",
        "address": None,
        "url": None,
        "error": None,
    }
    backend.statuses[LAUNCH] = running
    res = client.request("GET", f"/api/launch/{LAUNCH}")
    assert res.status == 200 and res.json == running
    assert res.headers["cache-control"] == "no-store"
    ready = {
        **running,
        "state": "ready",
        "stage": "forwarding",
        "address": "http://p.h.localhost:1",
        "url": "http://p.h.localhost:1/_remo/login?s=" + "S" * 20,
    }
    backend.statuses[LAUNCH] = ready
    assert client.request("GET", f"/api/launch/{LAUNCH}").json == ready


def test_an_unknown_launch_id_is_a_404_envelope(home) -> None:  # noqa: ANN001
    _, _, client = home
    res = client.request("GET", f"/api/launch/{LAUNCH}")
    assert res.status == 404 and res.json["error"]["kind"] == "unknown-target"
    assert client.request("GET", "/api/launch/not-an-id").status == 404
    assert client.request("GET", "/api/launch/" + "l_" + "x" * 80).status == 404


# ---------------------------------------------------------------------------
# error envelopes (FR-026)
# ---------------------------------------------------------------------------


def test_consent_required_is_409_with_the_cost_notice(home) -> None:  # noqa: ANN001
    _, backend, client = home
    backend.launch_error = ConsentRequiredError(
        "Starting 'ec' can cost money.", cost_notice="It bills per hour."
    )
    res = client.request("POST", "/api/launch", body={**LAUNCH_BODY, "action": "start-and-open"})
    assert res.status == 409
    err = res.json["error"]
    assert err["kind"] == "consent-required" and err["cost_notice"] == "It bills per hour."
    assert err["message"] and err["next_step"]


def test_target_changed_is_409(home) -> None:  # noqa: ANN001
    _, backend, client = home
    backend.launch_error = TargetChangedError("The host entry changed.")
    res = client.request("POST", "/api/launch", body=LAUNCH_BODY)
    assert res.status == 409 and res.json["error"]["kind"] == "target-changed"
    assert res.json["error"]["next_step"] == "Refresh the list."


def test_unknown_target_is_404(home) -> None:  # noqa: ANN001
    _, backend, client = home
    backend.launch_error = UnknownTargetError("Home did not issue that target.")
    res = client.request("POST", "/api/launch", body=LAUNCH_BODY)
    assert res.status == 404 and res.json["error"]["kind"] == "unknown-target"


def test_blocked_and_failed_errors_map_to_their_kinds(home) -> None:  # noqa: ANN001
    _, backend, client = home
    backend.launch_error = PreconditionError("not enabled")
    assert (
        client.request("POST", "/api/launch", body=LAUNCH_BODY).json["error"]["kind"] == "blocked"
    )
    backend.launch_error = OperationFailedError("ssh broke")
    res = client.request("POST", "/api/launch", body=LAUNCH_BODY)
    assert res.status == 502 and res.json["error"]["kind"] == "failed"


def test_refused_and_failed_job_envelopes_carry_the_next_step(home) -> None:  # noqa: ANN001
    _, backend, client = home
    for state, kind in (("refused", "blocked"), ("failed", "failed")):
        backend.statuses[LAUNCH] = {
            "launch": LAUNCH,
            "state": state,
            "stage": "checking",
            "address": None,
            "url": None,
            "error": {"kind": kind, "message": "why", "next_step": "remo ide box -p api"},
        }
        body = client.request("GET", f"/api/launch/{LAUNCH}").json
        assert body["error"] == {"kind": kind, "message": "why", "next_step": "remo ide box -p api"}


def test_an_unexpected_exception_is_a_fixed_500_with_no_traceback(home) -> None:  # noqa: ANN001
    _, backend, client = home

    def boom() -> dict[str, Any]:
        raise RuntimeError("secret detail /home/me/.ssh/id_ed25519")

    backend.inventory = boom  # type: ignore[method-assign]
    res = client.request("GET", "/api/inventory")
    assert res.status == 500
    assert res.json["error"]["kind"] == "failed"
    for leak in ("RuntimeError", "Traceback", "secret detail", "id_ed25519", 'File "'):
        assert leak not in res.text
    # and the server is still serving
    assert client.request("GET", "/").status == 200


def test_unexpected_details_go_to_stderr_only_under_verbose_and_sanitized() -> None:
    sink = io.StringIO()
    server, backend, client = make_server(verbose=True, stderr=sink)
    try:
        token = server.session.csrf_token

        def boom() -> dict[str, Any]:
            raise RuntimeError(f"leaked token {token} and ghp_abcdefghijklmnopqrstuvwxyz0123456789")

        backend.inventory = boom  # type: ignore[method-assign]
        client.request("GET", "/api/inventory")
    finally:
        server.stop()
    log = sink.getvalue()
    assert "unexpected error: RuntimeError" in log
    assert token not in log and "ghp_abcdefghijklmnopqrstuvwxyz0123456789" not in log


def test_quiet_servers_log_nothing() -> None:
    sink = io.StringIO()
    server, backend, client = make_server(stderr=sink)
    try:
        backend.inventory = lambda: 1 / 0  # type: ignore[method-assign, assignment]
        client.request("GET", "/api/inventory")
        client.request("GET", "/")
    finally:
        server.stop()
    assert sink.getvalue() == ""


# ---------------------------------------------------------------------------
# the page and server agree (research R2, constitution IV "not applicable" justification)
# ---------------------------------------------------------------------------

ASSET_DIR = resources.files("remo_cli.core").joinpath("home_assets")
HOST_KEYS = set(INVENTORY["hosts"][0])
ROW_KEYS = set(INVENTORY["rows"][0])
INVENTORY_KEYS = set(INVENTORY)
STATUS_KEYS = {"launch", "state", "stage", "address", "url", "error"}
ERROR_KEYS = {"kind", "message", "next_step", "cost_notice"}
#: variable name used by home.js -> the JSON shape it holds
SHAPES = {
    "inv": INVENTORY_KEYS,
    "host": HOST_KEYS,
    "row": ROW_KEYS,
    "status": STATUS_KEYS,
    "error": ERROR_KEYS,
}


def _js_reads(source: str) -> dict[str, set[str]]:
    reads: dict[str, set[str]] = {name: set() for name in SHAPES}
    for var, prop in re.findall(r"\b(inv|host|row|status|error)\.([a-z_]+)\b", source):
        reads[var].add(prop)
    return reads


@pytest.mark.parametrize("var", sorted(SHAPES))
def test_every_json_field_the_page_reads_exists_in_the_contract(var: str) -> None:
    reads = _js_reads(ASSET_DIR.joinpath("home.js").read_text(encoding="utf-8"))
    assert reads[var], f"home.js never reads a field of {var}: the contract test lost its grip"
    assert reads[var] <= SHAPES[var], f"home.js reads {sorted(reads[var] - SHAPES[var])} from {var}"


def test_the_page_reads_what_it_displays() -> None:
    reads = _js_reads(ASSET_DIR.joinpath("home.js").read_text(encoding="utf-8"))
    assert {
        "project",
        "host",
        "action",
        "reason",
        "next_step",
        "target",
        "ide",
        "container",
        "terminals",
        "freshness",
        "observed_at",
    } <= reads["row"]
    assert {"name", "state", "context", "billable", "forward", "error"} <= reads["host"]
    assert {"discovering", "rows", "hosts", "empty_hint", "generated_at"} <= reads["inv"]


@pytest.mark.parametrize("name", ["index.html", "home.js", "home.css"])
def test_the_page_has_no_inline_handlers_scripts_or_external_urls(name: str) -> None:
    text = ASSET_DIR.joinpath(name).read_text(encoding="utf-8")
    ci = re.IGNORECASE
    assert not re.search(r"\son[a-z]+\s*=", text, ci), "inline event handler"
    assert not re.search(r"<script(?![^>]*\ssrc=)[^>]*>", text, ci), "inline script body"
    assert not re.search(r"<style", text, ci), "inline style block"
    assert not re.search(r"\sstyle\s*=", text, ci), "inline style attribute"
    assert not re.search(
        r"(?:https?:)?//(?!127\.0\.0\.1)[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
        text.replace("http://www.w3.org", ""),
    ), "external URL"
    assert "eval(" not in text and "innerHTML" not in text
    assert "document.write" not in text


def test_the_page_names_its_token_meta_and_header() -> None:
    html = ASSET_DIR.joinpath("index.html").read_text(encoding="utf-8")
    js = ASSET_DIR.joinpath("home.js").read_text(encoding="utf-8")
    assert 'name="remo-home-token"' in html and "__REMO_HOME_TOKEN__" in html
    assert 'meta[name="remo-home-token"]' in js and "X-Remo-Home-Token" in js
    assert "/assets/home.js" in html and "/assets/home.css" in html


def test_the_page_never_shows_or_stores_the_editor_login_url() -> None:
    js = ASSET_DIR.joinpath("home.js").read_text(encoding="utf-8")
    for storage in (
        "localStorage",
        "sessionStorage",
        "document.cookie",
        "console.log",
        "history.pushState",
    ):
        assert storage not in js
    assert "status.address" in js  # the address (no secret) is what is displayed


def test_the_launch_flow_opens_the_tab_before_the_request_and_isolates_it() -> None:
    js = ASSET_DIR.joinpath("home.js").read_text(encoding="utf-8")
    assert js.index('window.open("about:blank"') < js.index('"/api/launch"')
    assert "opener = null" in js and '"noopener"' in js
    assert "Open project tab" in js


def test_a_joined_launch_without_the_url_never_leaves_a_blank_tab() -> None:
    # Only one poll receives the single-use URL; a second click that joined the
    # same job gets "ready" with url null and must not strand its about:blank tab.
    js = ASSET_DIR.joinpath("home.js").read_text(encoding="utf-8")
    ready = js[js.index('status.state === "ready") {') :]
    ready = ready[: ready.index("} else {")]
    assert "tab.location.href = status.address" in ready
    assert "tab.close()" in ready


def test_the_consent_dialog_shows_the_cost_notice_and_cancel_sends_nothing() -> None:
    js = ASSET_DIR.joinpath("home.js").read_text(encoding="utf-8")
    assert "cost_notice" in js and "consent-cancel" in js
    cancel = js[js.index('$("consent-cancel").onclick') :]
    assert "api(" not in cancel.split("};")[0]  # the cancel handler makes no request
