"""remo-session-shell and the terminals (spec 033: US1, US4, US5, US9).

Runs the rendered script in a temp HOME against stateful stub ``devcontainer``
and ``docker`` binaries (the harness of test_session_shell_container_ownership):
the stub ``exec`` stands in for the container and logs what the host asked it to
run. A real tmux appears only where a test says so, on a private socket.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.unit.test_session_shell import BASH, RELEASE, render
from tests.unit.test_session_shell_container_ownership import Host, finish  # noqa: F401
from tests.unit.test_session_shell_container_ownership import host as host  # noqa: F401  (fixture)
from tests.unit.tmux_harness import PtyClient, make_tools, require_tmux, short_dir


MOUNT = re.compile(r"--mount type=bind,source=\S+/container-tools,target=/opt/remo,readonly")


def _calls(host: Host) -> list[str]:
    return host.calls()


def _up_lines(host: Host) -> list[str]:
    return [c for c in _calls(host) if c == "up"]


def _devcontainer_up_args(host: Host) -> str:
    """The devcontainer stub only logs "up"; record the full argv beside it."""
    return (host.root / "up_args.log").read_text()


@pytest.fixture
def argv_host(host: Host) -> Host:
    """The ownership harness, with `up`'s whole argv and `tmux` calls logged."""
    host.script.write_text(render("remo-session-shell.sh.j2", devcontainer_cli_bin="deacon"))
    host._shim("deacon", '[ "$1" = --user-data-folder ] || exit 2\nshift 2\nexec devcontainer "$@"')
    f = host.flags
    host._shim(
        "devcontainer",
        'case "$1" in\n'
        f'  up) echo "up" >>"{host.log}"; echo "$*" >>"{host.root}/up_args.log"\n'
        f'      touch "{host.running}" ;;\n'
        "  exec) shift\n"
        '    case " $* " in\n'
        '      *" remo-term "*)\n'
        '        for a in "$@"; do verb=$a; done\n'
        '        echo "term $*" >>"' + str(host.root) + '/exec_args.log"\n'
        '        case "$verb" in\n'
        f'          view) echo "exec" >>"{host.log}"; exit "${{EXEC_RC:-0}}" ;;\n'
        f'          idle) echo "idle" >>"{host.log}"; exit "$(cat "{f}/idle_rc" 2>/dev/null || echo 0)" ;;\n'
        f'          count) echo "count" >>"{host.log}"; cat "{f}/count" 2>/dev/null || echo 0; exit 0 ;;\n'
        "        esac; exit 0 ;;\n"
        f'      *"tar -xf"*) echo "stream" >>"{host.log}"; cat >/dev/null; exit "$(cat "{f}/stream_rc" 2>/dev/null || echo 0)" ;;\n'
        f'      *) echo "probe" >>"{host.log}"; echo "PWNED $(id -u)"; echo "../../etc/passwd"; [ -e "{f}/no_tools" ] && exit 1; exit 0 ;;\n'
        "    esac ;;\n"
        "esac",
    )
    host._shim("tmux", f'echo "tmux $*" >>"{host.log}"')
    (host.root / "up_args.log").write_text("")
    (host.root / "exec_args.log").write_text("")
    return host


# ------------------------------------------------------------------ US1


def test_launch_order_for_a_devcontainer_project(argv_host: Host) -> None:
    host = argv_host
    result = host.run()
    assert result.returncode == 0, result.stderr
    # up (with the tools mount: no container existed), the probe, then the viewer
    calls = _calls(host)
    assert calls.index("up") < calls.index("probe") < calls.index("exec")
    assert MOUNT.search(_devcontainer_up_args(host))
    view = next(
        line for line in (host.root / "exec_args.log").read_text().splitlines() if line.endswith("remo-term view")
    )
    assert f"--workspace-folder {host.project}" in view
    assert f"r={RELEASE}" in view and "REMO_PROJECT=demo" in view
    assert view.endswith("remo-term view")
    # No host-side tmux for a project with a dev container (FR-021, invariant 12).
    assert not any(c.startswith("tmux") for c in calls)
    # The host never read the probe's answer (FR-033).
    assert "PWNED" not in result.stdout and "passwd" not in result.stdout


