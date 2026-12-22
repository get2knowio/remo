"""The workstation side of the browser editor (spec 032): addresses, the ssh
forward, its readiness probe and refusal detection, and the browser."""

from __future__ import annotations

import socket
import subprocess
import sys
import threading
import webbrowser

import pytest

from remo_cli.core import ide
from remo_cli.core.errors import OperationFailedError, PreconditionError
from remo_cli.models.host import KnownHost

HOST = KnownHost("ssh", "box", "box.example", "dev", instance_id="1", access_mode="direct")
LABEL = "p0123456789ab"
HOST_ID = "h0123456789"
SECRET = "A" * 22 + "_-" + "b" * 20


def test_origin_is_a_per_project_localhost_name() -> None:
    assert ide.origin(LABEL, HOST_ID, 4321) == f"http://{LABEL}.{HOST_ID}.localhost:4321"


@pytest.mark.parametrize(
    "label",
    ["", "p123", "P0123456789ab", "p0123456789abc", "x0123456789ab", "p0123456789ag", 5, None],
)
def test_a_bad_label_from_the_host_is_refused(label: object) -> None:
    with pytest.raises(OperationFailedError, match="invalid editor label"):
        ide.validate_label(label)


@pytest.mark.parametrize(
    "host_id", ["", "h123", "h0123456789a", "H0123456789", "g0123456789", None, 7]
)
def test_a_bad_host_id_from_the_host_is_refused(host_id: object) -> None:
    with pytest.raises(OperationFailedError, match="invalid host id"):
        ide.validate_host_id(host_id)


@pytest.mark.parametrize(
    "secret", ["", "short", "a b" * 10, "a/b" * 10, "a" * 129, "é" * 20, None, 1, "x\ny" * 10]
)
def test_a_bad_secret_is_refused_without_echoing_it(secret: object) -> None:
    with pytest.raises(OperationFailedError) as exc:
        ide.validate_secret(secret)
    assert "login secret" in str(exc.value)
    if isinstance(secret, str) and secret:
        assert secret not in str(exc.value)


def test_the_login_url_carries_the_secret_after_the_address() -> None:
    address = ide.origin(LABEL, HOST_ID, 4321)
    assert ide.login_url(address, SECRET) == f"{address}/_remo/login?s={SECRET}"


@pytest.mark.parametrize("port", [0, 80, 1023, 65536, True, "9", None])
def test_a_bad_door_port_is_refused(port: object) -> None:
    with pytest.raises(OperationFailedError, match="door port"):
        ide.validate_door_port(port)


def test_choose_port_without_a_request_finds_a_free_loopback_port() -> None:
    port = ide.choose_port(None)
    assert 1024 <= port <= 65535
    with socket.socket() as s:
        s.bind(("127.0.0.1", port))


def test_choose_port_refuses_a_taken_port_like_remo_shell_does() -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen(1)
        port = taken.getsockname()[1]
        with pytest.raises(PreconditionError, match="already in use"):
            ide.choose_port(port)


@pytest.mark.parametrize("port", [0, -1, 65536])
def test_choose_port_refuses_a_port_out_of_range(port: int) -> None:
    with pytest.raises(PreconditionError, match="1 to 65535"):
        ide.choose_port(port)


def test_the_forward_is_loopback_only_to_the_doors_unix_socket() -> None:
    argv = ide.forward_argv(
        HOST, 4321, door_socket="/home/dev/.local/state/remo/ide/door/door.sock"
    )
    assert argv[0] == "ssh" and argv[-1].endswith("box.example")
    assert "-N" in argv
    assert (
        argv[argv.index("-L") + 1]
        == "127.0.0.1:4321:/home/dev/.local/state/remo/ide/door/door.sock"
    )
    assert "ExitOnForwardFailure=yes" in argv
    assert "BatchMode=yes" in argv
    # It owns its listener: no shared control master carries it.
    assert "ControlPath=none" in argv
    assert not any(a.startswith("-L") and a != "-L" for a in argv)
    assert "0.0.0.0" not in " ".join(argv) and "*:" not in " ".join(argv)


