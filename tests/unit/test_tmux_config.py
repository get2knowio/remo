"""remo's tmux configuration, run against a real tmux (spec 033).

Contract: specs/033-tmux-terminals/contracts/tmux-config.md. Every server is on
a private socket in a short temp folder and is killed in teardown; clients are
tmux control-mode clients or a pseudo-terminal of the test's own. A missing
tmux fails the test (it never skips).
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.unit.tmux_harness import (
    ControlClient,
    PtyClient,
    clean_env,
    make_tools,
    require_tmux,
    short_dir,
    wait_for,
)

PREFIX_KEYS = {"d", "c", "n", "p", "1", "2", "3", "4", "5", "6", "7", "8", "9", "x", ",", "[", "?", "C-]"}


class Server:
    def __init__(self, root: Path) -> None:
        self.tmux = require_tmux()
        self.root = root
        self.tools = make_tools(root)
        self.sock = root / "s"

    def run(self, *args: str) -> str:
        r = subprocess.run(
            [self.tmux, "-S", str(self.sock), "-f", str(self.tools / "tmux.conf"), *args],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert r.returncode == 0, f"tmux {args}: {r.stderr}"
        return r.stdout

    def start(self, command: str = "sleep 600") -> None:
        self.run("new-session", "-d", "-s", "remo", "-x", "100", "-y", "20", command)

    def kill(self) -> None:
        subprocess.run([self.tmux, "-S", str(self.sock), "kill-server"], capture_output=True, check=False)


@pytest.fixture
def server() -> Iterator[Server]:
    with short_dir() as root:
        srv = Server(root)
        try:
            yield srv
        finally:
            srv.kill()


def _bound_keys(listing: str) -> list[str]:
    keys = []
    for line in listing.splitlines():
        parts = line.split()
        # bind-key [-r] -T <table> <key> <command...>
        i = parts.index("-T") + 2
        keys.append(parts[i])
    return keys


def test_prefix_is_ctrl_right_bracket_with_no_second_prefix(server: Server) -> None:
    server.start()
    assert server.run("show", "-gv", "prefix").strip() == "C-]"
    assert server.run("show", "-gv", "prefix2").strip() == "None"


def test_prefix_table_has_exactly_the_keys_of_fr012(server: Server) -> None:
    server.start()
    keys = _bound_keys(server.run("list-keys", "-T", "prefix"))
    assert sorted(keys) == sorted(PREFIX_KEYS)


def _default_root_table(server: Server) -> list[str]:
    """The root table of the very tmux under test, with no configuration at all."""
    sock = server.root / "plain"
    base = [server.tmux, "-S", str(sock), "-f", "/dev/null"]
    try:
        for args in (["new-session", "-d", "-x", "100", "-y", "20", "sleep 600"], ["list-keys", "-T", "root"]):
            r = subprocess.run([*base, *args], capture_output=True, text=True, timeout=15, check=False)
            assert r.returncode == 0, r.stderr
        return r.stdout.splitlines()
    finally:
        subprocess.run([*base, "kill-server"], capture_output=True, check=False)


def _by_key(lines: list[str]) -> dict[str, str]:
    """key -> its command, whitespace-normalised (list-keys pads to the widest key)."""
    return {_bound_keys(line)[0]: " ".join(line.split()) for line in lines}


# What tmux itself binds to the mouse on a pane: select, middle-click paste,
# drag to copy, wheel into copy mode, double and triple click. Written as a
# shape, not a list of names, so a tmux that adds a pane default is not a
# failure, and one that adds a non-pane default (a menu, a border, a range) is.
PANE_MOUSE_DEFAULT = re.compile(r"(MouseDown[12]|MouseDrag1|DoubleClick1|TripleClick1|Wheel(Up|Down))Pane")


def test_root_table_adds_only_the_status_click_and_keeps_the_panes_mouse_defaults(server: Server) -> None:
    # Compared with the running tmux's own defaults, so it holds on every tmux
    # >= 3.4 (3.4 to 3.8 differ by scrollbar, control-button and empty-area keys).
    server.start()
    listing = server.run("list-keys", "-T", "root")
    ours = _by_key(listing.splitlines())
    theirs = _by_key(_default_root_table(server))

    assert "MouseDown1Status" in ours
    # Nothing is added: remo's one binding replaces tmux's click on the status row.
    assert set(ours) <= set(theirs)
    assert ours["MouseDown1Status"] != theirs["MouseDown1Status"]
    # What remains is tmux's own pane-mouse default, unchanged...
    kept = {key: line for key, line in ours.items() if key != "MouseDown1Status"}
    assert kept, "the pane mouse defaults are gone"
    for key, line in kept.items():
        assert PANE_MOUSE_DEFAULT.fullmatch(key), f"{key} is bound beyond the pane mouse defaults: {line}"
        assert line == theirs[key], f"{key} differs from tmux's own default"
    # ...and every pane default this tmux has is still there.
    assert {key for key in theirs if PANE_MOUSE_DEFAULT.fullmatch(key)} == set(kept)
    # No menu on any button: they offer commands outside FR-012.
    assert "display-menu" not in listing
    click = ours["MouseDown1Status"]
    assert "detach-client" in click and "mouse_status_range" in click and "select-window" in click


@pytest.mark.parametrize(
    ("option", "expected"),
    [
        ("base-index", "1"),
        ("renumber-windows", "off"),
        ("window-size", "latest"),
        ("extended-keys", "on"),
        ("focus-events", "on"),
        ("set-clipboard", "on"),
        ("allow-passthrough", "off"),
        ("mouse", "on"),
        ("status-position", "bottom"),
        ("status", "on"),
        ("status-interval", "1"),
        ("default-terminal", "tmux-256color"),
    ],
)
def test_options(server: Server, option: str, expected: str) -> None:
    server.start()
    flag = "-gwv" if option in {"window-size", "renumber-windows"} else "-gv"
    value = server.run("show", flag, option).strip()
    if not value:  # a window option on some versions
        value = server.run("show", "-gwv", option).strip()
    assert value == expected


def test_escape_time_is_short_enough_for_vim_and_alt(server: Server) -> None:
    server.start()
    assert int(server.run("show", "-gv", "escape-time").strip()) <= 10


def test_terminal_features_carry_rgb_extended_keys_focus_clipboard(server: Server) -> None:
    server.start()
    features = server.run("show", "-g", "terminal-features")
    for feature in ("RGB", "extkeys", "focus", "clipboard"):
        assert feature in features


def _status(server: Server, client: ControlClient) -> str:
    return client.cmd("display -p '#{E:status-format[0]}'")


def test_one_terminal_shows_the_detach_hint_and_no_tab_list(server: Server) -> None:
    server.start()
    client = ControlClient(server.tmux, server.sock, "remo", (100, 20))
    try:
        row = _status(server, client)
    finally:
        client.close()
    assert "detach: Ctrl-] d" in row
    assert "range=window" not in row  # no window list with one terminal
    assert "range=user|detach" in row  # the hint is clickable (FR-122)
    assert "\n" not in row  # one row


def test_two_terminals_show_both_numbers_in_the_same_row(server: Server) -> None:
    server.start()
    server.run("new-window", "-d", "-t", "remo:2", "sleep 600")
    client = ControlClient(server.tmux, server.sock, "remo", (100, 20))
    try:
        row = _status(server, client)
    finally:
        client.close()
    assert "range=window|1" in row and "range=window|2" in row
    assert "detach: Ctrl-] d" in row
    assert "\n" not in row


def test_named_terminal_shows_its_name_and_a_narrow_row_shortens_the_hint_before_dropping_names(
    server: Server,
) -> None:
    # FR-121 / US3 scenario 7: first the hint shortens to the key alone, then the
    # tabs lose their names, and only then are tabs truncated.
    server.start()
    server.run("new-window", "-d", "-t", "remo:2", "-n", "build", "sleep 600")
    client = ControlClient(server.tmux, server.sock, "remo", (100, 20))
    try:
        wide = _status(server, client)
        client.resize(50, 20)
        narrower = _status(server, client)
        client.resize(40, 20)
        narrowest = _status(server, client)
    finally:
        client.close()
    assert "build" in wide and "detach: Ctrl-] d" in wide
    assert "build" in narrower and "detach:" not in narrower and "C-] d" in narrower  # the hint goes first
    assert "build" not in narrowest and "C-] d" in narrowest  # then the names


def test_a_terminal_name_is_filtered_whoever_sets_it(server: Server) -> None:
    # Data model: names are [A-Za-z0-9._-]{0,32}, also when set with Ctrl-] then ,
    # (a plain rename-window): the after-rename-window hook filters it.
    server.start()
    server.run("new-window", "-d", "-t", "remo:2", "sleep 600")
    server.run("rename-window", "-t", "=remo:2", "a b'c\"d;e#[fg=red]" + "x" * 40)
    wait_for(
        lambda: server.run("display-message", "-p", "-t", "=remo:2", "#{window_name}").strip()
        == ("abcdefgred" + "x" * 40)[:32],
        what="the hook to filter the name",
    )
    assert server.run("display-message", "-p", "-t", "=remo:1", "#{window_name}").strip() != ("abcdefgred" + "x" * 40)[:32]


def test_at_20_columns_the_hint_is_the_key_alone(server: Server) -> None:
    server.start()
    client = ControlClient(server.tmux, server.sock, "remo", (20, 10))
    try:
        row = _status(server, client)
    finally:
        client.close()
    assert "C-] d" in row
    assert "detach:" not in row


def test_status_row_refreshes_every_second_so_tabs_appear_within_two(server: Server) -> None:
    # SC-004 / FR-017: the row is redrawn on a timer, not only on events.
    server.start()
    assert server.run("show", "-gv", "status-interval").strip() == "1"


def test_tab_click_binding_selects_the_clicked_window_and_the_hint_detaches(server: Server) -> None:
    server.start()
    listing = server.run("list-keys", "-T", "root")
    line = next(line for line in listing.splitlines() if "MouseDown1Status" in line)
    assert "#{==:#{mouse_status_range},detach}" in line
    assert "select-window -t =" in line


def test_every_detach_turns_destroy_unattached_off_first(server: Server) -> None:
    """#413: tmux 3.4 can crash when it destroys a grouped viewer session as it detaches."""
    server.start()
    prefix = _by_key(server.run("list-keys", "-T", "prefix").splitlines())["d"]
    click = next(line for line in server.run("list-keys", "-T", "root").splitlines() if "MouseDown1Status" in line)
    for binding in (prefix, click):
        assert "destroy-unattached off" in binding, binding
        assert binding.index("destroy-unattached off") < binding.index("detach-client"), binding