def test_an_existing_container_is_not_given_a_mount_and_a_rebuild_is(argv_host: Host) -> None:
    host = argv_host
    host.flag("exists")
    host.run()
    assert not MOUNT.search(_devcontainer_up_args(host)), "a container that exists cannot gain a mount"
    (host.project / ".devcontainer-rebuild").write_text("")
    (host.root / "up_args.log").write_text("")
    host.run()
    args = _devcontainer_up_args(host)
    assert "--remove-existing-container" in args and MOUNT.search(args)
    assert not (host.project / ".devcontainer-rebuild").exists()


def test_tools_missing_in_a_running_container_are_streamed_then_the_viewer_runs(argv_host: Host) -> None:
    host = argv_host
    host.flag("exists")
    host.flag("no_tools")
    result = host.run()
    assert result.returncode == 0, result.stderr
    calls = _calls(host)
    assert calls.index("probe") < calls.index("stream") < calls.index("exec")


def test_tools_already_present_means_no_stream(argv_host: Host) -> None:
    host = argv_host
    host.flag("exists")
    host.run()
    assert "stream" not in _calls(host)


def test_reference_cli_streams_into_fresh_container_without_mount(argv_host: Host) -> None:
    host = argv_host
    host.script.write_text(render("remo-session-shell.sh.j2"))
    host.flag("no_tools")
    result = host.run()
    assert result.returncode == 0, result.stderr
    assert "--mount" not in _devcontainer_up_args(host)
    assert _calls(host).index("up") < _calls(host).index("stream") < _calls(host).index("exec")


def test_reference_cli_with_no_tar_does_not_offer_to_recreate(argv_host: Host) -> None:
    host = argv_host
    host.script.write_text(render("remo-session-shell.sh.j2"))
    host.flag("no_tools")
    host.flag("stream_rc", "3\n")
    result = host.run()
    assert result.returncode == 1
    assert "reference Dev Containers CLI needs tar" in result.stderr
    assert "--remove-existing-container" not in _devcontainer_up_args(host)


def test_no_tar_without_a_terminal_refuses_and_recreates_nothing(argv_host: Host) -> None:
    host = argv_host
    host.flag("exists")
    host.flag("no_tools")
    host.flag("stream_rc", "3\n")
    result = host.run()  # stdin is a pipe: not a terminal
    assert result.returncode == 1
    assert "must be recreated" in result.stdout
    assert "not an interactive terminal" in result.stdout
    assert "exec" not in _calls(host)
    assert "--remove-existing-container" not in _devcontainer_up_args(host)


def _run_on_a_tty(host: Host, answer: bytes) -> tuple[int, str]:
    env = {"PATH": f"{host.shims}:{host.tools}", "HOME": str(host.home), "SHELL": "/bin/sh"}
    assert BASH is not None
    client = PtyClient([BASH, str(host.script), "--project", "demo"], env=env)
    try:
        deadline_text = "Type \"yes\""
        for _ in range(200):
            if deadline_text.encode() in bytes(client.output):
                break
            import time

            time.sleep(0.05)
        client.send(answer)
        status = client.wait_exit(30)
        return status, bytes(client.output).decode(errors="replace")
    finally:
        client.close()


def test_no_tar_on_a_terminal_recreates_only_after_yes(argv_host: Host) -> None:
    host = argv_host
    host.flag("exists")
    host.flag("no_tools")
    host.flag("stream_rc", "3\n")
    status, out = _run_on_a_tty(host, b"no\n")
    assert status == 1 and "Not recreated" in out
    assert "--remove-existing-container" not in _devcontainer_up_args(host)
    status, out = _run_on_a_tty(host, b"yes\n")
    args = _devcontainer_up_args(host)
    assert "--remove-existing-container" in args and MOUNT.search(args)
    assert status == 0, out


# ------------------------------------------------------------------ US4 (stop rule's terminal condition)


def test_a_viewer_that_ends_with_terminals_left_stops_nothing(argv_host: Host) -> None:
    host = argv_host
    host.flag("idle_rc", "1\n")
    result = host.run()
    assert result.returncode == 0, result.stderr
    assert host.stops() == 0 and host.running.exists()
    assert "terminals are still open" in result.stdout


