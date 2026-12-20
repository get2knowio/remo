"""``remo home`` command wiring (spec 042): ports, streams, sign-in link, signals, shutdown."""

from __future__ import annotations

import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner, Result

from remo_cli.cli import home as home_cli
from remo_cli.cli.home import exit_summary, home as home_command
from remo_cli.core import home_server
from remo_cli.core.home_forwards import ForwardPool
from remo_cli.core.home_server import HomeServer

REPO_ROOT = Path(__file__).resolve().parents[3]
LINK = re.compile(r"http://127\.0\.0\.1:\d+/login\?c=[A-Za-z0-9_-]+")


@pytest.fixture(autouse=True)
def _empty_registry(tmp_config_dir: Path) -> Path:
    return tmp_config_dir


class Run:
    """Runs ``remo home`` in this thread while a driver thread talks to its server."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch
        self.servers: list[HomeServer] = []
        self.links: list[str] = []
        outer = self

        class Spy(HomeServer):
            def __init__(self, *a: Any, **k: Any) -> None:
                super().__init__(*a, **k)
                outer.servers.append(self)

        monkeypatch.setattr(home_server, "HomeServer", Spy)

    def opener(self, result: bool) -> None:
        def fake(url: str, **_: Any) -> bool:
            self.links.append(url)
            return result

        self.monkeypatch.setattr("remo_cli.core.ide.open_in_browser", fake)

    def invoke(
        self,
        args: list[str],
        interact: Callable[[HomeServer], None] | None = None,
        *,
        sig: int = signal.SIGTERM,
        input: str | None = None,  # noqa: A002
    ) -> Result:
        finished = threading.Event()

        def driver() -> None:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and not finished.is_set():
                if self.servers and self.servers[0]._thread is not None:
                    break
                time.sleep(0.01)
            else:
                return  # never started: nothing to stop, and never signal pytest itself
            try:
                if interact is not None:
                    interact(self.servers[0])
            finally:
                os.kill(os.getpid(), sig)

        t = threading.Thread(target=driver)
        t.start()
        try:
            return CliRunner().invoke(home_command, args, input=input)
        finally:
            finished.set()
            t.join(20)


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch) -> Run:
    r = Run(monkeypatch)
    r.opener(True)
    return r


def get(server: HomeServer, path: str, **headers: str) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    conn.request("GET", path, headers=headers)
    res = conn.getresponse()
    body = res.read()
    conn.close()
    return res.status, body


# ---------------------------------------------------------------------------
# port handling
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("port", ["0", "70000", "-5"])
def test_a_port_outside_1_to_65535_is_refused_before_anything_starts(
    run: Run, monkeypatch: pytest.MonkeyPatch, port: str
) -> None:
    started: list[str] = []
    from remo_cli.providers import home as home_mod

    monkeypatch.setattr(home_mod.HomeService, "refresh", lambda self: started.append("discovery"))
    result = run.invoke(["--port", port])
    assert result.exit_code == 1
    assert "1 to 65535" in result.stderr
    assert run.servers == [] and started == []
    assert result.stdout == ""


def test_a_busy_port_names_the_port_and_says_to_omit_it(run: Run) -> None:
    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    held.listen()
    port = held.getsockname()[1]
    try:
        result = run.invoke(["--port", str(port)])
    finally:
        held.close()
    assert result.exit_code == 1
    assert str(port) in result.stderr and "omit --port" in result.stderr.lower()
    assert result.stdout == ""


def test_no_port_chooses_a_free_one_and_stdout_is_only_the_address(run: Run) -> None:
    seen: list[int] = []
    result = run.invoke([], lambda s: seen.append(s.port))
    assert result.exit_code == 0, result.stderr
    assert result.stdout == f"http://127.0.0.1:{seen[0]}/\n"


def test_an_explicit_free_port_is_used(run: Run) -> None:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    result = run.invoke(["--port", str(port)])
    assert result.exit_code == 0, result.stderr
    assert result.stdout == f"http://127.0.0.1:{port}/\n"


@pytest.mark.parametrize("timeout", ["0.4", "121"])
def test_timeout_has_remo_lists_bounds(run: Run, timeout: str) -> None:
    assert run.invoke(["--timeout", timeout]).exit_code == 2


@pytest.mark.parametrize("timeout", ["0.5", "120"])
def test_timeout_accepts_the_bounds(run: Run, timeout: str) -> None:
    assert run.invoke(["--timeout", timeout]).exit_code == 0


# ---------------------------------------------------------------------------
# the sign-in link
# ---------------------------------------------------------------------------


def test_the_sign_in_link_goes_to_the_browser_and_not_to_the_terminal(run: Run) -> None:
    result = run.invoke([])
    assert result.exit_code == 0
    assert len(run.links) == 1 and LINK.fullmatch(run.links[0])
    code = run.links[0].split("c=")[1]
    assert code not in result.stdout and code not in result.stderr
    assert "login?c=" not in result.stdout + result.stderr


def test_the_browser_link_signs_in(run: Run) -> None:
    out: dict[str, Any] = {}

    def interact(server: HomeServer) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        conn.request("GET", run.links[0].removeprefix(server.session.origin))
        res = conn.getresponse()
        res.read()
        out["status"] = res.status
        out["cookie"] = res.getheader("Set-Cookie")

    assert run.invoke([], interact).exit_code == 0
    assert out["status"] == 303 and out["cookie"].startswith("remo_home_")


def test_no_open_prints_the_link_on_stderr_only(run: Run) -> None:
    result = run.invoke(["--no-open"])
    assert result.exit_code == 0
    assert run.links == []
    assert LINK.search(result.stderr) and "login?c=" not in result.stdout


def test_a_browser_that_does_not_open_falls_back_to_stderr(run: Run) -> None:
    run.opener(False)
    result = run.invoke([])
    assert len(run.links) == 1
    assert run.links[0] in result.stderr and "login?c=" not in result.stdout


def test_enter_on_a_terminal_prints_a_fresh_link(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(home_cli, "_stdin_is_tty", lambda: True)
    lines = iter(["\n", "\n"])
    done = threading.Event()

    def read_line() -> str:
        try:
            return next(lines)
        except StopIteration:
            done.wait(10)
            return ""

    monkeypatch.setattr(home_cli, "_read_line", read_line)

    def interact(server: HomeServer) -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and len(server.session.codes) < 3:
            time.sleep(0.01)
        done.set()

    result = run.invoke(["--no-open"], interact)
    links = LINK.findall(result.stderr)
    assert len(links) == 3 and len(set(links)) == 3  # the first, then one per Enter
    assert "Press Enter for a new sign-in link" in result.stderr


def test_end_of_input_on_a_non_terminal_does_not_stop_home(run: Run) -> None:
    alive: dict[str, Any] = {}

    def interact(server: HomeServer) -> None:
        time.sleep(0.5)  # stdin hit EOF immediately; Home must still answer
        alive["status"] = get(server, "/")[0]

    result = run.invoke(["--no-open"], interact, input="")
    assert result.exit_code == 0
    assert alive["status"] == 401  # served (signed-out), not stopped
    assert "Press Enter" not in result.stderr


# ---------------------------------------------------------------------------
# stopping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP, signal.SIGINT])
def test_a_signal_stops_home_and_exits_zero(run: Run, sig: int) -> None:
    result = run.invoke([], sig=sig)
    assert result.exit_code == 0, result.stderr
    assert "Home stopped" in result.stderr
    assert run.servers[0]._thread is None  # the listener is closed


def test_a_keyboard_interrupt_stops_home_and_exits_zero(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(home_cli, "_install_signals", lambda stop: {})
    result = run.invoke([], sig=signal.SIGINT)
    assert result.exit_code == 0, result.stderr
    assert "Home stopped" in result.stderr


def test_the_port_is_released_when_home_stops(run: Run) -> None:
    ports: list[int] = []
    run.invoke([], lambda s: ports.append(s.port))
    with socket.socket() as s:
        s.bind(("127.0.0.1", ports[0]))


def test_an_unreadable_registry_exits_one_with_the_registrys_message(
    run: Run, tmp_config_dir: Path
) -> None:
    (tmp_config_dir / "registry.json").write_text('{"version": 999, "hosts": []}')
    result = run.invoke([])
    assert result.exit_code == 1
    assert result.stderr.startswith("Error:")
    assert "Home stopped" not in result.stderr  # it never started
    assert result.stdout == ""
    assert run.servers and run.servers[0]._thread is None  # the port was released


def test_help_lists_the_options() -> None:
    result = CliRunner().invoke(home_command, ["--help"])
    assert result.exit_code == 0
    for option in ("--port", "--no-open", "--timeout", "--verbose"):
        assert option in result.output


# ---------------------------------------------------------------------------
# the exit summary (contracts/cli.md)
# ---------------------------------------------------------------------------


def test_the_exit_summary_names_each_host_whose_tabs_lose_their_connection() -> None:
    text = exit_summary({"box": ["api"], "gpu-1": ["train"]})
    assert "forwards to box and gpu-1 are closed" in text
    assert "project tabs for api (box) and train (gpu-1) lost their connection" in text
    assert "`remo home`" in text and "`remo ide box -p api`" in text
    assert "keep running" in text


def test_the_exit_summary_without_forwards() -> None:
    assert exit_summary({}) == "Home stopped. It held no forwards; nothing else was changed."


def test_stopping_prints_the_summary_of_what_the_pool_closed(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def close_all(self: ForwardPool) -> dict[str, list[str]]:
        calls.append("close_all")
        return {"box": ["api"]}

    monkeypatch.setattr(ForwardPool, "close_all", close_all)
    result = run.invoke([])
    assert calls == ["close_all"]  # exactly once
    assert "forwards to box are closed" in result.stderr and "api (box)" in result.stderr


def test_stopping_never_stops_editors_or_logs_out_and_never_touches_other_processes(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    from remo_cli.providers import ide as ide_mod

    for name in ("stop", "logout", "enable", "open_editor"):
        monkeypatch.setattr(ide_mod, name, lambda *a, **k: pytest.fail("Home touched a host"))
    sibling = subprocess.Popen(["sleep", "30"])  # an ssh forward some other `remo ide` started
    try:
        result = run.invoke([])
        assert result.exit_code == 0
        assert sibling.poll() is None  # still running
    finally:
        sibling.kill()
        sibling.wait()


# ---------------------------------------------------------------------------
# secret hygiene (FR-033, FR-044)
# ---------------------------------------------------------------------------


def test_verbose_never_logs_the_code_session_or_token_and_creates_no_file(
    run: Run, tmp_config_dir: Path, tmp_path: Path
) -> None:
    seen: dict[str, str] = {}

    def interact(server: HomeServer) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
        conn.request("GET", run.links[0].removeprefix(server.session.origin))
        res = conn.getresponse()
        res.read()
        cookie = res.getheader("Set-Cookie").split(";")[0]
        seen["sid"] = cookie.split("=", 1)[1]
        seen["token"] = server.session.csrf_token
        seen["code"] = run.links[0].split("c=")[1]
        get(server, "/", Cookie=cookie)
        get(server, "/api/inventory", Cookie=cookie, **{"X-Remo-Home-Token": seen["token"]})
        get(server, "/login?c=" + "Z" * 43)

    before = {p for p in tmp_config_dir.rglob("*")}
    result = run.invoke(["--verbose"], interact)
    assert result.exit_code == 0
    text = result.stdout + result.stderr
    for secret in seen.values():
        assert secret not in text
    assert "GET /login 303" in result.stderr and "GET /login 401" in result.stderr
    assert "c=" not in result.stderr
    assert {p for p in tmp_config_dir.rglob("*")} == before


# ---------------------------------------------------------------------------
# two Homes at once (FR-004a): real processes
# ---------------------------------------------------------------------------


def _start_home(env: dict[str, str]) -> tuple[subprocess.Popen[str], str, str]:
    proc = subprocess.Popen(
        [sys.executable, "-m", "remo_cli", "home", "--no-open"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        cwd=REPO_ROOT,
    )
    assert proc.stdout is not None and proc.stderr is not None
    address = proc.stdout.readline().strip()
    link = ""
    for _ in range(20):
        line = proc.stderr.readline()
        found = LINK.search(line)
        if found:
            link = found.group(0)
            break
    return proc, address, link


def _sign_in(link: str) -> tuple[str, str]:
    """Redeem *link*; the cookie and the page token."""
    host_port = link.split("/")[2]
    conn = http.client.HTTPConnection(host_port, timeout=5)
    conn.request("GET", link.split(host_port)[1])
    res = conn.getresponse()
    res.read()
    cookie = res.getheader("Set-Cookie").split(";")[0]
    conn.request("GET", "/", headers={"Cookie": cookie})
    page = conn.getresponse().read().decode()
    token = re.search(r'name="remo-home-token" content="([^"]+)"', page).group(1)  # type: ignore[union-attr]
    conn.close()
    return cookie, token


def test_two_homes_share_nothing(tmp_path: Path) -> None:
    home = tmp_path / "h"
    config = tmp_path / "cfg"
    home.mkdir()
    config.mkdir()
    env = {
        **os.environ,
        "HOME": str(home),
        "REMO_HOME": str(config),
        "XDG_CONFIG_HOME": str(tmp_path / "x"),
    }
    a, addr_a, link_a = _start_home(env)
    b, addr_b, link_b = _start_home(env)
    try:
        assert addr_a != addr_b and link_a and link_b
        cookie_a, token_a = _sign_in(link_a)
        cookie_b, token_b = _sign_in(link_b)
        assert cookie_a.split("=")[0] != cookie_b.split("=")[0]
        assert token_a != token_b
        host_b = addr_b.split("/")[2]
        # A's session and token are not B's
        conn = http.client.HTTPConnection(host_b, timeout=5)
        conn.request(
            "GET", "/api/inventory", headers={"Cookie": cookie_a, "X-Remo-Home-Token": token_a}
        )
        assert conn.getresponse().status == 401
        conn.close()
        conn = http.client.HTTPConnection(host_b, timeout=5)
        conn.request(
            "GET", "/api/inventory", headers={"Cookie": cookie_b, "X-Remo-Home-Token": token_a}
        )
        assert conn.getresponse().status == 403
        conn.close()
        conn = http.client.HTTPConnection(host_b, timeout=5)
        conn.request(
            "GET", "/api/inventory", headers={"Cookie": cookie_b, "X-Remo-Home-Token": token_b}
        )
        res = conn.getresponse()
        assert res.status == 200 and "rows" in json.loads(res.read())
        conn.close()
        files = {p.relative_to(tmp_path) for p in tmp_path.rglob("*") if p.is_file()}
        assert files == set()  # no lock, state or session file of any kind
    finally:
        for proc in (a, b):
            proc.send_signal(signal.SIGTERM)
        for proc in (a, b):
            assert proc.wait(timeout=15) == 0
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