# ---------------------------------------------------------------- keys (US2)

OD_PANE = "stty raw -echo; dd bs=1 count={n} 2>/dev/null | od -An -tx1 -v > {out}"


def _start_session_with_pane(root: Path, command: str) -> tuple[Server, str]:
    srv = Server(root)
    srv.start(command)
    return srv, command


def _viewer(srv: Server, session: str = "remo") -> PtyClient:
    env = clean_env()
    return PtyClient(
        [srv.tmux, "-S", str(srv.sock), "-f", str(srv.tools / "tmux.conf"), "attach", "-t", session], env=env
    )


def _hex(out: Path) -> str:
    return " ".join(out.read_text().split()) if out.exists() else ""


@pytest.mark.parametrize(
    ("label", "keys", "expected"),
    [
        ("ctrl-d", b"\x04", "04"),
        ("ctrl-b", b"\x02", "02"),
        ("ctrl-a", b"\x01", "01"),
        ("ctrl-backslash", b"\x1c", "1c"),
        ("ctrl-space", b"\x00", "00"),
        ("ctrl-z", b"\x1a", "1a"),
        ("ctrl-c", b"\x03", "03"),
        ("alt-b", b"\x1bb", "1b 62"),
        ("function-key-f1", b"\x1bOP", "1b 4f 50"),
        ("ctrl-ctrl-right-bracket", b"\x1d\x1d", "1d"),
    ],
)
def test_keys_reach_the_program_unchanged(label: str, keys: bytes, expected: str) -> None:
    with short_dir() as root:
        out = root / "out.txt"
        srv = Server(root)
        srv.start(OD_PANE.format(n=len(expected.split()), out=out))
        viewer = _viewer(srv)
        try:
            wait_for(lambda: b"\x1b" in bytes(viewer.output), what="the client to draw")
            viewer.send(keys)
            wait_for(lambda: _hex(out) == expected, what=f"{label} to arrive")
        finally:
            viewer.close()
            srv.kill()