@pytest.mark.parametrize("rc", ["0", "1", "2", "124", "9", "255"])
def test_only_idle_zero_means_no_terminal(argv_host: Host, rc: str) -> None:
    host = argv_host
    host.flag("idle_rc", rc + "\n")
    host.run()
    assert host.stops() == (1 if rc == "0" else 0)


def test_a_host_without_remo_tools_starts_nothing(argv_host: Host) -> None:
    host = argv_host
    (host.home / ".local" / "share" / "remo" / "container-tools" / "CURRENT").unlink()
    # The host has no tools at all: the session shell refuses before starting anything.
    result = host.run()
    assert result.returncode == 1 and "tools are not installed" in result.stderr
    assert host.stops() == 0 and _devcontainer_up_args(host) == ""


# ------------------------------------------------------------------ FR-044


def test_a_pending_rebuild_with_terminals_open_is_reported_not_run(argv_host: Host) -> None:
    host = argv_host
    host.running.touch()
    host.flag("idle_rc", "1\n")
    host.flag("count", "3\n")
    (host.project / ".devcontainer-rebuild").write_text("")
    result = host.run()
    assert result.returncode == 0, result.stderr
    assert "A rebuild is pending; it would end 3 terminals. End them, then attach again." in result.stdout
    assert "--remove-existing-container" not in _devcontainer_up_args(host)
    assert (host.project / ".devcontainer-rebuild").exists(), "still pending"
    assert "exec" in _calls(host), "attached without rebuilding"


def test_a_pending_config_change_with_terminals_open_stays_pending(argv_host: Host) -> None:
    host = argv_host
    host.running.touch()
    host.run()  # stores the hash
    (host.project / ".devcontainer" / "devcontainer.json").write_text('{"changed": 1}')
    host.flag("idle_rc", "1\n")
    host.flag("count", "<script>\n")
    (host.root / "up_args.log").write_text("")
    first = host.run()
    assert "open terminals could not be ruled out" in first.stdout
    assert "<script>" not in first.stdout
    assert "--remove-existing-container" not in _devcontainer_up_args(host)
    host.flag("idle_rc", "0\n")  # the terminals ended
    host.run()
    assert "--remove-existing-container" in _devcontainer_up_args(host)


def test_a_rebuild_with_no_terminals_runs(argv_host: Host) -> None:
    host = argv_host
    host.running.touch()
    (host.project / ".devcontainer-rebuild").write_text("")
    result = host.run()
    assert "Manual rebuild requested..." in result.stdout
    assert "--remove-existing-container" in _devcontainer_up_args(host)


# ------------------------------------------------------------------ US5 (nothing crosses the boundary)

FORBIDDEN = ("docker.sock", "podman.sock", "/run/user", "TMUX", "ZELLIJ", "tmux.sock")


def test_no_socket_or_engine_socket_reaches_the_container_on_any_path(argv_host: Host) -> None:
    host = argv_host
    host.flag("no_tools")
    host.flag("exists")
    host.flag("idle_rc", "1\n")
    host.run()
    host.run("--exec", "make")
    host.flag("idle_rc", "0\n")  # no terminals: the rebuild runs, with the mount
    (host.project / ".devcontainer-rebuild").write_text("")
    host.run()
    argv = _devcontainer_up_args(host) + (host.root / "exec_args.log").read_text()
    for bad in FORBIDDEN:
        assert bad not in argv, bad
    # The only mount is remo's tools folder, read-only.
    mounts = re.findall(r"--mount (\S+)", argv)
    assert mounts, argv and all(m.endswith("target=/opt/remo,readonly") for m in mounts)
    assert not any(c.startswith("tmux") for c in _calls(host))


# ------------------------------------------------------------------ US9 (plain projects, the person's own tmux)