def test_the_forward_names_exactly_one_target_kind() -> None:
    with pytest.raises(ValueError):
        ide.forward_argv(HOST, 4321)
    with pytest.raises(ValueError):
        ide.forward_argv(HOST, 4321, door_socket="/x", door_port=4000)


@pytest.mark.parametrize("path", ["relative/door.sock", "/a:b/door.sock", ""])
def test_a_door_socket_path_that_could_change_the_forward_is_refused(path: str) -> None:
    with pytest.raises(OperationFailedError, match="invalid door socket path"):
        ide.forward_argv(HOST, 4321, door_socket=path)


@pytest.mark.parametrize(
    "stderr",
    [
        "channel 2: open failed: administratively prohibited: open failed",
        "Warning: remote port forwarding failed: streamlocal forwarding disabled",
    ],
)
def test_a_refused_forward_is_named_with_the_sshd_settings(stderr: str) -> None:
    hint = ide.forwarding_refusal_hint(stderr)
    assert (
        hint
        and "AllowStreamLocalForwarding" in hint
        and "AllowTcpForwarding" in hint
        and "DisableForwarding" in hint
    )


def test_other_ssh_noise_is_not_taken_for_a_refusal() -> None:
    assert ide.forwarding_refusal_hint("Permission denied (publickey).") is None
    assert ide.forwarding_refusal_hint("") is None


def _fake_proc(argv: list[str], *, code: int | None = None, stderr: str = "") -> ide.Forward:
    fwd = ide.Forward(argv, 4321)
    script = f"import sys,time\nsys.stderr.write({stderr!r})\nsys.stderr.flush()\n" + (
        f"sys.exit({code})" if code is not None else "time.sleep(60)"
    )
    fwd.argv = [sys.executable, "-c", script]
    return fwd


def test_wait_ready_returns_when_the_door_answers() -> None:
    fwd = _fake_proc(["x"])
    fwd.start()
    try:
        fwd.wait_ready(probe=lambda port: True)
    finally:
        fwd.close()
    assert fwd.popen is not None and fwd.popen.poll() is not None


def test_wait_ready_reports_an_ssh_that_exited_with_the_refusal_named() -> None:
    fwd = _fake_proc(
        ["x"], code=255, stderr="channel 2: open failed: administratively prohibited\n"
    )
    fwd.start()
    assert fwd.popen is not None
    fwd.popen.wait(timeout=10)
    with pytest.raises(OperationFailedError, match="AllowStreamLocalForwarding"):
        fwd.wait_ready(probe=lambda port: False)


def test_wait_ready_reports_the_last_line_when_ssh_exits_for_another_reason() -> None:
    fwd = _fake_proc(["x"], code=255, stderr="first\nPermission denied (publickey).\n")
    fwd.start()
    assert fwd.popen is not None
    fwd.popen.wait(timeout=10)
    with pytest.raises(OperationFailedError, match="Permission denied"):
        fwd.wait_ready(probe=lambda port: False)


def test_wait_ready_times_out_and_ends_the_forward() -> None:
    now = [0.0]
    fwd = _fake_proc(["x"])
    fwd.start()
    with pytest.raises(OperationFailedError, match="did not answer"):
        fwd.wait_ready(
            timeout=1.0,
            probe=lambda port: False,
            sleep=lambda s: now.__setitem__(0, now[0] + s + 0.5),
            clock=lambda: now[0],
        )
    assert fwd.popen is not None and fwd.popen.poll() is not None


def test_a_forward_that_writes_much_to_stderr_is_never_blocked_by_the_pipe() -> None:
    """ssh logs a line per refused connection for as long as it runs: an
    undrained pipe would fill and freeze the forward."""
    line = "channel 3: open failed: connect failed: No such file or directory\n"
    fwd = ide.Forward(
        [
            sys.executable,
            "-c",
            f"import sys\nsys.stderr.write({line!r} * 4000)\nsys.stderr.flush()",
        ],
        1,
    )
    fwd.start()
    try:
        assert fwd.popen is not None
        assert fwd.popen.wait(timeout=10) == 0
    finally:
        fwd.close()
    tail = fwd._stderr()
    assert tail.endswith(line) and len(tail) <= 8192