def test_ctrl_bracket_then_an_unbound_key_delivers_nothing(tmp_path: Path) -> None:
    with short_dir() as root:
        out = root / "out.txt"
        srv = Server(root)
        srv.start(OD_PANE.format(n=2, out=out))
        viewer = _viewer(srv)
        try:
            wait_for(lambda: b"\x1b" in bytes(viewer.output), what="the client to draw")
            viewer.send(b"\x1dz")  # prefix, then a key bound to nothing
            viewer.send(b"AB")
            wait_for(lambda: _hex(out) == "41 42", what="only the later keys to arrive")
        finally:
            viewer.close()
            srv.kill()


def test_ctrl_bracket_d_detaches_a_grouped_control_client_and_the_window_keeps_running() -> None:
    with short_dir() as root:
        srv = Server(root)
        srv.start()
        srv.run("new-session", "-d", "-t", "=remo", "-s", "v-aaaaaaaa")
        # A pty client does the typing (control mode has no key tables).
        viewer = _viewer(srv, "v-aaaaaaaa")
        try:
            wait_for(lambda: b"\x1b" in bytes(viewer.output), what="the client to draw")
            viewer.send(b"\x1dd")
            assert viewer.wait_exit() == 0
        finally:
            viewer.close()
        # The base session and its window are still there.
        assert srv.run("list-windows", "-t", "=remo", "-F", "#{window_index}").split() == ["1"]
        srv.kill()