def test_a_plain_project_uses_remos_socket_folder_and_never_the_default_socket() -> None:
    tmux = require_tmux()
    with short_dir() as root:
        tools_root = root / "tools-root"
        tools = make_tools(root)  # tmux.conf, remo-term, tmux
        release = tools_root / RELEASE
        release.mkdir(parents=True)
        for name in ("tmux.conf", "remo-term"):
            shutil.copy(tools / name, release / name)
        (release / "VERSION").write_text(RELEASE + "\n")
        (tools_root / "CURRENT").write_text(RELEASE + "\n")
        home = root / "home"
        (home / ".local" / "state" / "remo").mkdir(parents=True)
        (home / ".local" / "state" / "remo" / "local.env").write_text(f"REMO_TMUX={tmux}\n")
        project = root / "proj"
        project.mkdir()
        # The person's own tmux, on the DEFAULT socket of a private TMUX_TMPDIR.
        own = root / "own"
        own.mkdir(mode=0o700)
        env = {**os.environ, "HOME": str(home), "TMUX_TMPDIR": str(own), "REMO_TOOLS_ROOT": str(tools_root)}
        for var in ("TMUX", "TMUX_PANE"):
            env.pop(var, None)
        subprocess.run([tmux, "new-session", "-d", "-s", "mine", "sleep 600"], env=env, check=True)
        try:
            lib = root / "remo-lib.sh"
            lib.write_text(render("remo-lib.sh.j2"))
            script = (
                f'. "{lib}"; remo_host_term proj "{project}" new && remo_host_term proj "{project}" count; '
                f'remo_project_terminals proj "{project}" devcontainer'
            )
            assert BASH is not None
            r = subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=env, timeout=60, check=False)
            assert r.returncode == 0, r.stderr
            assert r.stdout.split() == ["1", "1", "1"]
            sockdir = home / ".local" / "state" / "remo" / "tmux"
            assert len(list(sockdir.glob("proj-*.sock"))) == 1
            assert sockdir.stat().st_mode & 0o777 == 0o700
            # The person's tmux lists only its own session, and was not touched.
            listing = subprocess.run([tmux, "ls"], env=env, capture_output=True, text=True, check=True).stdout
            assert listing.count("\n") == 1 and listing.startswith("mine:")
            # remo's own server never read or wrote ~/.tmux.conf.
            assert not (home / ".tmux.conf").exists()
        finally:
            for sock in list((home / ".local" / "state" / "remo" / "tmux").glob("*.sock")):
                subprocess.run([tmux, "-S", str(sock), "kill-server"], capture_output=True, check=False)
            subprocess.run([tmux, "kill-server"], env=env, capture_output=True, check=False)


# ------------------------------------------- a streamed copy goes stale (#416)


def _tools_check(host: Host, tmp: Path, release: str) -> tuple[str, str]:
    """The host's stamp of its tools and the container-side check built from it."""
    lib = host.home / ".local" / "bin" / "remo-lib.sh"
    out = subprocess.run(
        [BASH or "bash", "-c", f'. "{lib}"; s=$(remo_tools_stamp "$1") || exit 7; printf "%s\\n" "$s"; _remo_container_tools_check "$1" "$s"', "x", release],
        capture_output=True,
        text=True,
        env={**os.environ, "REMO_TOOLS_ROOT": str(tmp / "host-tools")},
        check=False,
    )
    assert out.returncode == 0, out.stderr
    stamp, script = out.stdout.split("\n", 1)
    return stamp, script


def test_a_streamed_copy_is_current_only_while_it_matches_the_hosts_tools(argv_host: Host, tmp_path: Path) -> None:
    # A release name of its own: the check looks in the container's real /tmp.
    release = f"9.9z-r{os.getpid()}"
    host_tools = tmp_path / "host-tools" / release
    host_tools.mkdir(parents=True)
    (host_tools / "remo-term").write_text("new remo-term\n")
    (host_tools / "tmux.conf").write_text("new tmux.conf\n")
    copy = Path("/tmp/remo-tools") / release
    if copy.exists():
        shutil.rmtree(copy)
    copy.mkdir(parents=True)
    try:
        (copy / "VERSION").write_text(release + "\n")
        (copy / "remo-term").write_text("new remo-term\n")
        (copy / "tmux.conf").write_text("old tmux.conf\n")
        stamp, script = _tools_check(argv_host, tmp_path, release)
        assert re.fullmatch(r"[0-9]+-[0-9]+", stamp)

        def check() -> int:
            return subprocess.run(["sh", "-c", script], check=False).returncode

        assert check() == 1, "an upgrade changed tmux.conf: the copy is stale and is streamed again"
        (copy / "tmux.conf").write_text("new tmux.conf\n")
        assert check() == 0
        (copy / "VERSION").unlink()
        assert check() == 1, "an incomplete copy is not present"
    finally:
        shutil.rmtree(copy, ignore_errors=True)