def test_wait_ready_before_start_is_an_error() -> None:
    with pytest.raises(OperationFailedError, match="not started"):
        ide.Forward(["x"], 1).wait_ready(probe=lambda p: True)


def test_start_reports_a_missing_ssh() -> None:
    fwd = ide.Forward(["/nonexistent/ssh-for-test"], 1)
    with pytest.raises(OperationFailedError, match="could not start ssh"):
        fwd.start()


def test_close_is_idempotent_and_kills_a_stubborn_process() -> None:
    fwd = ide.Forward(
        [
            sys.executable,
            "-c",
            "import signal,time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(60)",
        ],
        1,
    )
    fwd.close()  # before start: nothing
    fwd.start()
    assert fwd.popen is not None
    import time as _t

    _t.sleep(0.3)  # let the child install its handler
    fwd.close()
    fwd.close()
    assert fwd.popen.poll() is not None


def test_probe_door_accepts_any_http_answer_and_rejects_a_closed_port() -> None:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def _serve() -> None:
        conn, _ = server.accept()
        conn.recv(4096)
        conn.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
        conn.close()

    t = threading.Thread(target=_serve, daemon=True)
    t.start()
    assert ide.probe_door(port) is True
    t.join(5)
    server.close()
    assert ide.probe_door(port, timeout=0.5) is False


def test_probe_door_rejects_a_listener_that_does_not_speak_http() -> None:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]

    def _serve() -> None:
        conn, _ = server.accept()
        conn.recv(4096)
        conn.close()

    t = threading.Thread(target=_serve, daemon=True)
    t.start()
    assert ide.probe_door(port, timeout=1.0) is False
    t.join(5)
    server.close()


def test_open_in_browser_reports_whether_there_was_one() -> None:
    assert ide.open_in_browser("http://x", opener=lambda url: True) is True
    assert ide.open_in_browser("http://x", opener=lambda url: False) is False

    def _boom(url: str) -> bool:
        raise webbrowser.Error("no runnable browser")

    assert ide.open_in_browser("http://x", opener=_boom) is False


def test_the_module_never_prints_or_logs() -> None:
    import inspect

    source = inspect.getsource(ide)
    for needle in ("print(", "logging", "logger", "click.echo", "sys.stdout", "sys.stderr"):
        assert needle not in source, needle


# ------------------------------------------------------------------ the workspace file (2026-12-22)


def test_editor_address_adds_codeservers_own_parameter_encoded_whole() -> None:
    root = "http://p0123456789ab.h0123456789.localhost:4000"
    assert ide.editor_address(root) == root
    assert (
        ide.editor_address(root, workspace="/workspaces/a b/u&x.code-workspace")
        == root + "/?workspace=/workspaces/a%20b/u%26x.code-workspace"
    )
    assert ide.editor_address(root, folder="/workspaces/app") == root + "/?folder=/workspaces/app"


@pytest.mark.parametrize(
    "value", ["u.code-workspace", "ws/deep.code-workspace", "a b.code-workspace"]
)
def test_a_relative_workspace_path_inside_the_project_is_accepted(value: str) -> None:
    assert ide.workspace_choice_problem(value) is None


@pytest.mark.parametrize(
    ("value", "needle"),
    [
        ("u.json", ".code-workspace"),
        ("/etc/u.code-workspace", "relative"),
        ("~/u.code-workspace", "relative"),
        ("../u.code-workspace", "inside"),
        ("ws/../u.code-workspace", "inside"),
        ("./u.code-workspace", "inside"),
        ("ws//u.code-workspace", "inside"),
        ("a\nb.code-workspace", "plain"),
    ],
)
def test_a_workspace_path_that_escapes_or_is_not_a_workspace_is_refused(
    value: str, needle: str
) -> None:
    assert needle in (ide.workspace_choice_problem(value) or "")


# ------------------------------------------------------------------ --browser (2026-12-22)