def test_mouse_off_viewer_keeps_the_hint_in_the_status_format() -> None:
    # FR-123: with mouse off only clicking stops working.
    with short_dir() as root:
        srv = Server(root)
        srv.start()
        srv.run("new-session", "-d", "-t", "=remo", "-s", "v-bbbbbbbb")
        srv.run("set-option", "-t", "v-bbbbbbbb", "mouse", "off")
        assert srv.run("show", "-t", "v-bbbbbbbb", "-v", "mouse").strip() == "off"
        client = ControlClient(srv.tmux, srv.sock, "v-bbbbbbbb", (100, 20))
        try:
            row = _status(srv, client)
        finally:
            client.close()
        assert "detach: Ctrl-] d" in row
        srv.kill()


# --------------------------------------------------------------- sizes (US10)


def test_window_size_latest_follows_the_client_that_typed_last() -> None:
    with short_dir() as root:
        srv = Server(root)
        srv.start("sh -c 'stty raw -echo; cat > /dev/null'")
        narrow = _viewer(srv)
        narrow.resize(20, 60)
        wide = None
        try:
            wait_for(lambda: b"\x1b" in bytes(narrow.output), what="narrow client to draw")

            def size() -> str:
                return srv.run("display-message", "-p", "-t", "=remo:1", "#{window_width}x#{window_height}").strip()

            narrow.send(b"x")
            wait_for(lambda: size() == "60x19", what="the window to take the narrow client's size")
            wide = _viewer(srv)
            wide.resize(30, 120)
            wait_for(lambda: b"\x1b" in bytes(wide.output), what="wide client to draw")
            # FINDING (spec US10 scenario 2, T052): tmux 3.4 counts a client's
            # ATTACH as its latest activity, so `window-size latest` gives the
            # window to a viewer that attaches without typing. The spec's
            # "attaching does not resize" is not what tmux does; this pins the
            # behaviour that is, for the owner's validation (research.md).
            wait_for(lambda: size() == "120x29", what="the window to take the attaching client's size")
            narrow.send(b"z")
            wait_for(lambda: size() == "60x19", what="the window to follow the viewer that typed")
            wide.send(b"y")
            wait_for(lambda: size() == "120x29", what="the window to follow the wide viewer typing")
            narrow.send(b"z")
            wait_for(lambda: size() == "60x19", what="the window to go back to the narrow size")
        finally:
            narrow.close()
            if wide is not None:
                wide.close()
            srv.kill()


