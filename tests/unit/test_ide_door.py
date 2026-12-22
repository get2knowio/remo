"""The editor's front door: remo-ide-door and its Caddy configuration (spec 032).

Contract: specs/032-browser-session/contracts/door.md. The policy is tested
row by row through ``decide()``; the sockets, the command line and ``serve``
are tested for real on unix sockets in a short private folder. Nothing here
reaches a network, a container engine or a remo host.
"""

from __future__ import annotations

import http.client
import importlib.util
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import jinja2
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLE = REPO_ROOT / "ansible" / "roles" / "ide"
HELPER = ROLE / "files" / "remo_ide_door.py"
CADDYFILE = ROLE / "templates" / "Caddyfile.j2"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("remo_ide_door", HELPER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["remo_ide_door"] = module
    # No __pycache__ beside the role's files: the wheel ships that folder.
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


door_mod = _load()


class Clock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def short() -> Iterator[Path]:
    """A short private folder under /tmp (socket paths have a length limit)."""
    d = Path(tempfile.mkdtemp(prefix="ide", dir="/tmp"))
    d.chmod(0o700)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _socket_at(path: Path) -> socket.socket:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(str(path))
    s.listen(1)
    return s


class World:
    """A door with one registered, enabled project and its adopted socket."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.state = door_mod.State(str(root / "door"))
        self.state.prepare()
        self.clock = Clock()
        self.project_dir = root / "my app"
        self.project_dir.mkdir()
        (self.project_dir / ".remo-ide").touch()
        self.name = "my app"
        self.label = door_mod._registration(
            self.state, self.name, str(self.project_dir), remove=False
        )
        self.door = door_mod.Door(self.state, clock=self.clock)
        self.host = f"{self.label}.{self.door.host_id}.localhost:7777"
        self.origin = "http://" + self.host
        self.sockets: list[socket.socket] = []

    def serve_editor(self) -> None:
        src = self.root / "cs.sock"
        self.sockets.append(_socket_at(src))
        door_mod.adopt_socket(self.state, self.label, str(src))

    def cookie(self) -> str:
        return self.door.make_cookie(self.label).split(";", 1)[0]

    def headers(self, **extra: str) -> dict[str, str]:
        h = {"host": self.host}
        h.update({k.replace("_", "-"): v for k, v in extra.items()})
        return h

    def close(self) -> None:
        for s in self.sockets:
            s.close()


@pytest.fixture
def world(short: Path) -> Iterator[World]:
    w = World(short)
    try:
        yield w
    finally:
        w.close()


def decide(w: World, method: str, uri: str, headers: dict[str, str]):
    return door_mod.decide(w.door, method, uri, headers)


# ---------------------------------------------------------------------------
# Names and the private folder
# ---------------------------------------------------------------------------


def test_project_label_is_derived_and_stable() -> None:
    label = door_mod.project_label("my app")
    assert label == door_mod.project_label("my app")
    assert door_mod.LABEL_RE.match(label)
    assert label != door_mod.project_label("my-app")


def test_private_dir_is_created_0700(short: Path) -> None:
    path = short / "a" / "door"
    door_mod.check_private_dir(str(path), create=True)
    assert stat.S_IMODE(path.stat().st_mode) == 0o700


def test_private_dir_missing_without_create_is_refused(short: Path) -> None:
    with pytest.raises(door_mod.DoorError, match="does not exist"):
        door_mod.check_private_dir(str(short / "nope"))


def test_private_dir_refuses_a_link(short: Path) -> None:
    real = short / "real"
    real.mkdir(mode=0o700)
    (short / "link").symlink_to(real)
    with pytest.raises(door_mod.DoorError, match="not a plain folder"):
        door_mod.check_private_dir(str(short / "link"))


def test_private_dir_refuses_a_file(short: Path) -> None:
    (short / "f").write_text("x")
    with pytest.raises(door_mod.DoorError, match="not a plain folder"):
        door_mod.check_private_dir(str(short / "f"))


def test_private_dir_refuses_an_open_mode(short: Path) -> None:
    d = short / "open"
    d.mkdir()
    d.chmod(0o750)
    with pytest.raises(door_mod.DoorError, match="must be 0700"):
        door_mod.check_private_dir(str(d))


def test_private_files_refuse_links_and_open_modes(short: Path) -> None:
    target = short / "t"
    target.write_bytes(b"x")
    target.chmod(0o600)
    (short / "l").symlink_to(target)
    with pytest.raises(door_mod.DoorError, match="is a link"):
        door_mod._read_private_file(str(short / "l"))
    target.chmod(0o644)
    with pytest.raises(door_mod.DoorError, match="not a private regular file"):
        door_mod._read_private_file(str(target))
    assert door_mod._read_private_file(str(short / "missing")) is None


def test_written_records_are_0600(world: World) -> None:
    for name in ("host-id", "cookie-key", "projects.json"):
        assert stat.S_IMODE((world.root / "door" / name).stat().st_mode) == 0o600
    assert stat.S_IMODE((world.root / "door" / "upstream").stat().st_mode) == 0o700


def test_host_id_is_kept_and_checked(world: World) -> None:
    assert door_mod.HOST_ID_RE.match(world.door.host_id)
    assert world.state.host_id() == world.door.host_id
    door_mod._write_private_file(world.state.host_id_file, b"not-an-id\n")
    with pytest.raises(door_mod.DoorError, match="not a host id"):
        world.state.host_id()


def test_a_cookie_key_of_the_wrong_size_is_refused(world: World) -> None:
    door_mod._write_private_file(world.state.key_file, b"short")
    with pytest.raises(door_mod.DoorError, match="not a cookie key"):
        world.state.cookie_key()


@pytest.mark.parametrize(
    "body, message",
    [
        (b"{", "not valid JSON"),
        (b"[]", "unknown format"),
        (b'{"version": 2, "projects": {}}', "unknown format"),
        (b'{"version": 1, "projects": []}', "unknown format"),
    ],
)
def test_a_malformed_projects_file_is_refused(world: World, body: bytes, message: str) -> None:
    door_mod._write_private_file(world.state.projects_file, body)
    with pytest.raises(door_mod.DoorError, match=message):
        world.state.projects()


def test_projects_entries_that_do_not_match_their_label_are_ignored(world: World) -> None:
    other = door_mod.project_label("other")
    data = {
        "version": 1,
        "projects": {
            world.label: {"name": world.name, "dir": str(world.project_dir)},
            other: {"name": "not other", "dir": "/x"},
            door_mod.project_label("rel"): {"name": "rel", "dir": "relative/dir"},
            "bad label": {"name": "x", "dir": "/x"},
        },
    }
    door_mod._write_private_file(world.state.projects_file, json.dumps(data).encode())
    assert list(world.state.projects()) == [world.label]


@pytest.mark.parametrize("name", ["", "a/b", ".hidden", "a\nb", "a\x7fb", "/abs"])
def test_registration_refuses_bad_names(world: World, name: str) -> None:
    with pytest.raises(door_mod.DoorError, match="not a project name"):
        door_mod._registration(world.state, name, "/x", remove=False)


def test_registration_needs_an_absolute_folder(world: World) -> None:
    with pytest.raises(door_mod.DoorError, match="absolute"):
        door_mod._registration(world.state, "x", "rel", remove=False)


def test_registration_repeats_and_unregisters(world: World) -> None:
    again = door_mod._registration(world.state, world.name, str(world.project_dir), remove=False)
    assert again == world.label
    assert list(world.state.projects()) == [world.label]
    door_mod._registration(world.state, world.name, None, remove=True)
    assert world.state.projects() == {}
    door_mod._registration(world.state, world.name, None, remove=True)  # idempotent


# ---------------------------------------------------------------------------
# Login secrets (FR-012)
# ---------------------------------------------------------------------------


def test_mint_refuses_an_unregistered_project(world: World) -> None:
    with pytest.raises(door_mod.DoorError, match="not registered"):
        world.door.mint(door_mod.project_label("nobody"))


def test_a_secret_is_long_single_use_and_bound_to_its_project(world: World) -> None:
    secret = world.door.mint(world.label)
    assert len(secret) >= 43  # 256 bits, URL-safe base64
    assert secret not in json.dumps(world.door.pending)  # only its digest is kept
    assert world.door.redeem(world.label, secret)
    assert not world.door.redeem(world.label, secret)


def test_a_secret_presented_for_another_project_is_refused_and_spent(world: World) -> None:
    secret = world.door.mint(world.label)
    assert not world.door.redeem(door_mod.project_label("other"), secret)
    assert not world.door.redeem(world.label, secret)


def test_a_secret_expires_after_120_seconds(world: World) -> None:
    early = world.door.mint(world.label)
    late = world.door.mint(world.label)
    world.clock.now += 119.9
    assert world.door.redeem(world.label, early)
    world.clock.now += 0.1
    assert not world.door.redeem(world.label, late)


def test_pending_secrets_are_capped_dropping_the_oldest(world: World) -> None:
    first = world.door.mint(world.label)
    world.clock.now += 1
    rest = [world.door.mint(world.label) for _ in range(door_mod.PENDING_LIMIT)]
    assert len(world.door.pending) == door_mod.PENDING_LIMIT
    assert not world.door.redeem(world.label, first)
    assert world.door.redeem(world.label, rest[-1])


# ---------------------------------------------------------------------------
# Cookies (FR-013)
# ---------------------------------------------------------------------------


def test_cookie_attributes(world: World) -> None:
    header = world.door.make_cookie(world.label)
    name, _, rest = header.partition("=")
    assert name == "remo_ide_" + world.door.host_id
    attrs = [a.strip() for a in rest.split(";")[1:]]
    assert attrs == ["Path=/", "Max-Age=2592000", "HttpOnly", "SameSite=Strict"]
    assert "Domain" not in header


def test_cookie_checks(world: World) -> None:
    good = world.cookie()
    assert world.door.cookie_ok(good, world.label)
    assert world.door.cookie_ok("a=b; " + good + "; c=d", world.label)
    assert not world.door.cookie_ok(None, world.label)
    assert not world.door.cookie_ok(good, door_mod.project_label("other"))
    name, value = good.split("=", 1)
    v, label, expiry, sig = value.split(".")
    tampered = f"{name}={v}.{label}.{int(expiry) + 1}.{sig}"
    assert not world.door.cookie_ok(tampered, world.label)
    # Change the signature's last character to a different one: a fixed
    # replacement ("AA") was a no-op whenever the real signature ended in it.
    forged = sig[:-1] + ("B" if sig.endswith("A") else "A")
    assert forged != sig
    assert not world.door.cookie_ok(f"{name}={v}.{label}.{expiry}.{forged}", world.label)
    assert not world.door.cookie_ok(f"remo_ide_h0000000000={value}", world.label)
    world.clock.now += door_mod.COOKIE_MAX_AGE_SECONDS
    assert not world.door.cookie_ok(good, world.label)


def test_logout_ends_every_cookie_and_link_and_keeps_the_new_key(world: World) -> None:
    good = world.cookie()
    secret = world.door.mint(world.label)
    old_key = (world.root / "door" / "cookie-key").read_bytes()
    world.door.logout()
    assert not world.door.cookie_ok(good, world.label)
    assert not world.door.redeem(world.label, secret)
    assert (world.root / "door" / "cookie-key").read_bytes() != old_key
    assert door_mod.Door(world.state, clock=world.clock).key == world.door.key


# ---------------------------------------------------------------------------
# The decision table, in order (contracts/door.md)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host",
    [
        "localhost:7777",
        "127.0.0.1:7777",
        "pzzzzzzzzzzzz.h0123456789.localhost",
        "example.com",
        "",
    ],
)
def test_row1_unknown_host(world: World, host: str) -> None:
    d = decide(world, "GET", "/", {"host": host, "cookie": world.cookie()})
    assert (d.status, d.reason) == (403, "unknown host")


def test_row1_another_doors_host_id(world: World) -> None:
    d = decide(world, "GET", "/", {"host": f"{world.label}.h0000000000.localhost:7777"})
    assert (d.status, d.reason) == (403, "unknown host")


def test_row1_wins_over_a_foreign_origin(world: World) -> None:
    d = decide(world, "POST", "/", {"host": "evil.localhost", "origin": "http://evil"})
    assert d.reason == "unknown host"


def test_row2_unknown_project(world: World) -> None:
    host = f"{door_mod.project_label('other')}.{world.door.host_id}.localhost:7777"
    d = decide(world, "GET", "/", {"host": host})
    assert (d.status, d.reason) == (403, "unknown project")


@pytest.mark.parametrize(
    "origin",
    ["http://evil.example", "null", "https://{host}", "http://{other}", "http://{host_noport}"],
)
def test_row3_foreign_origin(world: World, origin: str) -> None:
    world.serve_editor()
    other = f"{door_mod.project_label('other')}.{world.door.host_id}.localhost:7777"
    origin = origin.format(host=world.host, other=other, host_noport=world.host.rsplit(":", 1)[0])
    d = decide(world, "GET", "/", world.headers(origin=origin, cookie=world.cookie()))
    assert (d.status, d.reason) == (403, "foreign origin")


@pytest.mark.parametrize(
    "method, extra",
    [
        ("POST", {}),
        ("PUT", {}),
        ("DELETE", {}),
        ("GET", {"upgrade": "websocket", "connection": "Upgrade"}),
    ],
)
def test_row4_unsafe_requests_need_the_exact_origin(world: World, method: str, extra: dict) -> None:
    world.serve_editor()
    headers = world.headers(cookie=world.cookie(), **extra)
    d = decide(world, method, "/", headers)
    assert (d.status, d.reason) == (403, "origin required")
    headers["origin"] = world.origin
    assert decide(world, method, "/", headers).status == 200


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_row5_cross_origin_fetches_are_refused(world: World, site: str) -> None:
    world.serve_editor()
    h = world.headers(cookie=world.cookie(), sec_fetch_site=site, sec_fetch_mode="no-cors")
    d = decide(world, "GET", "/", h)
    assert (d.status, d.reason) == (403, "cross-origin request")


def test_row5_a_cross_site_navigation_is_let_through_to_the_cookie_check(world: World) -> None:
    h = world.headers(sec_fetch_site="cross-site", sec_fetch_mode="navigate")
    d = decide(world, "GET", "/", h)
    assert (d.status, d.reason) == (401, "login required")


def test_row5_same_origin_and_typed_addresses_pass(world: World) -> None:
    world.serve_editor()
    for site in ("same-origin", "none"):
        h = world.headers(cookie=world.cookie(), sec_fetch_site=site, sec_fetch_mode="cors")
        assert decide(world, "GET", "/", h).status == 200


def test_row6_login_sets_the_cookie_once(world: World) -> None:
    secret = world.door.mint(world.label)
    d = decide(world, "GET", f"/_remo/login?s={secret}", world.headers())
    assert d.status == 302
    assert d.headers["Location"] == "/"
    assert d.headers["Cache-Control"] == "no-store"
    cookie = d.headers["Set-Cookie"].split(";", 1)[0]
    assert world.door.cookie_ok(cookie, world.label)
    again = decide(world, "GET", f"/_remo/login?s={secret}", world.headers())
    assert (again.status, again.reason) == (403, "login link refused")


@pytest.mark.parametrize(
    ("kind", "path", "location"),
    [
        (
            "workspace",
            "/workspaces/app/unified.code-workspace",
            "/?workspace=/workspaces/app/unified.code-workspace",
        ),
        ("folder", "/workspaces/app", "/?folder=/workspaces/app"),
        # Encoded whole: the path can add no parameter and name no other origin.
        (
            "workspace",
            "/w/a b&x=1#?.code-workspace",
            "/?workspace=/w/a%20b%26x%3D1%23%3F.code-workspace",
        ),
        ("folder", "//evil.example", "/?folder=//evil.example"),
    ],
)
def test_row6_login_opens_what_the_host_minted_the_link_for(
    world: World, kind: str, path: str, location: str
) -> None:
    secret = world.door.mint(world.label, door_mod.open_location(kind, path))
    d = decide(world, "GET", f"/_remo/login?s={secret}", world.headers())
    assert d.status == 302
    assert d.headers["Location"] == location
    assert d.headers["Location"].startswith("/?")
    assert world.door.cookie_ok(d.headers["Set-Cookie"].split(";", 1)[0], world.label)


def test_row6_the_browser_cannot_choose_where_a_login_link_goes(world: World) -> None:
    secret = world.door.mint(world.label)
    query = f"?s={secret}&workspace=/etc/x.code-workspace&folder=/etc&next=http://evil"
    d = decide(world, "GET", "/_remo/login" + query, world.headers())
    assert d.status == 302 and d.headers["Location"] == "/"


@pytest.mark.parametrize(
    ("kind", "path"),
    [
        ("workspace", "relative.code-workspace"),
        ("workspace", "/workspaces/app/not-a-workspace.json"),
        ("folder", "relative"),
        ("folder", "/w/new\nline"),
        ("folder", "/w/" + "x" * door_mod.OPEN_PATH_LIMIT),
        ("next", "/w"),
        (None, "/w"),
        ("folder", None),
    ],
)
def test_open_location_refuses_anything_but_an_absolute_folder_or_workspace(
    kind: str | None, path: str | None
) -> None:
    with pytest.raises(door_mod.DoorError):
        door_mod.open_location(kind, path)


def test_open_location_without_a_target_is_the_root() -> None:
    assert door_mod.open_location(None, None) == "/"


@pytest.mark.parametrize("query", ["", "?s=", "?s=wrong", "?x=1"])
def test_row6_bad_login_links(world: World, query: str) -> None:
    d = decide(world, "GET", "/_remo/login" + query, world.headers())
    assert (d.status, d.reason) == (403, "login link refused")


def test_row6_login_only_by_get_or_head(world: World) -> None:
    secret = world.door.mint(world.label)
    d = decide(world, "POST", f"/_remo/login?s={secret}", world.headers(origin=world.origin))
    assert d.status == 405
    assert decide(world, "HEAD", f"/_remo/login?s={secret}", world.headers()).status == 302


def test_row6_login_to_a_disabled_project_is_refused_and_spends_the_link(world: World) -> None:
    secret = world.door.mint(world.label)
    (world.project_dir / ".remo-ide").unlink()
    d = decide(world, "GET", f"/_remo/login?s={secret}", world.headers())
    assert (d.status, d.reason) == (403, "project not enabled")
    (world.project_dir / ".remo-ide").touch()
    assert decide(world, "GET", f"/_remo/login?s={secret}", world.headers()).status == 403


def test_row6_a_link_for_another_project_does_not_log_in_here(world: World) -> None:
    other_dir = world.root / "other"
    other_dir.mkdir()
    (other_dir / ".remo-ide").touch()
    other = door_mod._registration(world.state, "other", str(other_dir), remove=False)
    secret = world.door.mint(other)
    d = decide(world, "GET", f"/_remo/login?s={secret}", world.headers())
    assert (d.status, d.reason) == (403, "login link refused")


def test_row7_no_cookie(world: World) -> None:
    world.serve_editor()
    d = decide(world, "GET", "/", world.headers())
    assert (d.status, d.reason) == (401, "login required")


def test_row7_another_projects_cookie_is_not_this_ones(world: World) -> None:
    world.serve_editor()
    cookie = world.door.make_cookie(door_mod.project_label("other")).split(";", 1)[0]
    assert decide(world, "GET", "/", world.headers(cookie=cookie)).status == 401


def test_row8_the_marker_is_checked_on_every_request(world: World) -> None:
    world.serve_editor()
    marker = world.project_dir / ".remo-ide"
    marker.unlink()
    d = decide(world, "GET", "/", world.headers(cookie=world.cookie()))
    assert (d.status, d.reason) == (403, "project not enabled")
    target = world.root / "elsewhere"
    target.touch()
    marker.symlink_to(target)
    assert decide(world, "GET", "/", world.headers(cookie=world.cookie())).status == 403
    marker.unlink()
    marker.mkdir()
    assert decide(world, "GET", "/", world.headers(cookie=world.cookie())).status == 403


def test_row9_the_index_lists_enabled_projects_escaped(world: World) -> None:
    for name, enabled in (("<i>&x", True), ("off", False)):
        d_ = world.root / f"d{len(name)}"
        d_.mkdir()
        if enabled:
            (d_ / ".remo-ide").touch()
        door_mod._registration(world.state, name, str(d_), remove=False)
    for path in ("/_remo", "/_remo/"):
        d = decide(world, "GET", path, world.headers(cookie=world.cookie()))
        assert d.status == 200
        body = d.body.decode()
        assert "remo ide HOST -p my app" in body
        assert "&lt;i&gt;&amp;x" in body and "<i>" not in body
        assert "off" not in body
        assert d.headers["Cache-Control"] == "no-store"


def test_row10_no_other_door_routes(world: World) -> None:
    d = decide(world, "GET", "/_remo/anything", world.headers(cookie=world.cookie()))
    assert (d.status, d.reason) == (404, "no such route")


def test_row11_the_editor_is_not_running(world: World) -> None:
    d = decide(world, "GET", "/", world.headers(cookie=world.cookie()))
    assert (d.status, d.reason) == (502, "the editor is not running")


def test_row11_a_link_in_place_of_the_socket(world: World) -> None:
    world.serve_editor()
    adopted = world.root / "door" / "upstream" / f"{world.label}.sock"
    adopted.unlink()
    adopted.symlink_to(world.root / "cs.sock")
    d = decide(world, "GET", "/", world.headers(cookie=world.cookie()))
    assert (d.status, d.reason) == (502, "the editor's socket is a link")


def test_row11_a_file_in_place_of_the_socket(world: World) -> None:
    (world.root / "door" / "upstream" / f"{world.label}.sock").write_text("")
    d = decide(world, "GET", "/", world.headers(cookie=world.cookie()))
    assert (d.status, d.reason) == (502, "the editor's socket is not a socket")


def test_allowed_requests_name_their_upstream(world: World) -> None:
    world.serve_editor()
    d = decide(world, "GET", "/static/x.js?v=1", world.headers(cookie=world.cookie()))
    assert d.status == 200
    assert d.headers == {"X-Remo-Label": world.label}


# ---------------------------------------------------------------------------
# Socket adoption (FR-019, research R3)
# ---------------------------------------------------------------------------


def test_adopt_moves_the_socket_out_of_the_container_folder(world: World) -> None:
    src = world.root / "cs.sock"
    world.sockets.append(_socket_at(src))
    door_mod.adopt_socket(world.state, world.label, str(src))
    assert not src.exists()
    assert (world.root / "door" / "upstream" / f"{world.label}.sock").is_socket()
    again = world.root / "cs2.sock"
    world.sockets.append(_socket_at(again))
    door_mod.adopt_socket(world.state, world.label, str(again))  # replaces
    assert sorted(p.name for p in (world.root / "door" / "upstream").iterdir()) == [
        f"{world.label}.sock"
    ]


def test_adopt_refuses_a_link_to_a_socket(world: World) -> None:
    real = world.root / "real.sock"
    world.sockets.append(_socket_at(real))
    (world.root / "link.sock").symlink_to(real)
    with pytest.raises(door_mod.DoorError, match="not a socket"):
        door_mod.adopt_socket(world.state, world.label, str(world.root / "link.sock"))
    assert (world.root / "link.sock").is_symlink()
    assert list((world.root / "door" / "upstream").iterdir()) == []


def test_adopt_refuses_a_regular_file_and_a_missing_socket(world: World) -> None:
    (world.root / "file.sock").write_text("")
    with pytest.raises(door_mod.DoorError, match="not a socket"):
        door_mod.adopt_socket(world.state, world.label, str(world.root / "file.sock"))
    with pytest.raises(door_mod.DoorError, match="no editor socket"):
        door_mod.adopt_socket(world.state, world.label, str(world.root / "none.sock"))


def test_adopt_refuses_a_bad_label(world: World) -> None:
    with pytest.raises(door_mod.DoorError, match="not a project label"):
        door_mod.adopt_socket(world.state, "../x", str(world.root / "cs.sock"))


def test_a_socket_swapped_after_the_move_is_refused(world: World, monkeypatch) -> None:
    src = world.root / "cs.sock"
    world.sockets.append(_socket_at(src))
    monkeypatch.setattr(door_mod, "_check_staged", lambda path: (False, "it disappeared"))
    with pytest.raises(door_mod.DoorError, match="it disappeared"):
        door_mod.adopt_socket(world.state, world.label, str(src))
    assert list((world.root / "door" / "upstream").iterdir()) == []


# ---------------------------------------------------------------------------
# The refusal log
# ---------------------------------------------------------------------------


def test_the_log_holds_no_query_and_no_control_characters(world: World) -> None:
    door_mod.log_refusal(
        world.state, 403, "GET", "/_remo/login?s=SECRETVALUE", "login link refused"
    )
    door_mod.log_refusal(world.state, 401, "G\x1bT", "/a\nb\x00?c=d", "login required")
    text = (world.root / "door" / "refused.log").read_text()
    assert "SECRETVALUE" not in text and "c=d" not in text
    assert "\x1b" not in text and "\x00" not in text
    lines = text.splitlines()
    assert len(lines) == 2
    assert lines[0].endswith(" 403 GET /_remo/login login link refused")
    # urlsplit already drops tab and newline; anything else becomes "?".
    assert " 401 G?T /a" in lines[1] and lines[1].endswith("? login required")
    assert stat.S_IMODE((world.root / "door" / "refused.log").stat().st_mode) == 0o600


def test_the_log_rotates_at_its_limit(world: World, monkeypatch) -> None:
    monkeypatch.setattr(door_mod, "LOG_LIMIT_BYTES", 100)
    for _ in range(5):
        door_mod.log_refusal(world.state, 401, "GET", "/", "login required")
    assert (world.root / "door" / "refused.log.1").exists()
    assert (world.root / "door" / "refused.log").stat().st_size <= 200


def test_the_log_is_never_written_through_a_link(world: World) -> None:
    target = world.root / "target"
    target.write_text("")
    (world.root / "door" / "refused.log").symlink_to(target)
    door_mod.log_refusal(world.state, 401, "GET", "/", "login required")
    assert target.read_text() == ""


def test_a_log_that_cannot_be_written_never_stops_the_answer(world: World, monkeypatch) -> None:
    # A full disk must not turn a refusal into a dropped connection.
    def full(fd: int, data: bytes) -> int:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(door_mod.os, "write", full)
    door_mod.log_refusal(world.state, 401, "GET", "/", "login required")


# ---------------------------------------------------------------------------
# The Caddy configuration (T005)
# ---------------------------------------------------------------------------


def _render_caddyfile(state: str, bind: str) -> str:
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    return env.from_string(CADDYFILE.read_text()).render(ide_door_state=state, ide_door_bind=bind)


def test_caddyfile_renders_the_socket_door() -> None:
    text = _render_caddyfile(
        "/home/remo/.local/state/remo/ide/door",
        "unix//home/remo/.local/state/remo/ide/door/door.sock|0600",
    )
    body = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    for needed in (
        "admin off",
        "auto_https off",
        "persist_config off",
        "protocols h1",
        "bind unix//home/remo/.local/state/remo/ide/door/door.sock|0600",
        "request_header -X-Remo-Label",
        "X-Frame-Options SAMEORIGIN",
        "Content-Security-Policy \"frame-ancestors 'self'\"",
        "Referrer-Policy no-referrer",
        "X-Content-Type-Options nosniff",
        "-Server",
        "handle /_remo/auth {",
        "respond 404",
        "forward_auth unix//home/remo/.local/state/remo/ide/door/auth.sock {",
        "uri /_remo/auth",
        "copy_headers X-Remo-Label",
        "reverse_proxy unix//home/remo/.local/state/remo/ide/door/upstream/{http.request.header.X-Remo-Label}.sock",
    ):
        assert needed in body, needed
    # No access log (a query string can hold a login secret), no other site.
    assert not any(line == "log" or line.startswith("log ") for line in body)
    assert body.count("http:// {") == 1
    # The client's X-Remo-Label is deleted before any route runs.
    assert body.index("request_header -X-Remo-Label") < body.index("handle /_remo/auth {")


def test_caddyfile_gives_caddys_own_error_answers_the_same_headers() -> None:
    # Caddy answers 502 itself when the helper or the editor cannot be
    # reached, and that answer starts from fresh headers (measured on Caddy
    # 2.6: "Server: Caddy" and no frame or sniffing headers). The site's
    # headers live in one snippet, imported by the site and by handle_errors.
    text = _render_caddyfile("/s", "unix//s/door.sock|0600")
    lines = [line.strip() for line in text.splitlines()]
    start = lines.index("(remo_headers) {")
    snippet = lines[start : lines.index("}", lines.index("header {", start)) + 1]
    for needed in (
        "X-Frame-Options SAMEORIGIN",
        "Content-Security-Policy \"frame-ancestors 'self'\"",
        "Referrer-Policy no-referrer",
        "X-Content-Type-Options nosniff",
        "-Server",
    ):
        assert needed in snippet, needed
    errors = lines.index("handle_errors {")
    assert lines[errors + 1] == "import remo_headers"
    site = lines.index("http:// {")
    assert lines.count("import remo_headers") == 2
    assert site < lines.index("import remo_headers") < lines.index("handle /_remo/auth {")
    # The global options block must stay first, or Caddy refuses the file.
    assert [line for line in lines if line and not line.startswith("#")][0] == "{"


def test_caddyfile_has_no_listener_but_the_bind() -> None:
    rendered = _render_caddyfile("/s", "unix//s/door.sock|0600")
    # Comments may name the loopback door of a local host; the directives may not.
    text = "\n".join(ln for ln in rendered.splitlines() if not ln.lstrip().startswith("#"))
    assert "127.0.0.1" not in text and ":80" not in text and ":443" not in text


# ---------------------------------------------------------------------------
# The helper for real: serve, auth.sock, ctl.sock and the command line
# ---------------------------------------------------------------------------


def _cli(state: Path, *args: str, timeout: float = 20) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HELPER), "--state", str(state), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


class _UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path: str) -> None:
        super().__init__("door")
        self._path = path

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(10)
        s.connect(self._path)
        self.sock = s


def _request(
    sock: Path, method: str, path: str, headers: dict[str, str]
) -> http.client.HTTPResponse:
    conn = _UnixHTTP(str(sock))
    conn.request(method, path, headers=headers)
    resp = conn.getresponse()
    resp.read()
    conn.close()
    return resp


@pytest.fixture
def served(short: Path) -> Iterator[tuple[Path, subprocess.Popen[str]]]:
    state = short / "door"
    proj = short / "proj"
    proj.mkdir()
    (proj / ".remo-ide").touch()
    assert _cli(state, "register", "--project", "app", "--dir", str(proj)).returncode == 0
    proc = subprocess.Popen(
        [sys.executable, str(HELPER), "--state", str(state), "serve"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 15
    while not (state / "ctl.sock").exists() or not (state / "auth.sock").exists():
        assert proc.poll() is None, proc.communicate()
        assert time.monotonic() < deadline, "the helper did not start"
        time.sleep(0.05)
    try:
        yield state, proc
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)


def test_serve_binds_private_sockets_and_cleans_up(served) -> None:
    state, proc = served
    for name in ("auth.sock", "ctl.sock"):
        st = (state / name).lstat()
        assert stat.S_ISSOCK(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=10) == 0
    assert not (state / "auth.sock").exists() and not (state / "ctl.sock").exists()


def test_a_second_serve_starts_nothing(served) -> None:
    state, _ = served
    second = _cli(state, "serve", timeout=10)
    assert second.returncode == 0
    assert "already running" in second.stderr
    assert _cli(state, "ping").returncode == 0


def test_ctl_and_auth_over_real_sockets(served) -> None:
    state, _ = served
    label = door_mod.project_label("app")
    host_id = _cli(state, "host-id").stdout.strip()
    host = f"{label}.{host_id}.localhost:7777"

    ping = json.loads(_cli(state, "ping").stdout)
    assert ping == {"ok": True, "host_id": host_id}
    minted = _cli(state, "mint", "--project", "app")
    assert minted.returncode == 0
    reply = json.loads(minted.stdout)
    assert reply["label"] == label and reply["host_id"] == host_id
    secret = reply["secret"]
    assert secret not in minted.stderr

    # forward_auth: Caddy calls /_remo/auth with the original request.
    resp = _request(
        state / "auth.sock",
        "GET",
        "/_remo/auth",
        {"Host": host, "X-Forwarded-Method": "GET", "X-Forwarded-Uri": "/"},
    )
    assert resp.status == 401
    resp = _request(state / "auth.sock", "GET", "/_remo/auth", {"Host": host})
    assert resp.status == 404  # never without the original request
    login = _request(state / "auth.sock", "GET", f"/_remo/login?s={secret}", {"Host": host})
    assert login.status == 302
    cookie = login.getheader("Set-Cookie").split(";", 1)[0]
    # No editor adopted yet: the door says so rather than routing.
    resp = _request(
        state / "auth.sock",
        "GET",
        "/_remo/auth",
        {"Host": host, "Cookie": cookie, "X-Forwarded-Method": "GET", "X-Forwarded-Uri": "/"},
    )
    assert resp.status == 502
    head = _request(state / "auth.sock", "HEAD", "/_remo/", {"Host": host, "Cookie": cookie})
    assert head.status == 200

    assert json.loads(_cli(state, "logout").stdout) == {"ok": True}
    resp = _request(state / "auth.sock", "GET", "/_remo/", {"Host": host, "Cookie": cookie})
    assert resp.status == 401

    log = (state / "refused.log").read_text()
    assert secret not in log and cookie.split("=", 1)[1] not in log


def test_a_link_minted_to_open_a_workspace_redirects_there_over_real_sockets(served) -> None:
    state, _ = served
    label = door_mod.project_label("app")
    host = f"{label}.{_cli(state, 'host-id').stdout.strip()}.localhost:7777"
    target = "/workspaces/app/unified.code-workspace"
    minted = _cli(state, "mint", "--project", "app", "--workspace", target)
    assert minted.returncode == 0, minted.stderr
    reply = json.loads(minted.stdout)
    assert reply["location"] == "/?workspace=" + target
    login = _request(
        state / "auth.sock", "GET", f"/_remo/login?s={reply['secret']}", {"Host": host}
    )
    assert login.status == 302 and login.getheader("Location") == "/?workspace=" + target
    folder = json.loads(_cli(state, "mint", "--project", "app", "--folder", "/w").stdout)
    assert folder["location"] == "/?folder=/w"
    plain = json.loads(_cli(state, "mint", "--project", "app").stdout)
    assert plain["location"] == "/"


def test_mint_refuses_a_bad_target_and_mints_nothing(served) -> None:
    state, _ = served
    bad = _cli(state, "mint", "--project", "app", "--workspace", "rel.code-workspace")
    assert bad.returncode == 1 and bad.stdout == "" and "absolute" in bad.stderr
    both = _cli(
        state, "mint", "--project", "app", "--workspace", "/a.code-workspace", "--folder", "/a"
    )
    assert both.returncode == 2 and both.stdout == ""


def test_ctl_refuses_bad_requests(served) -> None:
    state, _ = served

    def call(raw: bytes) -> dict:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(10)
            s.connect(str(state / "ctl.sock"))
            s.sendall(raw)
            return json.loads(s.makefile().readline())

    assert call(b'{"op": "nope"}\n') == {"ok": False, "error": "unknown operation"}
    assert call(b"not json\n") == {"ok": False, "error": "bad request"}
    assert call(b"[]\n") == {"ok": False, "error": "bad request"}
    reply = call(
        json.dumps({"op": "mint", "label": door_mod.project_label("nobody")}).encode() + b"\n"
    )
    assert reply["ok"] is False and "not registered" in reply["error"]
    for target in ({"kind": "workspace", "path": "rel.code-workspace"}, "/w", {"kind": "x"}):
        reply = call(
            json.dumps(
                {"op": "mint", "label": door_mod.project_label("app"), "open": target}
            ).encode()
            + b"\n"
        )
        assert reply["ok"] is False and "secret" not in reply, target


def test_cli_without_a_running_helper(short: Path) -> None:
    state = short / "door"
    assert _cli(state, "register", "--project", "app", "--dir", "rel").returncode == 1
    reg = _cli(state, "register", "--project", "app", "--dir", str(short))
    assert reg.returncode == 0 and reg.stdout.strip() == door_mod.project_label("app")
    ping = _cli(state, "ping")
    assert ping.returncode == 1 and ping.stderr.startswith("remo-ide-door: ")
    mint = _cli(state, "mint", "--project", "app")
    assert mint.returncode == 1 and mint.stdout == ""
    key = (state / "cookie-key").read_bytes() if (state / "cookie-key").exists() else b""
    logout = _cli(state, "logout")
    assert logout.returncode == 0
    assert (state / "cookie-key").read_bytes() != key
    assert _cli(state).returncode == 2


def test_cli_refuses_an_open_state_folder(short: Path) -> None:
    state = short / "door"
    state.mkdir(mode=0o755)
    state.chmod(0o755)
    result = _cli(state, "host-id")
    assert result.returncode == 1
    assert "must be 0700" in result.stderr


def test_serve_refuses_to_replace_something_that_is_not_a_socket(short: Path) -> None:
    state = short / "door"
    state.mkdir(mode=0o700)
    (state / "ctl.sock").write_text("")
    result = _cli(state, "serve", timeout=10)
    assert result.returncode == 1
    assert "not a socket" in result.stderr
    assert (state / "ctl.sock").read_text() == ""
    assert os.path.exists(state / "door.lock")


# ---------------------------------------------------------------------------
# Malformed input fails closed; records survive concurrent writers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("expiry", ["\xb2", "٣", "9" * 5000])
def test_a_cookie_with_a_non_ascii_or_huge_expiry_is_refused_not_a_crash(
    world: World, expiry: str
) -> None:
    # str.isdigit() accepts "²", which int() rejects, and int() refuses more
    # than 4300 digits: a header the
    # browser sends (latin-1) must be a refusal, never an exception that drops
    # the connection without a logged answer.
    name = world.door.cookie_name
    header = f"{name}=v1.{world.label}.{expiry}.AAAA; {world.cookie()}"
    assert world.door.cookie_ok(header, world.label)
    assert not world.door.cookie_ok(f"{name}=v1.{world.label}.{expiry}.AAAA", world.label)
    world.serve_editor()
    assert decide(world, "GET", "/", world.headers(cookie=header)).status == 200


def test_a_cookie_with_a_non_ascii_signature_is_refused_not_a_crash(world: World) -> None:
    # hmac.compare_digest() raises TypeError on a str that is not ASCII, and a
    # Cookie header is read as latin-1: the answer must be 401, not a 500.
    name = world.door.cookie_name
    expiry = int(world.clock()) + 3600
    header = f"{name}=v1.{world.label}.{expiry}.\xe9t\xe9"
    assert not world.door.cookie_ok(header, world.label)
    assert decide(world, "GET", "/", world.headers(cookie=header)).status == 401


@pytest.mark.parametrize("uri", ["//[x", "//evil/_remo/", "//evil/_remo/login?s=x", "//[::1"])
def test_a_request_target_starting_with_two_slashes_is_a_path(world: World, uri: str) -> None:
    # An origin-form request target is a path, whatever it starts with:
    # urlsplit() would read "//evil" as a host (and raise on "//[x"), so the
    # helper would answer for a path the editor never sees: the index or the
    # login link in place of the editor, or no answer at all.
    world.serve_editor()
    refused = decide(world, "GET", uri, world.headers())
    assert refused.status == 401
    allowed = decide(world, "GET", uri, world.headers(cookie=world.cookie()))
    assert allowed.status == 200
    assert allowed.headers == {"X-Remo-Label": world.label}
    door_mod.log_refusal(world.state, 401, "GET", uri, "login required")
    assert (
        f" 401 GET {uri.split('?')[0]} login required"
        in (world.root / "door" / "refused.log").read_text()
    )


def test_a_bad_cookie_or_content_length_over_a_real_socket_is_answered(served) -> None:
    state, _ = served
    label = door_mod.project_label("app")
    host_id = _cli(state, "host-id").stdout.strip()
    host = f"{label}.{host_id}.localhost:7777"
    resp = _request(
        state / "auth.sock",
        "GET",
        "/_remo/",
        {"Host": host, "Cookie": f"remo_ide_{host_id}=v1.{label}.\xb2.AAAA"},
    )
    assert resp.status == 401
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(10)
        s.connect(str(state / "auth.sock"))
        s.sendall(
            f"GET /_remo/ HTTP/1.1\r\nHost: {host}\r\nContent-Length: \xb2\r\n\r\n".encode(
                "latin-1"
            )
        )
        assert s.makefile("rb").readline().startswith(b"HTTP/1.1 401 ")
    assert "401 GET /_remo/ login required" in (state / "refused.log").read_text()


def test_concurrent_registrations_are_all_kept(world: World, monkeypatch) -> None:
    # Two `remo ide` launches on one host register at once: a read-modify-
    # write without a lock would keep only the last writer's project.
    real_save = door_mod.State.save_projects

    def slow_save(self, projects):
        time.sleep(0.3)
        real_save(self, projects)

    monkeypatch.setattr(door_mod.State, "save_projects", slow_save)
    names = [f"proj{i}" for i in range(4)]
    errors: list[BaseException] = []

    def register(name: str) -> None:
        try:
            door_mod._registration(door_mod.State(world.state.root), name, "/x", remove=False)
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=register, args=(n,)) for n in names]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors
    labels = set(world.state.projects())
    assert labels == {world.label, *(door_mod.project_label(n) for n in names)}


def test_a_host_id_created_twice_at_once_is_one_host_id(world: World, monkeypatch) -> None:
    # The helper starting and `host-id` running at once must agree: the first
    # host id written wins, and nobody replaces it with their own.
    os.unlink(world.state.host_id_file)
    other = door_mod.State(world.state.root)
    real_read = door_mod._read_private_file
    seen: list[str] = []
    raced: list[bool] = []

    def racing_read(path: str):
        result = real_read(path)
        if path == world.state.host_id_file and result is None and not raced:
            raced.append(True)
            seen.append(other.host_id())  # another process creates it meanwhile
        return result

    monkeypatch.setattr(door_mod, "_read_private_file", racing_read)
    mine = world.state.host_id()
    monkeypatch.setattr(door_mod, "_read_private_file", real_read)
    assert seen and mine == seen[0] == world.state.host_id()


def test_a_cookie_key_created_twice_at_once_is_one_key(world: World, monkeypatch) -> None:
    os.unlink(world.state.key_file)
    other = door_mod.State(world.state.root)
    real_read = door_mod._read_private_file
    seen: list[bytes] = []
    raced: list[bool] = []

    def racing_read(path: str):
        result = real_read(path)
        if path == world.state.key_file and result is None and not raced:
            raced.append(True)
            seen.append(other.cookie_key())
        return result

    monkeypatch.setattr(door_mod, "_read_private_file", racing_read)
    mine = world.state.cookie_key()
    monkeypatch.setattr(door_mod, "_read_private_file", real_read)
    assert seen and mine == seen[0] == world.state.cookie_key()


def test_logout_never_reports_success_while_a_running_helper_keeps_the_old_key(
    short: Path, monkeypatch, capsys
) -> None:
    # The helper runs (it holds door.lock) but does not answer in time: a new
    # key on disk would not reach the key it holds in memory, so every cookie
    # would keep working while logout said it had ended them.
    state = door_mod.State(str(short / "door"))
    state.prepare()
    key = state.cookie_key()
    lock = door_mod._take_lock(state)
    assert lock is not None

    def no_answer(*_args, **_kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(door_mod, "ctl_call", no_answer)
    try:
        assert door_mod.main(["--state", state.root, "logout"]) == 1
    finally:
        os.close(lock)
    assert state.cookie_key() == key
    err = capsys.readouterr().err
    assert err.startswith("remo-ide-door: ") and err.count("\n") == 1
    # With no helper running, the new key on disk is the logout.
    assert door_mod.main(["--state", state.root, "logout"]) == 0
    assert state.cookie_key() != key


def test_a_garbled_ctl_answer_is_one_error_line(short: Path, monkeypatch, capsys) -> None:
    state = short / "door"
    state.mkdir(mode=0o700)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(state / "ctl.sock"))
    server.listen(1)

    def answer() -> None:
        conn, _ = server.accept()
        conn.recv(4096)
        conn.sendall(b"not json\n")
        conn.close()

    t = threading.Thread(target=answer)
    t.start()
    try:
        assert door_mod.main(["--state", str(state), "ping"]) == 1
    finally:
        t.join(timeout=10)
        server.close()
    err = capsys.readouterr().err
    assert err.startswith("remo-ide-door: ") and err.count("\n") == 1