URL = "http://p0123456789ab.h0123456789.localhost:4000/_remo/login?s=" + "Q" * 30


class _Run:
    def __init__(self, *codes: int) -> None:
        self.codes = list(codes)
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, argv, **kw):  # noqa: ANN001, ANN003, ANN204
        self.calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, self.codes.pop(0))


def test_on_macos_the_named_application_gets_the_link_off_the_command_line() -> None:
    run = _Run(0, 0)
    ide.open_in_named_browser(URL, "Google Chrome", platform="darwin", run=run)
    (first, _), (second, kw) = run.calls
    assert first == ["open", "-a", "Google Chrome"]
    assert second == ["osascript", "-"]
    script = kw["input"].decode()
    assert 'tell application "Google Chrome" to open location "' + URL + '"' in script
    for argv, _ in run.calls:
        assert not any("Q" * 30 in a for a in argv)  # never on a command line


def test_on_macos_an_application_name_is_quoted_for_applescript() -> None:
    run = _Run(0, 0)
    ide.open_in_named_browser(URL, 'Odd "Name\\', platform="darwin", run=run)
    assert 'application "Odd \\"Name\\\\" to' in run.calls[1][1]["input"].decode()


def test_on_macos_an_unknown_application_fails_naming_what_was_tried_and_opens_nothing() -> None:
    run = _Run(1)
    with pytest.raises(PreconditionError) as exc:
        ide.open_in_named_browser(URL, "Netscape", platform="darwin", run=run)
    assert "open -a 'Netscape'" in str(exc.value) and "Q" * 30 not in str(exc.value)
    assert len(run.calls) == 1  # no osascript, no default browser


def test_on_macos_a_browser_that_refuses_the_link_is_an_error() -> None:
    with pytest.raises(PreconditionError, match="did not accept"):
        ide.open_in_named_browser(URL, "Safari", platform="darwin", run=_Run(0, 1))


def test_on_macos_open_missing_is_an_error_without_the_link() -> None:
    def _missing(argv, **kw):  # noqa: ANN001, ANN003, ANN202
        raise FileNotFoundError("open")

    with pytest.raises(PreconditionError, match="Could not start") as exc:
        ide.open_in_named_browser(URL, "Safari", platform="darwin", run=_missing)
    assert "Q" * 30 not in str(exc.value)


def test_elsewhere_the_named_browser_comes_from_webbrowser() -> None:
    opened: list[str] = []
    asked: list[str] = []

    class _Browser:
        def open(self, url: str) -> bool:
            opened.append(url)
            return True

    def _get(name: str):  # noqa: ANN202
        asked.append(name)
        return _Browser()

    ide.open_in_named_browser(URL, "firefox", platform="linux", get=_get)
    assert asked == ["firefox"] and opened == [URL]


def test_elsewhere_an_unknown_browser_fails_and_never_falls_back() -> None:
    def _get(name: str):  # noqa: ANN202
        raise webbrowser.Error("could not locate runnable browser")

    with pytest.raises(PreconditionError) as exc:
        ide.open_in_named_browser(URL, "netscape", platform="linux", get=_get)
    assert "netscape" in str(exc.value) and "tried" in str(exc.value)
    assert "Q" * 30 not in str(exc.value)


def test_elsewhere_a_browser_that_does_not_open_is_an_error() -> None:
    class _Browser:
        def open(self, url: str) -> bool:
            return False

    with pytest.raises(PreconditionError, match="did not open"):
        ide.open_in_named_browser(URL, "firefox", platform="linux", get=lambda n: _Browser())


def test_a_blank_browser_name_is_refused() -> None:
    with pytest.raises(PreconditionError, match="needs a browser name"):
        ide.open_in_named_browser(URL, "  ", platform="linux", get=lambda n: None)


def test_the_link_lifetime_is_the_doors() -> None:
    from tests.unit.ide_host_harness import IDE_FILES

    text = (IDE_FILES / "remo_ide_door.py").read_text()
    assert f"LOGIN_TTL_SECONDS = {ide.LOGIN_LINK_TTL_S}\n" in text