# ------------------------------------------- project status (issue #312)


def _status_server(root: Path, text: str) -> tuple[Server, Path]:
    """A server whose @remo_term_cmd is a real remo-term, with a fresh status
    cache holding ``text`` (so no git runs)."""
    srv = Server(root)
    srv.start()
    sockdir = root / "rs"
    sockdir.mkdir(mode=0o700)
    workdir = root / "work"
    workdir.mkdir()
    key = f"demo-{hashlib.sha256(str(workdir).encode()).hexdigest()[:8]}"
    cache = sockdir / f"{key}.status-line"
    cache.write_text(f"{int(time.time()) + 3600}\n{text}\n", encoding="utf-8")
    cmd = f"sh '{srv.tools / 'remo-term'}' --project demo --dir '{workdir}' --socket-dir '{sockdir}'"
    srv.run("set-option", "-g", "@remo_term_cmd", cmd)
    return srv, cache


def test_project_status_segment_is_off_unless_the_session_asks_for_it() -> None:
    with short_dir() as root:
        srv, cache = _status_server(root, "main*")
        client = ControlClient(srv.tmux, srv.sock, "remo", (120, 20))
        try:
            for _ in range(3):
                row = _status(srv, client)
                assert "main" not in row and "detach: Ctrl-] d" in row
                time.sleep(1)
            # The command never ran: tmux evaluates only the chosen branch.
            cache.write_text("0\nmain*\n", encoding="utf-8")
            time.sleep(1.5)
            assert cache.read_text() == "0\nmain*\n"
        finally:
            client.close()
            srv.kill()


def test_project_status_segment_shows_left_of_the_hint_on_a_wide_row() -> None:
    with short_dir() as root:
        srv, _ = _status_server(root, "main* ↑2")
        srv.run("set-option", "-t", "remo", "@remo_status", "1")
        client = ControlClient(srv.tmux, srv.sock, "remo", (80, 20))
        try:
            wait_for(lambda: "main* ↑2" in _status(srv, client), what="the status text in the row")
            row = _status(srv, client)
            assert row.index("main* ↑2") < row.index("detach: Ctrl-] d")
            assert "range=user|detach" not in row[: row.index("main")]  # not inside the clickable hint
            client.resize(59, 20)  # one terminal: below 60 columns it goes first
            narrow = _status(srv, client)
            assert "main" not in narrow and "detach: Ctrl-] d" in narrow
            srv.run("new-window", "-d", "-t", "remo:2", "sleep 600")
            client.resize(99, 20)  # with tabs: below 100 columns
            assert "main" not in _status(srv, client)
            client.resize(100, 20)
            wait_for(lambda: "main* ↑2" in _status(srv, client), what="the status text with tabs")
        finally:
            client.close()
            srv.kill()


def test_project_status_text_is_drawn_as_text_never_as_a_format() -> None:
    # remo-term doubles every "#"; tmux draws "##" as "#", so a branch named
    # like a style or a range shows as itself and changes nothing.
    with short_dir() as root:
        srv, _ = _status_server(root, "x##[fg=red]##[range=user|detach]y")
        srv.run("set-option", "-t", "remo", "@remo_status", "1")
        env = clean_env()
        viewer = PtyClient(
            [srv.tmux, "-u", "-S", str(srv.sock), "-f", str(srv.tools / "tmux.conf"), "attach", "-t", "remo"],
            env=env,
            cols=120,
        )
        try:
            wait_for(
                lambda: b"x#[fg=red]#[range=user|detach]y" in bytes(viewer.output),
                what="the literal text in the drawn row",
            )
        finally:
            viewer.close()
            srv.kill()
