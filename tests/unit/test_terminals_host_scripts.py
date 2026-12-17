"""The host scripts' side of terminals (spec 033): remo-host's `terminals` count
and capabilities, the stop rule run from `sessions list`, remo-lib's tmux
helpers, and the properties that keep a container's output harmless.

Everything runs the rendered scripts against fake ``remo-term``, ``tmux``,
``devcontainer`` and ``docker`` binaries in a temp HOME: no real tmux, container
engine or session is involved.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.unit.test_ansible_templates import (  # noqa: F401  (fixture)
    BASH,
    TEMPLATE_ROOT,
    _run_remo_host,
    _write_shim,
    rendered_script,
)
from tests.unit.test_session_shell import approve_reference, render

RELEASE = "3.8-r1"


def install_fake_term(
    home: Path,
    *,
    count: str = "0",
    listing: str = "",
    delay: int = 0,
    tmux_version: str | None = "tmux 3.8",
    local_env: bool = False,
) -> Path:
    """remo's tools as the tmux role leaves them, with a remo-term that answers
    `count`/`list` from files and logs `end`. Returns the release folder."""
    share = home / ".local" / "share" / "remo"
    release = share / "container-tools" / RELEASE
    release.mkdir(parents=True, exist_ok=True)
    (share / "container-tools" / "CURRENT").write_text(RELEASE + "\n")
    (release / "VERSION").write_text(RELEASE + "\n")
    (release / "count.out").write_text(count)
    (release / "list.out").write_text(listing)
    (release / "remo-term").write_text(
        "#!/bin/sh\n"
        'D=$(dirname "$0")\n'
        'for a in "$@"; do verb=$a; done\n'
        'echo "$*" >>"$D/calls.log"\n'
        f"{'sleep ' + str(delay) if delay else ':'}\n"
        'case "$verb" in\n'
        '  count) cat "$D/count.out" ;;\n'
        '  list) cat "$D/list.out" ;;\n'
        "esac\n"
        "exit 0\n"
    )
    if tmux_version is not None:
        tmux = share / "tmux" / RELEASE / "bin" / "tmux"
        tmux.parent.mkdir(parents=True, exist_ok=True)
        tmux.write_text(f"#!/bin/sh\n[ \"$1\" = -V ] && echo '{tmux_version}'\nexit 0\n")
        tmux.chmod(0o755)
    if local_env:
        state = home / ".local" / "state" / "remo"
        state.mkdir(parents=True, exist_ok=True)
        (state / "local.env").write_text("REMO_TMUX=/opt/detected/tmux\n")
    return release


def _list(script: Path, tmp_path: Path, **kw) -> dict:
    result = _run_remo_host(script, tmp_path, "sessions", "list", "--json", **kw)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _project(payload: dict, name: str) -> dict:
    return next(p for p in payload["projects"] if p["name"] == name)


# ----------------------------------------------------------- capabilities


@pytest.mark.parametrize(
    ("version", "expected"),
    [("tmux 3.8", True), ("tmux 3.4", True), ("tmux 3.3a", False), ("tmux 2.9", False), (None, False)],
)
def test_capabilities_tmux_needs_3_4_and_remos_tools(rendered_script: Path, tmp_path: Path, version, expected) -> None:
    install_fake_term(tmp_path / "home", tmux_version=version)
    payload = json.loads(_run_remo_host(rendered_script, tmp_path, "capabilities", "--json").stdout)
    assert payload["tmux"] is expected
    assert payload["zellij"] is False
    assert {"terminals.count", "terminals.list"} <= set(payload["operations"])


def test_capabilities_tmux_false_without_the_tools_folder(rendered_script: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    install_fake_term(home)
    shutil.rmtree(home / ".local" / "share" / "remo" / "container-tools")
    assert json.loads(_run_remo_host(rendered_script, tmp_path, "capabilities", "--json").stdout)["tmux"] is False


def test_a_local_machine_uses_the_tmux_it_detected(rendered_script: Path, tmp_path: Path) -> None:
    home = tmp_path / "home"
    install_fake_term(home, tmux_version=None, local_env=True)
    detected = tmp_path / "detected" / "tmux"
    detected.parent.mkdir()
    detected.write_text("#!/bin/sh\n[ \"$1\" = -V ] && echo 'tmux 3.6'\n")
    detected.chmod(0o755)
    (home / ".local" / "state" / "remo" / "local.env").write_text(f"REMO_TMUX={detected}\n")
    assert json.loads(_run_remo_host(rendered_script, tmp_path, "capabilities", "--json").stdout)["tmux"] is True


# ----------------------------------------------------- sessions list: terminals


@pytest.mark.parametrize(
    ("count", "terminals", "state"),
    [("0\n", 0, "absent"), ("1\n", 1, "active"), ("12\n", 12, "active"), ("007\n", 7, "active")],
)
def test_list_reports_the_terminal_count_and_maps_the_state(
    rendered_script: Path, tmp_path: Path, count: str, terminals: int, state: str
) -> None:
    install_fake_term(tmp_path / "home", count=count)
    entry = _project(_list(rendered_script, tmp_path), "alpha")
    assert entry["terminals"] == terminals
    assert entry["zellij_state"] == state  # active/absent only: older CLIs reject anything else


MALICIOUS = [
    "3; touch {flag}\n",
    "$(touch {flag})\n",
    "`touch {flag}`\n",
    "../x\n",
    "-1\n",
    "1 2\n",
    "\x1b[31m5\n",
    "9999\n",
    "A" * 5000 + "\n",
    "\n",
    "",
]


@pytest.mark.parametrize("out", MALICIOUS)
def test_malicious_count_output_is_null_and_nothing_is_evaluated(rendered_script: Path, tmp_path: Path, out: str) -> None:
    flag = tmp_path / "pwned"
    install_fake_term(tmp_path / "home", count=out.format(flag=flag))
    entry = _project(_list(rendered_script, tmp_path), "alpha")
    assert entry["terminals"] is None
    assert entry["zellij_state"] == "active"  # unknown counts as live: the safe direction for `remo resume`
    assert not flag.exists()
    assert not list(tmp_path.glob("**/x"))


def test_a_count_that_does_not_answer_in_two_seconds_is_null(rendered_script: Path, tmp_path: Path) -> None:
    install_fake_term(tmp_path / "home", count="4\n", delay=6)
    entry = _project(_list(rendered_script, tmp_path), "alpha")
    assert entry["terminals"] is None


def test_a_host_without_remo_tools_has_no_terminals(rendered_script: Path, tmp_path: Path) -> None:
    entry = _project(_list(rendered_script, tmp_path), "alpha")
    assert entry["terminals"] == 0 and entry["zellij_state"] == "absent"


# ------------------------------------------- a dev-container project's count, and FR-043


def _container_shims(tmp_path: Path, *, running: bool, count: str = "0\n", idle_rc: int = 0) -> tuple[Path, Path]:
    approve_reference(tmp_path / "home", tmp_path / "projects" / "beta")
    shims = tmp_path / "shims"
    log = tmp_path / "calls.log"
    _write_shim(
        shims,
        "docker",
        f'echo "docker $*" >>"{log}"\n'
        'case "$1" in\n'
        f"  ps) {'echo cid1' if running else ':'} ;;\n"
        "  inspect) case \"$3\" in *StartedAt*) echo T1 ;; *) echo 0 ;; esac ;;\n"
        "esac",
    )
    _write_shim(
        shims,
        "devcontainer",
        'for a in "$@"; do verb=$a; done\n'
        f'echo "devcontainer $verb" >>"{log}"\n'
        'case "$verb" in\n'
        f'  count) printf "%s" "{count.strip()}"; echo ;;\n'
        f"  idle) exit {idle_rc} ;;\n"
        "esac",
    )
    return shims, log


def _sess_dir(tmp_path: Path, project_dir: Path) -> Path:
    lib = tmp_path / "remo-lib.sh"
    out = subprocess.run(
        [BASH, "-c", f'. "{lib}"; remo_sess_init "{project_dir}"; echo "$REMO_SESS_DIR"'],
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home")},
        check=True,
    )
    return Path(out.stdout.strip())


def test_a_running_container_is_counted_through_the_runtimes_exec(rendered_script: Path, tmp_path: Path) -> None:
    install_fake_term(tmp_path / "home")
    shims, log = _container_shims(tmp_path, running=True, count="3\n")
    entry = _project(_list(rendered_script, tmp_path, path_prepend=shims), "beta")
    assert entry["terminals"] == 3 and entry["zellij_state"] == "active"
    assert "devcontainer count" in log.read_text()


def test_a_stopped_container_counts_zero_and_is_not_started_or_asked(rendered_script: Path, tmp_path: Path) -> None:
    install_fake_term(tmp_path / "home")
    shims, log = _container_shims(tmp_path, running=False)
    entry = _project(_list(rendered_script, tmp_path, path_prepend=shims), "beta")
    assert entry["terminals"] == 0
    assert not [c for c in log.read_text().splitlines() if c.startswith("devcontainer ")]


@pytest.mark.parametrize(
    ("count", "owner", "stops"),
    [
        ("0\n", True, 1),  # no terminal left, remo's container, nobody else: stop (FR-043)
        ("2\n", True, 0),
        ("bogus\n", True, 0),  # unknown (null) never stops anything
        ("0\n", False, 0),  # not remo's container
    ],
)
def test_sessions_list_runs_the_stop_rule_only_when_every_condition_holds(
    rendered_script: Path, tmp_path: Path, count: str, owner: bool, stops: int
) -> None:
    install_fake_term(tmp_path / "home")
    shims, log = _container_shims(tmp_path, running=True, count=count)
    (tmp_path / "remo-lib.sh").exists()  # installed beside the script by the fixture
    if owner:
        sess = _sess_dir(tmp_path, tmp_path / "projects" / "beta")
        sess.mkdir(parents=True)
        (sess / "owner").write_text("cid1 T1\n")
    payload = _list(rendered_script, tmp_path, path_prepend=shims)
    stopped = [c for c in log.read_text().splitlines() if c.startswith("docker stop")]
    assert len(stopped) == stops
    if stops:
        assert _project(payload, "beta")["devcontainer_running"] == "stopped"


# ------------------------------------------------------------------ remo-lib helpers


def _lib(tmp_path: Path, snippet: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    lib = tmp_path / "remo-lib.sh"
    lib.write_text(render("remo-lib.sh.j2"))
    return subprocess.run(
        [BASH, "-c", f'. "{lib}"\n{snippet}'],
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"), **(env or {})},
        timeout=60,
        check=False,
    )


def test_tmux_socket_dir_is_created_private_and_printed(tmp_path: Path) -> None:
    (tmp_path / "home").mkdir()
    r = _lib(tmp_path, "remo_tmux_socket_dir")
    assert r.returncode == 0, r.stderr
    folder = Path(r.stdout.strip())
    assert folder == tmp_path / "home" / ".local" / "state" / "remo" / "tmux"
    assert oct(folder.stat().st_mode & 0o777) == "0o700"
    assert _lib(tmp_path, "remo_tmux_socket_dir").returncode == 0  # a second call is fine


@pytest.mark.parametrize("mode", [0o755, 0o750, 0o770, 0o707])
def test_tmux_socket_dir_refuses_group_or_other_access(tmp_path: Path, mode: int) -> None:
    folder = tmp_path / "home" / ".local" / "state" / "remo" / "tmux"
    folder.mkdir(parents=True)
    folder.chmod(mode)
    r = _lib(tmp_path, "remo_tmux_socket_dir")
    assert r.returncode == 1 and r.stdout == ""
    assert "accessible to others" in r.stderr and "chmod 700" in r.stderr


def test_tmux_socket_dir_refuses_a_link_and_an_unwritable_parent(tmp_path: Path) -> None:
    state = tmp_path / "home" / ".local" / "state" / "remo"
    state.mkdir(parents=True)
    target = tmp_path / "elsewhere"
    target.mkdir(mode=0o700)
    (state / "tmux").symlink_to(target)
    r = _lib(tmp_path, "remo_tmux_socket_dir")
    assert r.returncode == 1 and "link" in r.stderr
    r = _lib(tmp_path, "remo_tmux_socket_dir", env={"REMO_STATE_DIR": "/proc/nonexistent/remo"})
    assert r.returncode == 1 and "cannot create" in r.stderr


def test_the_old_session_dir_pin_is_gone(tmp_path: Path) -> None:
    assert "remo_pin_session_dir" not in render("remo-lib.sh.j2")


def test_tools_dir_and_release(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert _lib(tmp_path, "remo_tools_dir").returncode == 1
    release = install_fake_term(home)
    (release / "remo-term").exists()
    r = _lib(tmp_path, "remo_tools_release; remo_tools_dir")
    assert r.stdout.split() == [RELEASE, str(release)]
    for bad in ("../../x\n", "3.8\n", "3.8-r1; touch y\n", ""):
        (home / ".local" / "share" / "remo" / "container-tools" / "CURRENT").write_text(bad)
        assert _lib(tmp_path, "remo_tools_release").returncode == 1, bad
    assert not (tmp_path / "y").exists()


def test_host_tmux_is_remos_build_or_the_local_machines_own(tmp_path: Path) -> None:
    home = tmp_path / "home"
    install_fake_term(home)
    assert _lib(tmp_path, "remo_host_tmux").stdout.strip() == str(home / ".local/share/remo/tmux" / RELEASE / "bin/tmux")
    state = home / ".local" / "state" / "remo"
    state.mkdir(parents=True)
    (state / "local.env").write_text("REMO_PROJECTS_DIR=/x\nREMO_TMUX=/opt/homebrew/bin/tmux\n")
    assert _lib(tmp_path, "remo_host_tmux").stdout.strip() == "/opt/homebrew/bin/tmux"
    (state / "local.env").write_text("REMO_TMUX=\n")
    assert _lib(tmp_path, "remo_host_tmux").stdout.strip() == str(home / ".local/share/remo/tmux" / RELEASE / "bin/tmux")
    shutil.rmtree(home / ".local" / "share" / "remo" / "tmux")
    assert _lib(tmp_path, "remo_host_tmux").returncode == 1


def test_host_term_names_the_remo_socket_folder_tmux_and_tools(tmp_path: Path) -> None:
    home = tmp_path / "home"
    release = install_fake_term(home, count="2\n")
    r = _lib(tmp_path, f'remo_host_term proj "{tmp_path}" --mouse off count')
    assert r.returncode == 0, r.stderr
    call = (release / "calls.log").read_text().strip()
    sock = home / ".local" / "state" / "remo" / "tmux"
    tmux = home / ".local" / "share" / "remo" / "tmux" / RELEASE / "bin" / "tmux"
    assert call == f"--project proj --dir {tmp_path} --tmux {tmux} --socket-dir {sock} --mouse off count"
    # without tools the failure says what to run
    shutil.rmtree(home / ".local" / "share" / "remo" / "container-tools")
    r = _lib(tmp_path, f'remo_host_term proj "{tmp_path}" count')
    assert r.returncode == 3 and "remo configure" in r.stderr


def test_container_term_script_is_fixed_and_carries_only_the_release(tmp_path: Path) -> None:
    install_fake_term(tmp_path / "home")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    approve_reference(tmp_path / "home", workspace)
    r = _lib(
        tmp_path,
        'remo_container_term_argv devcontainer "$WORKSPACE" demo count && printf "%s\\n" "${REMO_CT_ARGV[@]}"',
        {"WORKSPACE": str(workspace)},
    )
    assert r.returncode == 0, r.stderr
    argv = r.stdout.splitlines()
    assert argv[:4] == ["devcontainer", "exec", "--workspace-folder", str(workspace)]
    assert "REMO_PROJECT=demo" in argv
    script = next(a for a in argv if a.startswith("r="))
    assert script.startswith(f"r={RELEASE}; for d in /opt/remo/$r /tmp/remo-tools/$r;")
    assert '--project "$REMO_PROJECT"' in script
    assert argv[-2:] == ["remo-term", "count"]


def test_container_term_never_interpolates_the_project_name_into_the_script(tmp_path: Path) -> None:
    """Project names may hold spaces, quotes and `$` (the index allows them): the
    name travels as an `env` assignment, one argument, never as script text."""
    install_fake_term(tmp_path / "home")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    approve_reference(tmp_path / "home", workspace)
    hostile = "a b'; touch PWNED; $(id) \"x"
    r = _lib(
        tmp_path,
        'remo_container_term_argv devcontainer "$WORKSPACE" "$HOSTILE" count && printf "%s\\0" "${REMO_CT_ARGV[@]}"',
        {"HOSTILE": hostile, "WORKSPACE": str(workspace)},
    )
    assert r.returncode == 0, r.stderr
    argv = r.stdout.split("\0")[:-1]
    assert f"REMO_PROJECT={hostile}" in argv
    script = next(a for a in argv if a.startswith("r="))
    assert hostile not in script and "PWNED" not in script
    # Run the script the way the container's sh would, with a stand-in remo-term:
    # the name arrives intact as one argument.
    tools = tmp_path / "opt" / RELEASE
    tools.mkdir(parents=True)
    (tools / "VERSION").write_text(RELEASE)
    (tools / "remo-term").write_text('printf "%s\\n" "$@"\n')
    run = subprocess.run(
        ["sh", "-c", script.replace("/opt/remo/$r", str(tools)), "remo-term", "count"],
        capture_output=True, text=True, env={"REMO_PROJECT": hostile, "PATH": "/usr/bin:/bin"}, cwd=tmp_path, check=False,
    )
    assert run.stdout.splitlines() == ["--project", hostile, "count"]
    assert not (tmp_path / "PWNED").exists()


# ----------------------------------------------------------------- static guards (US5)

HOST_TEMPLATES = [
    "remo-session-shell.sh.j2",
    "project-launch.sh.j2",
    "project-menu.sh.j2",
    "remo-host.sh.j2",
    "remo-lib.sh.j2",
    "devshell.sh.j2",
]


@pytest.mark.parametrize("name", HOST_TEMPLATES)
def test_no_host_script_runs_a_multiplexer_client_itself(name: str) -> None:
    """Invariant 12: tmux is reached only through remo-term (remo_host_term on the
    host, remo_container_term in a container); no host script holds a client, a
    zellij call, or a path of a container-controlled folder in a command."""
    text = render(name, remo_version="1")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    # A tmux/zellij word in command position (line start, after a pipe, &&, ;, $( or `).
    assert not re.search(r"(^|[|;&(`]|\$\()\s*(tmux|zellij)(?=\s)", code, re.M), name
    # remo's tmux version probe is the one place the host binary is run, via the helper's path.
    for line in code.splitlines():
        if re.search(r'"\$t" -V', line):
            assert name == "remo-host.sh.j2"
    # Nothing builds a path into a container-controlled folder for a host command.
    # Container-side paths appear only inside the fixed scripts remo-lib builds
    # for the container to run (they end in the release variable), never in a
    # host command.
    for bad in ("/tmp/remo-tmux-", "/tmp/remo-tools", "/opt/remo"):
        for line in code.splitlines():
            if bad in line:
                # The browser editor's own mounts (spec 032, FR-031) are bind specs
                # for remo's three folders, never a host command.
                editor_mount = name == "remo-lib.sh.j2" and (
                    re.search(
                        r'"type=bind,source=\$(cs|state/(run|data)/\$label),target=/opt/remo-ide/(code-server,readonly|run|data)"',
                        line,
                    )
                    # remo_ide_container_mounted reads what `docker inspect` says is mounted.
                    or re.search(r"grep -qx '/opt/remo-ide/(code-server false|run true|data true)'", line)
                )
                assert (
                    "target=/opt/remo,readonly" in line
                    or (name == "remo-lib.sh.j2" and "$r" in line)
                    or editor_mount
                ), (name, line)


@pytest.mark.parametrize("name", HOST_TEMPLATES)
def test_no_host_script_opens_a_listener(name: str) -> None:
    code = render(name, remo_version="1")
    for pattern in (r"\bnc\b[^\n]*-l", r"\bsocat\b", r"http\.server", r"--listen", r"\bncat\b", r"-L \d+:"):
        assert not re.search(pattern, code), (name, pattern)


def test_only_remo_term_and_remo_lib_name_a_socket_option() -> None:
    for name in HOST_TEMPLATES:
        text = render(name, remo_version="1")
        if name != "remo-lib.sh.j2":
            assert "--socket-dir" not in text and " -S " not in text, name


def test_no_container_ever_gets_a_socket_or_engine_socket_in_a_mount() -> None:
    for name in ("remo-session-shell.sh.j2", "remo-host.sh.j2", "remo-lib.sh.j2"):
        text = render(name, remo_version="1")
        # Every bind spec any script hands the runtime: remo's tools folder
        # read-only and, for a project with the editor marker, the editor's three
        # folders (spec 032 FR-031). Never an engine's or a multiplexer's socket.
        allowed = (
            "target=/opt/remo,readonly",
            "target=/opt/remo-ide/code-server,readonly",
            "target=/opt/remo-ide/run",
            "target=/opt/remo-ide/data",
        )
        mounts = re.findall(r"--mount[^\n]*|type=bind[^\n]*", text)
        for m in mounts:
            if m.rstrip('"') == "--mount":  # the flag's own assignment, not a spec
                continue
            assert any(a in m for a in allowed), (name, m)
            for bad in (".sock", "docker.sock", "podman.sock", "/run/user", "tmux"):
                assert bad not in m, (name, m)


def test_project_menu_runs_the_stop_rule_for_a_project_with_no_terminals_left(tmp_path: Path) -> None:
    """FR-043: the menu, like `sessions list`, stops a container remo started
    once its last terminal has ended and no viewer was there to do it."""
    from tests.unit.test_project_index import _render as _render_template  # noqa: F401

    home = tmp_path / "home"
    install_fake_term(home)
    project = tmp_path / "projects" / "beta"
    (project / ".devcontainer").mkdir(parents=True)
    shims, log = _container_shims(tmp_path, running=True, count="0\n")
    lib = tmp_path / "remo-lib.sh"
    lib.write_text(render("remo-lib.sh.j2"))
    menu = tmp_path / "project-menu"
    menu.write_text(render("project-menu.sh.j2", dev_workspace_dir=str(tmp_path / "projects"), remo_version=""))
    sess = _sess_dir(tmp_path, project)
    sess.mkdir(parents=True)
    (sess / "owner").write_text("cid1 T1\n")
    # Source the menu (it only runs main when executed) and build the options.
    r = subprocess.run(
        [BASH, "-c", f'. "{menu}"; set +e; build_menu_options >/dev/null'],
        capture_output=True,
        text=True,
        env={"PATH": f"{shims}:/usr/bin:/bin", "HOME": str(home)},
        timeout=60,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    assert [c for c in log.read_text().splitlines() if c.startswith("docker stop")]
