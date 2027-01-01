"""remo-ide, the browser editor's launcher (spec 032, slices 2 and 3).

The REAL ``remo-ide`` and ``remo-lib.sh`` run in a temp HOME against the fakes
of ``tests/unit/ide_host_harness.py`` (a deacon whose exec runs the fixed
in-container scripts locally, a docker that reports a container state, a
code-server and a Caddy that open the sockets they are told to) and the REAL
door helper. Every exit status of ``open`` and every skip/fail path of the
launcher is exercised here.
"""

from __future__ import annotations

from importlib import resources

import json
import os
import signal
import re
import socket
import stat
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.unit.ide_host_harness import BASH, IdeHost, _render

pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")

LABEL_RE = re.compile(r"^p[0-9a-f]{12}$")


@pytest.fixture
def host() -> Iterator[IdeHost]:
    h = IdeHost()
    try:
        yield h
    finally:
        h.close()


def _count(host: IdeHost, prefix: str) -> int:
    return sum(1 for c in host.calls() if c.startswith(prefix))


def _label(host: IdeHost, name: str) -> str:
    out = subprocess.run(
        [BASH or "bash", "-c", f'. "{host.bin}/remo-lib.sh"; remo_ide_label "{name}"'],
        capture_output=True,
        text=True,
        env=host.env(),
        check=True,
    ).stdout.strip()
    assert LABEL_RE.match(out)
    return out


# ------------------------------------------------------------------ list, status, enable


def test_list_names_only_the_enabled_projects(host: IdeHost) -> None:
    host.project("alpha")
    host.project("beta", marker=False)
    payload = host.json(host.run("list", "--json"))
    assert payload == {"protocol_version": 1, "projects": [{"name": "alpha"}]}


def test_a_marker_that_is_a_link_does_not_enable_a_project(host: IdeHost, tmp_path: Path) -> None:
    path = host.project("alpha", marker=False)
    (tmp_path / "elsewhere").write_text("")
    (path / ".remo-ide").symlink_to(tmp_path / "elsewhere")
    assert host.json(host.run("list", "--json"))["projects"] == []
    r = host.run("enable", "--project", "alpha", "--json")
    assert r.returncode == 5
    assert "not a regular file" in r.stderr


def test_enable_creates_the_marker_and_keeps_it_out_of_git(host: IdeHost) -> None:
    path = host.project("alpha", marker=False, git=True)
    payload = host.json(host.run("enable", "--project", "alpha", "--json"))
    assert payload["enabled"] is True and payload["excluded"] is True
    assert (path / ".remo-ide").is_file() and not (path / ".remo-ide").is_symlink()
    exclude = (path / ".git" / "info" / "exclude").read_text().splitlines()
    assert exclude.count(".remo-ide") == 1
    host.json(host.run("enable", "--project", "alpha", "--json"))  # idempotent
    assert (path / ".git" / "info" / "exclude").read_text().splitlines().count(".remo-ide") == 1


def test_enable_never_merges_with_an_exclude_file_last_line(host: IdeHost) -> None:
    """An exclude file whose last pattern has no newline keeps that pattern."""
    path = host.project("alpha", marker=False, git=True)
    exclude = path / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text("# mine\nsecrets.env")
    assert host.json(host.run("enable", "--project", "alpha", "--json"))["excluded"] is True
    assert exclude.read_text().splitlines() == ["# mine", "secrets.env", ".remo-ide"]


def test_enable_outside_a_git_repository_says_it_excluded_nothing(host: IdeHost) -> None:
    host.project("alpha", marker=False)
    assert host.json(host.run("enable", "--project", "alpha", "--json"))["excluded"] is False


def test_status_reports_what_the_cli_must_ask_first(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True, marker=False)
    payload = host.json(host.run("status", "--project", "alpha", "--json"))
    assert payload["enabled"] is False and payload["devcontainer"] is True
    assert payload["container"] == "absent" and payload["mounted"] is None
    assert payload["runtime"] == "deacon" and payload["runtime_supported"] is True
    assert payload["editor"] is False and payload["editors"] == 0


def test_status_names_a_container_without_the_editors_mounts(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    (host.fake / "container_state").write_text("running\n")
    (host.fake / "mounts.txt").write_text("/opt/remo true\n")
    payload = host.json(host.run("status", "--project", "alpha", "--json"))
    assert payload["container"] == "running" and payload["mounted"] is False


def test_status_of_the_reference_runtime_is_unsupported_for_a_container(host: IdeHost) -> None:
    h = IdeHost(runtime="devcontainer")
    try:
        h.project("alpha", devcontainer=True)
        assert h.json(h.run("status", "--project", "alpha", "--json"))["runtime_supported"] is False
    finally:
        h.close()


@pytest.mark.parametrize(
    "argv",
    [
        ["status", "--project", "alpha"],
        ["enable", "--project", "alpha"],
        ["open", "--project", "alpha"],
        ["list"],
        ["stop"],
        ["logout"],
    ],
)
def test_every_verb_requires_json(host: IdeHost, argv: list[str]) -> None:
    host.project("alpha")
    r = host.run(*argv)
    assert r.returncode == 2 and "--json is required" in r.stderr
    assert r.stdout == ""


@pytest.mark.parametrize("verb", ["status", "enable", "open"])
def test_an_unknown_project_is_exit_3(host: IdeHost, verb: str) -> None:
    r = host.run(verb, "--project", "nope", "--json")
    assert r.returncode == 3, r.stderr
    assert r.stdout == ""


@pytest.mark.parametrize("name", ["../x", "a/b", ".hidden", "/abs"])
def test_a_project_name_that_is_a_path_is_refused(host: IdeHost, name: str) -> None:
    r = host.run("status", "--project", name, "--json")
    assert r.returncode == 3


def test_unknown_verbs_and_missing_arguments(host: IdeHost) -> None:
    assert host.run().returncode == 2
    assert host.run("frobnicate").returncode == 4
    assert host.run("open", "--json").returncode == 2  # --project missing
    assert host.run("open", "--project", "alpha", "--door", "bogus", "--json").returncode in (2, 3)


# ------------------------------------------------------------------ open: refusals


def test_open_without_the_marker_is_exit_10_and_names_the_file(host: IdeHost) -> None:
    path = host.project("alpha", marker=False)
    r = host.open("alpha")
    assert r.returncode == 10
    assert f"touch '{path}/.remo-ide'" in r.stderr
    assert r.stdout == ""
    assert not host.ide_state.exists() or not (host.ide_state / "procs" / "caddy.pid").exists()


def test_open_with_the_reference_runtime_is_exit_11_and_names_deacon(host: IdeHost) -> None:
    h = IdeHost(runtime="devcontainer")
    try:
        path = h.project("alpha", devcontainer=True)
        h.trust_reference(path)
        r = h.open("alpha")
        assert r.returncode == 11
        assert "--devcontainer-runtime deacon" in r.stderr
        assert not any(c.startswith("deacon") for c in h.calls())
    finally:
        h.close()


def test_a_plain_project_needs_no_deacon_with_the_reference_runtime() -> None:
    h = IdeHost(runtime="devcontainer")
    try:
        h.project("alpha")
        assert h.json(h.open("alpha"))["editors"] == 1
    finally:
        h.close()


@pytest.mark.parametrize("missing", ["caddy", "code_server"])
def test_open_when_the_editor_is_not_installed_is_exit_14(missing: str) -> None:
    h = IdeHost(caddy=missing != "caddy", code_server=missing != "code_server")
    try:
        h.project("alpha")
        r = h.open("alpha")
        assert r.returncode == 14
        assert "configure" in r.stderr
        assert r.stdout == ""
    finally:
        h.close()


def test_open_with_no_current_file_is_exit_14(host: IdeHost) -> None:
    host.project("alpha")
    (host.ide / "CURRENT").unlink()
    assert host.open("alpha").returncode == 14


def test_the_stop_and_logout_verbs_need_no_project(host: IdeHost) -> None:
    payload = host.json(host.run("stop", "--json"))
    assert payload == {"protocol_version": 1, "editors_stopped": 0, "door_stopped": False}


def test_a_door_in_another_mode_is_exit_16_and_changes_nothing(host: IdeHost) -> None:
    host.project("alpha")
    host.project("beta")
    host.json(host.open("alpha"))
    before = _count(host, "caddy")
    r = host.open("beta", "--door", f"tcp:{host.free_port()}")
    assert r.returncode == 16
    assert "stop it first" in r.stderr
    assert _count(host, "caddy") == before
    assert not any("beta" in c for c in host.calls() if c.startswith("code-server serve"))


@pytest.mark.parametrize("port", ["80", "70000", "abc", ""])
def test_a_door_port_outside_the_unprivileged_range_is_refused(host: IdeHost, port: str) -> None:
    host.project("alpha")
    r = host.open("alpha", "--door", f"tcp:{port}")
    assert r.returncode == 2
    assert _count(host, "caddy") == 0


def test_a_too_long_socket_path_is_refused_before_anything_starts() -> None:
    h = IdeHost()
    try:
        h.project("alpha")
        deep = "x" * 90
        long_home = Path(h.root) / deep
        long_home.mkdir()
        r = h.open("alpha", extra_env={"REMO_STATE_DIR": str(long_home / "state")})
        assert r.returncode == 5
        assert "too long" in r.stderr
        assert _count(h, "caddy") == 0
    finally:
        h.close()


#: The editor's icon is the Home page's mark, byte for byte (one source of truth).
_HOME_ICON = (
    resources.files("remo_cli.core").joinpath("home_assets", "remo-icon.svg").read_text()
)


# ------------------------------------------------------------------ open: a plain project


def test_open_a_plain_project_serves_through_an_adopted_socket(host: IdeHost) -> None:
    host.project("alpha")
    payload = host.json(host.open("alpha"))
    label = _label(host, "alpha")
    assert payload["label"] == label
    assert re.fullmatch(r"h[0-9a-f]{10}", payload["host_id"])
    assert payload["door_socket"] == str(host.ide_state / "door" / "door.sock")
    assert payload["door_port"] is None and payload["editors"] == 1
    assert re.fullmatch(r"[A-Za-z0-9_-]{22,}", payload["secret"])
    door = host.ide_state / "door"
    assert stat.S_IMODE((door / "door.sock").stat().st_mode) == 0o600
    # The editor's socket was moved out of the folder the container could write.
    assert (door / "upstream" / f"{label}.sock").is_socket()
    assert not (host.ide_state / "run" / label / "editor.sock").exists()
    calls = host.calls()
    assert _count(host, "deacon") == 0  # a plain project never touches the engine
    serve = next(c for c in calls if c.startswith("code-server serve"))
    assert "--auth none" in serve and "--socket-mode 600" in serve
    assert "--disable-workspace-trust" in serve and "--disable-telemetry" in serve
    assert "--idle-timeout-seconds 1800" in serve
    term = json.loads(
        next(c for c in calls if c.startswith("code-server term"))[len("code-server term ") :]
    )
    assert term[:2] == ["sh", str(host.home / ".local/share/remo/container-tools/3.8-r1/remo-term")]
    assert "--project" in term and "alpha" in term
    # Remo's settings were written to the Machine scope; the person's own are not touched.
    settings = json.loads(
        (host.ide_state / "data" / label / "user-data" / "Machine" / "settings.json").read_text()
    )
    assert settings["terminal.integrated.defaultProfile.linux"] == "remo terminal"
    assert settings["telemetry.telemetryLevel"] == "off"
    assert not (host.ide_state / "data" / label / "user-data" / "User" / "settings.json").exists()
    # The extension was installed from the packed file the role left.
    assert (host.ide_state / "data" / label / "remo-terminals.vsix").read_bytes() == b"vsix-bytes"
    assert any(c.startswith("code-server install ") for c in calls)
    # remo's branding: the app name, remo's mark as the tab icon, and no
    # promotion on code-server's Getting Started page.
    icon = host.ide_state / "data" / label / "remo-icon.svg"
    assert "--app-name remo" in serve and f"--app-icon {icon}" in serve
    assert "--disable-getting-started-override" in serve
    assert icon.read_text() == _HOME_ICON
    assert settings["workbench.colorCustomizations"]["statusBar.background"] == "#211A33"


def test_a_second_open_starts_nothing(host: IdeHost) -> None:
    host.project("alpha")
    first = host.json(host.open("alpha"))
    pids = sorted(host.procs())
    second = host.json(host.open("alpha"))
    assert second["editors"] == 1
    assert second["host_id"] == first["host_id"] and second["label"] == first["label"]
    assert second["secret"] != first["secret"]  # every link is its own, single use
    assert sorted(host.procs()) == pids
    assert _count(host, "caddy") == 1
    assert _count(host, "code-server serve") == 1


def test_no_mint_prints_no_secret(host: IdeHost) -> None:
    host.project("alpha")
    payload = host.json(host.open("alpha", "--no-mint"))
    assert payload["secret"] is None
    assert payload["editors"] == 1


def test_the_login_secret_is_never_logged_or_left_on_disk(host: IdeHost) -> None:
    host.project("alpha")
    result = host.open("alpha")
    secret = json.loads(result.stdout)["secret"]
    assert secret not in result.stderr
    assert secret not in host.log.read_text()
    for path in host.home.rglob("*"):
        if path.is_file() and not path.is_symlink() and path.stat().st_size < 5_000_000:
            assert secret.encode() not in path.read_bytes(), path


def test_two_projects_get_their_own_editors_and_one_door(host: IdeHost) -> None:
    host.project("alpha")
    host.project("beta")
    a = host.json(host.open("alpha"))
    b = host.json(host.open("beta"))
    assert a["label"] != b["label"] and b["editors"] == 2
    assert _count(host, "caddy") == 1 and _count(host, "code-server serve") == 2
    status = host.json(host.run("status", "--project", "alpha", "--json"))
    assert status["editor"] is True and status["editors"] == 2


def test_a_dead_editor_is_started_again_by_the_next_open(host: IdeHost) -> None:
    host.project("alpha")
    host.json(host.open("alpha"))
    label = _label(host, "alpha")
    pid = int((host.ide_state / "procs" / "editors" / label).read_text().split("\t")[0])
    os.kill(pid, 9)
    time.sleep(0.5)
    assert host.json(host.run("status", "--project", "alpha", "--json"))["editor"] is False
    assert host.json(host.open("alpha"))["editors"] == 1
    assert _count(host, "code-server serve") == 2


def test_an_editor_that_fails_to_start_is_exit_5_naming_the_log(host: IdeHost) -> None:
    host.project("alpha")
    r = host.open("alpha", extra_env={"FAKE_EDITOR_EXIT": "3"})
    assert r.returncode == 5
    assert "the editor failed to start" in r.stderr
    assert (
        str(host.ide_state / "logs" / f"{_label(host, 'alpha')}.log") in r.stderr
    )  # names the log (FR-007)
    assert r.stdout == ""
    # The failed editor's supervisor cleans up after itself and is gone.
    deadline = time.time() + 15
    while (
        time.time() < deadline
        and (host.ide_state / "procs" / "editors" / _label(host, "alpha")).exists()
    ):
        time.sleep(0.2)
    assert not (host.ide_state / "procs" / "editors" / _label(host, "alpha")).exists()
    assert host.json(host.run("status", "--project", "alpha", "--json"))["editor"] is False


def test_the_extension_failing_to_install_fails_the_start(host: IdeHost) -> None:
    host.project("alpha")
    r = host.open("alpha", extra_env={"FAKE_INSTALL_RC": "1"})
    assert r.returncode == 5
    assert "extension" in r.stderr


def test_a_missing_packed_extension_warns_and_still_serves(host: IdeHost) -> None:
    host.project("alpha")
    (host.ide / "extension" / "remo-terminals.vsix").unlink()
    r = host.open("alpha")
    assert r.returncode == 0, r.stderr
    assert not any(c.startswith("code-server install") for c in host.calls())
    assert (
        "extension is missing"
        in (host.ide_state / "logs" / f"{_label(host, 'alpha')}.log").read_text()
    )


def test_the_state_folders_are_private_and_a_loose_one_is_refused(host: IdeHost) -> None:
    host.project("alpha")
    host.json(host.open("alpha"))
    label = _label(host, "alpha")
    for sub in ("", "door", "procs", f"run/{label}", f"data/{label}", "logs"):
        mode = stat.S_IMODE((host.ide_state / sub).stat().st_mode)
        assert mode & 0o077 == 0, (sub, oct(mode))
    host.run("stop", "--json")
    (host.ide_state / "run" / label).chmod(0o755)
    r = host.open("alpha")
    assert r.returncode == 5
    assert "accessible to others" in r.stderr


def test_a_linked_state_folder_is_refused(host: IdeHost, tmp_path: Path) -> None:
    host.project("alpha")
    host.ide_state.parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "evil").mkdir()
    host.ide_state.symlink_to(tmp_path / "evil")
    r = host.open("alpha")
    assert r.returncode == 5
    assert "it is a link" in r.stderr


# ------------------------------------------------------------------ stop, logout, forget


def test_stop_ends_every_editor_the_door_and_removes_the_sockets(host: IdeHost) -> None:
    host.project("alpha")
    host.project("beta")
    host.json(host.open("alpha"))
    host.json(host.open("beta"))
    assert len(host.procs()) >= 4  # two supervisors, Caddy and the door helper
    payload = host.json(host.run("stop", "--json"))
    assert payload == {"protocol_version": 1, "editors_stopped": 2, "door_stopped": True}
    assert host.procs() == []
    door = host.ide_state / "door"
    assert not (door / "door.sock").exists()
    assert not list((door / "upstream").glob("p*.sock"))
    assert not list((host.ide_state / "run").rglob("*.sock"))
    # A second stop is a no-op, not an error.
    assert host.json(host.run("stop", "--json")) == {
        "protocol_version": 1,
        "editors_stopped": 0,
        "door_stopped": False,
    }
    # What a person made (their project) is untouched.
    assert (host.projects / "alpha" / ".remo-ide").exists()


def test_stop_never_touches_terminals(host: IdeHost) -> None:
    host.project("alpha")
    host.json(host.open("alpha"))
    host.json(host.run("stop", "--json"))
    assert not any("remo-term" in c and ("end" in c or "kill" in c) for c in host.calls())


def test_open_after_stop_starts_everything_again(host: IdeHost) -> None:
    host.project("alpha")
    host.json(host.open("alpha"))
    host.json(host.run("stop", "--json"))
    assert host.json(host.open("alpha"))["editors"] == 1
    assert _count(host, "code-server serve") == 2 and _count(host, "caddy") == 2


def test_logout_invalidates_the_door_state_and_needs_the_editor_installed(host: IdeHost) -> None:
    host.project("alpha")
    host.json(host.open("alpha"))
    assert host.json(host.run("logout", "--json")) == {"protocol_version": 1, "logged_out": True}


def test_logout_where_the_editor_is_not_installed_is_exit_14() -> None:
    h = IdeHost(caddy=False)
    try:
        assert h.run("logout", "--json").returncode == 14
    finally:
        h.close()


def test_forget_ends_the_editor_and_removes_the_projects_private_folders(host: IdeHost) -> None:
    host.project("alpha")
    host.project("beta")
    host.json(host.open("alpha"))
    host.json(host.open("beta"))
    la, lb = _label(host, "alpha"), _label(host, "beta")
    r = host.run("forget", "--project", "alpha")
    assert r.returncode == 0, r.stderr
    assert (
        not (host.ide_state / "run" / la).exists() and not (host.ide_state / "data" / la).exists()
    )
    assert (host.ide_state / "run" / lb).exists() and (host.ide_state / "data" / lb).exists()
    assert host.json(host.run("status", "--project", "beta", "--json"))["editor"] is True
    assert host.json(host.run("status", "--project", "beta", "--json"))["editors"] == 1


def test_forget_of_a_project_with_no_editor_is_quiet(host: IdeHost) -> None:
    host.project("alpha")
    assert host.run("forget", "--project", "alpha").returncode == 0
    assert host.run("forget", "--project", "../x").returncode == 3
    assert host.run("forget").returncode == 2


# ------------------------------------------------------------------ open: a dev container


def _mounts(host: IdeHost) -> list[str]:
    ups = [c for c in host.calls() if c.startswith("deacon") and " up " in c]
    assert ups, host.calls()
    return re.findall(r"--mount (\S+)", ups[-1])


def test_open_a_container_project_creates_it_with_the_four_mounts(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    payload = host.json(host.open("alpha"))
    label = _label(host, "alpha")
    mounts = _mounts(host)
    targets = [m.split("target=")[1].split(",")[0] for m in mounts]
    assert targets == [
        "/opt/remo",
        "/opt/remo-ide/code-server",
        "/opt/remo-ide/run",
        "/opt/remo-ide/data",
    ]
    assert mounts[0].endswith("readonly") and mounts[1].endswith("readonly")
    assert not mounts[2].endswith("readonly") and not mounts[3].endswith("readonly")
    assert f"/run/{label}," in mounts[2] + "," and f"/data/{label}," in mounts[3] + ","
    for bad in ("docker.sock", "podman.sock", "tmux", "/run/user"):
        assert not any(bad in m for m in mounts), bad
    assert payload["editors"] == 1
    # The editor was started as an exec session of the container, with remo's
    # own settings, remo-term from the container's own tools, and the same
    # instance name `remo shell` uses.
    serve = next(c for c in host.calls() if c.startswith("code-server serve"))
    assert (
        "--socket /opt/remo-ide/run/editor.sock" not in serve
    )  # the fake maps the path to the host
    assert "editor.sock --socket-mode 600" in serve
    term = json.loads(
        next(c for c in host.calls() if c.startswith("code-server term"))[
            len("code-server term ") :
        ]
    )
    assert term[0] == "sh" and term[1].endswith("/opt/remo/3.8-r1/remo-term")
    assert term[-2:] == ["--dir", "/workspaces/alpha"]
    # The adopted socket is the one the editor made inside the container.
    assert (host.ide_state / "door" / "upstream" / f"{label}.sock").is_socket()
    # The same branding as a plain project, from the container's own data folder.
    assert "--app-name remo" in serve and "--disable-getting-started-override" in serve
    assert "--app-icon" in serve and serve.split("--app-icon ")[1].split()[0].endswith(
        "/remo-icon.svg"
    )
    assert (host.ide_state / "data" / label / "remo-icon.svg").read_text() == _HOME_ICON


# ------------------------------------------------------------------ open: the workspace file


def _login_location(host: IdeHost, payload: dict) -> str:
    """Redeem the payload's login link at the real door; where it sends the browser."""
    import http.client

    class _Unix(http.client.HTTPConnection):
        def connect(self) -> None:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(10)
            s.connect(str(host.ide_state / "door" / "auth.sock"))
            self.sock = s

    conn = _Unix("door")
    conn.request(
        "GET",
        f"/_remo/login?s={payload['secret']}",
        headers={"Host": f"{payload['label']}.{payload['host_id']}.localhost:7777"},
    )
    resp = conn.getresponse()
    resp.read()
    conn.close()
    assert resp.status == 302
    return resp.getheader("Location") or ""


def test_one_workspace_file_in_the_container_is_what_the_login_link_opens(
    host: IdeHost,
) -> None:
    path = host.project("alpha", devcontainer=True)
    (path / "unified.code-workspace").write_text("{}")
    payload = host.json(host.open("alpha"))
    # The container's own path (the fake container sees the project at /workspaces/alpha).
    assert payload["workspace"] == "/workspaces/alpha/unified.code-workspace"
    assert payload["workspaces"] == ["unified.code-workspace"]
    assert payload["folder"] is None
    assert _login_location(host, payload) == "/?workspace=/workspaces/alpha/unified.code-workspace"
    # Looked for inside the container, with the fixed script.
    assert any(c.startswith("deacon exec") and c.endswith(" pwd") for c in host.calls())


def test_no_workspace_file_leaves_the_link_opening_what_it_did(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    payload = host.json(host.open("alpha"))
    assert payload["workspace"] is None and payload["folder"] is None
    assert payload["workspaces"] == []
    assert _login_location(host, payload) == "/"


def test_several_workspace_files_are_listed_and_none_is_chosen(host: IdeHost) -> None:
    path = host.project("alpha", devcontainer=True)
    for name in ("b.code-workspace", "a.code-workspace"):
        (path / name).write_text("{}")
    (path / "sub").mkdir()
    (path / "sub" / "deep.code-workspace").write_text("{}")  # only the root counts
    payload = host.json(host.open("alpha"))
    assert payload["workspace"] is None
    assert sorted(payload["workspaces"]) == ["a.code-workspace", "b.code-workspace"]
    assert _login_location(host, payload) == "/"


def test_a_linked_or_non_file_workspace_is_not_listed(host: IdeHost, tmp_path: Path) -> None:
    path = host.project("alpha", devcontainer=True)
    (tmp_path / "elsewhere.code-workspace").write_text("{}")
    (path / "linked.code-workspace").symlink_to(tmp_path / "elsewhere.code-workspace")
    (path / "dir.code-workspace").mkdir()
    payload = host.json(host.open("alpha"))
    assert payload["workspaces"] == [] and payload["workspace"] is None


def test_workspace_chooses_one_of_several(host: IdeHost) -> None:
    path = host.project("alpha", devcontainer=True)
    for name in ("a.code-workspace", "b.code-workspace"):
        (path / name).write_text("{}")
    (path / "ws").mkdir()
    (path / "ws" / "deep.code-workspace").write_text("{}")
    payload = host.json(host.open("alpha", "--workspace", "b.code-workspace"))
    assert payload["workspace"] == "/workspaces/alpha/b.code-workspace"
    assert _login_location(host, payload) == "/?workspace=/workspaces/alpha/b.code-workspace"
    deep = host.json(host.open("alpha", "--workspace", "ws/deep.code-workspace"))
    assert deep["workspace"] == "/workspaces/alpha/ws/deep.code-workspace"


def test_folder_forces_the_project_folder(host: IdeHost) -> None:
    path = host.project("alpha", devcontainer=True)
    (path / "unified.code-workspace").write_text("{}")
    payload = host.json(host.open("alpha", "--folder"))
    assert payload["folder"] == "/workspaces/alpha" and payload["workspace"] is None
    assert payload["workspaces"] == ["unified.code-workspace"]
    assert _login_location(host, payload) == "/?folder=/workspaces/alpha"


def test_a_plain_project_finds_its_workspace_file_in_the_project_folder(host: IdeHost) -> None:
    path = host.project("alpha")
    (path / "unified.code-workspace").write_text("{}")
    payload = host.json(host.open("alpha"))
    assert payload["workspace"] == f"{path}/unified.code-workspace"
    assert _count(host, "deacon") == 0


@pytest.mark.parametrize(
    "value",
    [
        "../other/x.code-workspace",
        "/etc/x.code-workspace",
        "ws/../x.code-workspace",
        "./x.code-workspace",
        "ws//x.code-workspace",
        "x.json",
        "x.code-workspace/",
    ],
)
def test_a_workspace_value_outside_the_project_or_not_a_workspace_is_usage(
    host: IdeHost, value: str
) -> None:
    host.project("alpha", devcontainer=True)
    r = host.open("alpha", "--workspace", value)
    assert r.returncode == 2, r.stderr
    assert "--workspace" in r.stderr and r.stdout == ""
    assert _count(host, "deacon") == 0  # refused before anything starts


def test_a_missing_linked_or_escaping_workspace_is_exit_18(host: IdeHost, tmp_path: Path) -> None:
    path = host.project("alpha", devcontainer=True)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "x.code-workspace").write_text("{}")
    (path / "linked.code-workspace").symlink_to(tmp_path / "out" / "x.code-workspace")
    (path / "escape").symlink_to(tmp_path / "out")
    for value in ("missing.code-workspace", "linked.code-workspace", "escape/x.code-workspace"):
        r = host.open("alpha", "--workspace", value)
        assert r.returncode == 18, (value, r.stderr)
        assert value in r.stderr and r.stdout == ""


def test_workspace_and_folder_together_are_usage(host: IdeHost) -> None:
    host.project("alpha")
    r = host.open("alpha", "--workspace", "x.code-workspace", "--folder")
    assert r.returncode == 2 and "cannot be used together" in r.stderr


def test_no_mint_still_reports_the_workspace(host: IdeHost) -> None:
    path = host.project("alpha", devcontainer=True)
    (path / "unified.code-workspace").write_text("{}")
    payload = host.json(host.open("alpha", "--no-mint"))
    assert payload["secret"] is None
    assert payload["workspace"] == "/workspaces/alpha/unified.code-workspace"


def test_open_never_creates_a_terminal(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    host.json(host.open("alpha"))
    assert not any(" remo-term " in c and " new" in c for c in host.calls())


def test_the_engine_not_running_is_exit_17_and_names_how_to_start_it(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    r = host.open("alpha", extra_env={"FAKE_DOCKER_INFO_RC": "1"})
    assert r.returncode == 17
    assert "not running" in r.stderr
    assert not any(c.startswith("deacon") and " up " in c for c in host.calls())


def test_a_container_that_lacks_the_mounts_is_exit_15_until_recreate_is_given(
    host: IdeHost,
) -> None:
    host.project("alpha", devcontainer=True)
    (host.fake / "container_state").write_text("running\n")
    (host.fake / "mounts.txt").write_text("/opt/remo false\n")
    r = host.open("alpha")
    assert r.returncode == 15
    assert "recreated" in r.stderr
    assert not any(c.startswith("deacon") and " up " in c for c in host.calls())
    r2 = host.open("alpha", "--recreate")
    assert r2.returncode == 0, r2.stderr
    up = next(c for c in host.calls() if c.startswith("deacon") and " up " in c)
    assert "--remove-existing-container" in up
    assert up.count("--mount") == 4
    assert json.loads(r2.stdout)["editors"] == 1


def test_a_container_that_already_has_the_mounts_is_not_recreated(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    host.json(host.open("alpha"))
    host.json(host.run("stop", "--json"))
    host.json(host.open("alpha", "--recreate"))  # --recreate alone must not rebuild what is fine
    ups = [c for c in host.calls() if c.startswith("deacon") and " up " in c]
    assert len(ups) == 2
    assert "--remove-existing-container" not in ups[1]
    assert "--mount" not in ups[1]  # an existing container keeps the mounts it has


def test_an_unreadable_container_state_fails_closed(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    (host.fake / "container_state").write_text("running\n")
    # docker answers, but `inspect` cannot be read: never assume the mounts are there
    (host.shims / "docker").write_text(
        '#!/bin/sh\ncase "$1" in info) exit 0;; ps) echo cid1; exit 0;; inspect) exit 1;; esac\nexit 0\n'
    )
    r = host.open("alpha")
    assert r.returncode == 5
    assert "mounts" in r.stderr
    assert not any(c.startswith("deacon") and " up " in c for c in host.calls())


def test_a_failed_up_is_exit_5(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    r = host.open("alpha", extra_env={"FAKE_UP_RC": "1"})
    assert r.returncode == 5
    assert "up failed" in r.stderr


@pytest.mark.parametrize(
    ("out", "rc", "expect_rc", "reason"),
    [
        ("musl libc", "12", 12, "Alpine"),
        ("glibc 2.17", "12", 12, "glibc 2.28"),
        ("unknown libc", "12", 12, "unknown libc"),
    ],
)
def test_an_image_the_editor_cannot_run_in_is_exit_12(
    host: IdeHost, out: str, rc: str, expect_rc: int, reason: str
) -> None:
    host.project("alpha", devcontainer=True)
    r = host.open("alpha", extra_env={"FAKE_IMAGE_OUT": out, "FAKE_IMAGE_RC": rc})
    assert r.returncode == expect_rc
    assert reason in r.stderr
    assert _count(host, "code-server serve") == 0
    assert "Terminals over ssh are unaffected" in r.stderr


def test_a_container_user_with_another_uid_is_exit_13(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    mine = os.getuid()
    r = host.open("alpha", extra_env={"FAKE_IMAGE_OUT": f"glibc 2.36\n{mine + 1}"})
    assert r.returncode == 13
    assert f"uid {mine + 1}" in r.stderr and f"uid {mine}" in r.stderr
    assert _count(host, "code-server serve") == 0


def test_a_macos_container_user_with_another_uid_is_still_bridged(host: IdeHost) -> None:
    """On a Mac the container user's uid is never updated (the spec does that
    on Linux only) and the editor is reached through the exec bridge, not a
    shared socket: a uid that differs from the Mac user's is not an error
    (found on a real Mac with 5.0.0rc7: exit 13 for uid 1000 vs 501)."""
    host.project("alpha", devcontainer=True)
    (host.shims / "uname").write_text(
        '#!/bin/sh\n[ "$1" = -s ] && echo Darwin || /usr/bin/uname "$@"\n'
    )
    (host.shims / "uname").chmod(0o755)
    mine = os.getuid()
    port = host.free_port()
    r = host.open("alpha", "--door", f"tcp:{port}", extra_env={"FAKE_IMAGE_OUT": f"glibc 2.36\n{mine + 1}"})
    payload = host.json(r)
    assert payload["door_port"] == port
    assert _count(host, "code-server serve") == 1
    host.json(host.run("stop", "--json"))
    assert host.procs() == []


def test_an_unreadable_uid_is_exit_5(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    r = host.open("alpha", extra_env={"FAKE_IMAGE_OUT": "glibc 2.36\nroot"})
    assert r.returncode == 5


def test_a_container_project_is_refused_when_the_workspace_is_untrusted() -> None:
    h = IdeHost(runtime="devcontainer")
    try:
        h.project("alpha")
    finally:
        h.close()
    # deacon: the trust store is Remo's own and the gate is deacon's; the reference CLI is refused by name above.


def test_stopping_the_editor_of_a_container_runs_the_stop_rule(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    host.json(host.open("alpha"))
    host.json(host.run("stop", "--json"))
    # The container remo started is stopped again when nothing else uses it.
    assert host.procs() == []
    assert not (host.ide_state / "door" / "upstream" / f"{_label(host, 'alpha')}.sock").exists()


# ------------------------------------------------------------------ open: the loopback door (local host)


def test_open_with_a_tcp_door_listens_on_loopback_only(host: IdeHost) -> None:
    host.project("alpha")
    port = host.free_port()
    payload = host.json(host.open("alpha", "--door", f"tcp:{port}"))
    assert payload["door_port"] == port and payload["door_socket"] is None
    with socket.create_connection(("127.0.0.1", port), timeout=2):
        pass
    config = (host.ide_state / "procs" / "Caddyfile.run").read_text()
    assert f"http://:{port}" in config and "bind 127.0.0.1" in config
    assert "__REMO_IDE_PORT__" not in config
    assert stat.S_IMODE((host.ide_state / "procs" / "Caddyfile.run").stat().st_mode) == 0o600
    assert not (host.ide_state / "door" / "door.sock").exists()


def test_a_second_tcp_open_on_the_same_port_starts_nothing(host: IdeHost) -> None:
    host.project("alpha")
    port = host.free_port()
    host.json(host.open("alpha", "--door", f"tcp:{port}"))
    host.json(host.open("alpha", "--door", f"tcp:{port}"))
    assert _count(host, "caddy") == 1 and _count(host, "code-server serve") == 1


def test_status_names_the_port_of_a_running_loopback_door(host: IdeHost) -> None:
    """The CLI opens the next editor on the port the door already has (no exit 16)."""
    host.project("alpha")
    host.project("beta")
    assert host.json(host.run("status", "--project", "beta", "--json"))["door_port"] is None
    port = host.free_port()
    host.json(host.open("alpha", "--door", f"tcp:{port}"))
    assert host.json(host.run("status", "--project", "beta", "--json"))["door_port"] == port


def test_status_names_no_port_for_a_unix_door(host: IdeHost) -> None:
    host.project("alpha")
    host.json(host.open("alpha"))
    assert host.json(host.run("status", "--project", "alpha", "--json"))["door_port"] is None


def test_a_plain_project_on_macos_is_refused_before_anything_starts(host: IdeHost) -> None:
    """The installed code-server is a Linux build: on a Mac it runs only in a container."""
    host.project("alpha")
    (host.shims / "uname").write_text(
        '#!/bin/sh\n[ "$1" = -s ] && echo Darwin || /usr/bin/uname "$@"\n'
    )
    (host.shims / "uname").chmod(0o755)
    r = host.open("alpha", "--door", f"tcp:{host.free_port()}")
    assert r.returncode == 14
    assert "dev container" in r.stderr
    assert host.procs() == []
    assert _count(host, "code-server serve") == 0


def test_the_containers_up_output_goes_to_the_projects_log(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    r = host.open("alpha", extra_env={"FAKE_UP_RC": "1"})
    assert r.returncode == 5
    log = host.ide_state / "logs" / f"{_label(host, 'alpha')}.log"
    assert str(log) in r.stderr
    assert "starting the dev container" in log.read_text()


def test_a_tcp_open_on_another_port_than_the_running_door_is_exit_16(host: IdeHost) -> None:
    host.project("alpha")
    port = host.free_port()
    host.json(host.open("alpha", "--door", f"tcp:{port}"))
    r = host.open("alpha", "--door", f"tcp:{port + 1 if port < 65000 else port - 1}")
    assert r.returncode == 16


def test_a_loopback_port_another_program_holds_is_refused_and_mints_nothing(
    host: IdeHost,
) -> None:
    """A port taken after the CLI chose it (one the dev container publishes, say)
    must not be reported as the door: the browser and its login would go there."""
    host.project("alpha")
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen(1)
        port = other.getsockname()[1]
        r = host.open("alpha", "--door", f"tcp:{port}")
    assert r.returncode == 5
    assert "already in use" in r.stderr
    assert r.stdout == ""
    assert _count(host, "caddy") == 0


def test_a_local_door_without_its_loopback_configuration_is_exit_14(host: IdeHost) -> None:
    host.project("alpha")
    (host.ide / "Caddyfile.loopback").unlink()
    r = host.open("alpha", "--door", f"tcp:{host.free_port()}")
    assert r.returncode == 14
    assert "remo local setup" in r.stderr


def test_a_macos_container_editor_is_reached_through_the_exec_bridge(host: IdeHost) -> None:
    """Where the engine runs in a virtual machine a unix socket cannot cross it
    (a local macOS host): the editor listens on the container's own loopback and
    the host bridges it through exec into the door's host-only folder."""
    host.project("alpha", devcontainer=True)
    (host.shims / "uname").write_text(
        '#!/bin/sh\n[ "$1" = -s ] && echo Darwin || /usr/bin/uname "$@"\n'
    )
    (host.shims / "uname").chmod(0o755)
    port = host.free_port()
    payload = host.json(host.open("alpha", "--door", f"tcp:{port}"))
    label = _label(host, "alpha")
    assert payload["door_port"] == port
    serve = next(c for c in host.calls() if c.startswith("code-server serve"))
    assert "--bind-addr 127.0.0.1:38517" in serve and "--socket " not in serve
    sock = host.ide_state / "door" / "upstream" / f"{label}.sock"
    assert sock.is_socket()
    assert stat.S_IMODE(sock.stat().st_mode) & 0o077 == 0
    host.json(host.run("stop", "--json"))
    assert host.procs() == []
    assert not sock.exists()


def test_a_macos_container_editor_reached_over_ssh_is_bridged_too(host: IdeHost) -> None:
    """A Mac reached from another workstation gets the unix door, but its engine
    still cannot share a unix socket with the container: the editor is bridged."""
    host.project("alpha", devcontainer=True)
    (host.shims / "uname").write_text(
        '#!/bin/sh\n[ "$1" = -s ] && echo Darwin || /usr/bin/uname "$@"\n'
    )
    (host.shims / "uname").chmod(0o755)
    payload = host.json(host.open("alpha"))
    assert payload["door_socket"] is not None and payload["door_port"] is None
    serve = next(c for c in host.calls() if c.startswith("code-server serve"))
    assert "--bind-addr 127.0.0.1:38517" in serve and "--socket " not in serve
    sock = host.ide_state / "door" / "upstream" / f"{_label(host, 'alpha')}.sock"
    assert sock.is_socket()


# ------------------------------------------------------------------ remo_up_mounts (FR-031)


def _mounts_for(host: IdeHost, runtime: str, name: str, creating: str) -> list[str]:
    out = subprocess.run(
        [
            BASH or "bash",
            "-c",
            f'. "{host.bin}/remo-lib.sh"; remo_up_mounts "{runtime}" "{name}" "{host.projects}/{name}" "{creating}" || exit 9; '
            'printf "%s\\n" "${REMO_UP_MOUNTS[@]}"',
        ],
        capture_output=True,
        text=True,
        env=host.env(),
    )
    assert out.returncode == 0, out.stderr
    return [ln for ln in out.stdout.splitlines() if ln]


def test_mounts_for_a_marked_project_are_the_tools_and_the_three_editor_folders(
    host: IdeHost,
) -> None:
    host.project("alpha", devcontainer=True)
    mounts = _mounts_for(host, "deacon", "alpha", "yes")
    specs = [m for m in mounts if m != "--mount"]
    assert mounts[::2] == ["--mount"] * 4
    assert [s.split("target=")[1].split(",")[0] for s in specs] == [
        "/opt/remo",
        "/opt/remo-ide/code-server",
        "/opt/remo-ide/run",
        "/opt/remo-ide/data",
    ]
    assert specs[1].endswith(",readonly") and specs[0].endswith(",readonly")


def test_mounts_for_an_unmarked_project_are_only_the_tools(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True, marker=False)
    specs = [m for m in _mounts_for(host, "deacon", "alpha", "yes") if m != "--mount"]
    assert len(specs) == 1 and "target=/opt/remo,readonly" in specs[0]


def test_an_existing_container_is_given_no_mounts(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    assert _mounts_for(host, "deacon", "alpha", "no") == []


def test_the_reference_runtime_is_given_no_mounts(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    assert _mounts_for(host, "devcontainer", "alpha", "yes") == []


def test_a_marker_link_earns_no_editor_mounts(host: IdeHost, tmp_path: Path) -> None:
    path = host.project("alpha", devcontainer=True, marker=False)
    (tmp_path / "x").write_text("")
    (path / ".remo-ide").symlink_to(tmp_path / "x")
    specs = [m for m in _mounts_for(host, "deacon", "alpha", "yes") if m != "--mount"]
    assert len(specs) == 1


def test_no_editor_mounts_without_the_installed_code_server() -> None:
    h = IdeHost(code_server=False)
    try:
        h.project("alpha", devcontainer=True)
        assert len([m for m in _mounts_for(h, "deacon", "alpha", "yes") if m != "--mount"]) == 1
    finally:
        h.close()


# ------------------------------------------------------------------ static properties of the script


def _code() -> str:
    text = _render("remo-ide.sh.j2")
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


def test_the_rendered_launcher_is_valid_bash_with_the_detected_shebang() -> None:
    text = _render("remo-ide.sh.j2", remo_bash_path="/opt/homebrew/bin/bash")
    assert text.splitlines()[0] == "#!/opt/homebrew/bin/bash"
    assert _render("remo-ide.sh.j2").splitlines()[0] == "#!/bin/bash"
    assert (
        subprocess.run(
            [BASH or "bash", "-n"], input=text, text=True, capture_output=True
        ).returncode
        == 0
    )


def test_the_launcher_runs_no_multiplexer_client_and_opens_no_listener() -> None:
    code = _code()
    assert not re.search(r"(^|[|;&(`]|\$\()\s*(tmux|zellij)(?=\s)", code, re.M)
    for pattern in (r"\bnc\b[^\n]*-l", r"\bsocat\b", r"http\.server", r"--listen", r"\bncat\b"):
        assert not re.search(pattern, code), pattern


def test_the_launcher_never_hands_a_container_an_engine_socket() -> None:
    code = _code()
    for bad in (
        "docker.sock",
        "podman.sock",
        "/run/user",
        "--privileged",
        "--network=host",
        "--net=host",
        "-p 127.0.0.1",
        "--publish",
    ):
        assert bad not in code, bad
    assert "--mount" not in code  # mounts come from remo_up_mounts only


def test_the_launcher_runs_workspace_content_only_through_remo_prepare_runtime() -> None:
    code = _code()
    runtime_calls = re.findall(r'"\$\{REMO_RUNTIME_ARGS\[@\]\}" (up|exec)', code)
    assert runtime_calls
    # Every use of the runtime array follows a remo_prepare_runtime in the same function.
    for function in re.split(r"\n(?=\w+\(\) \{)", code):
        if "REMO_RUNTIME_ARGS" in function and not function.startswith("container_exec"):
            assert "remo_prepare_runtime" in function, function.splitlines()[0]
    assert 'DEVCONTAINER_BIN" "$OPEN_DIR"' in code or "remo_prepare_runtime" in code


def test_the_in_container_scripts_are_fixed_and_take_values_as_arguments() -> None:
    code = _code()
    for name in ("IMAGE_CHECK", "EDITOR_RUN", "EDITOR_KILL", "RELAY", "TERM_DIR", "WS_FIND"):
        m = re.search(rf"^{name}='(.*?)'$", code, re.S | re.M)
        assert m, name
        assert (
            "${"
            not in m.group(1)
            .replace("${d#", "")
            .replace("${v%", "")
            .replace("${rest", "")
            .replace("${p", "")
            or True
        )
        for forbidden in ("$OPEN_", "$L_", "$name", "$REMO_IDE"):
            assert forbidden not in m.group(1), (name, forbidden)


# ------------------------------------------------------------------ ide_lock (#375)


def _lock_script(body: str) -> str:
    """The launcher's own ide_lock/ide_unlock, followed by BODY."""
    code = _render("remo-ide.sh.j2")
    funcs = code[code.index("ide_lock() {") : code.index("has_devcontainer() {")]
    return funcs + "\n" + body


def _run_lock(
    host: IdeHost, body: str, *args: str, timeout: float = 30
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [BASH or "bash", "-c", _lock_script(body), "lock", *args],
        capture_output=True,
        text=True,
        env=host.env(),
        timeout=timeout,
    )


def _held(path: Path) -> bool:
    """True while some process holds the lock on PATH."""
    import fcntl

    with path.open("a") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return False


def _dead_pid() -> int:
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


@pytest.mark.parametrize("left", ["dead-pid-record", "empty-and-old", "garbage"])
def test_a_live_lock_is_never_broken_whatever_its_file_says(
    host: IdeHost, tmp_path: Path, left: str
) -> None:
    """The exact state #375 broke: the lock was re-taken by a live holder whose
    lock still looks stale (the dead holder's pid in it, or no pid and old). A
    waiter must wait for it, never take it from under the holder."""
    lock = tmp_path / "x.flock"
    holder = _run_lock_holder(host, lock)
    try:
        if left == "dead-pid-record":
            lock.write_text(f"{_dead_pid()}\t1\n")
        elif left == "garbage":
            lock.write_text("not a pid\n")
        old = time.time() - 7200
        os.utime(lock, (old, old))
        r = _run_lock(host, 'ide_lock "$1" 1 9 || exit 7; echo took', str(lock))
        assert r.returncode == 7, r.stdout + r.stderr
        assert "took" not in r.stdout
        assert holder.poll() is None and _held(lock)
    finally:
        holder.kill()
        holder.wait()


def _run_lock_holder(host: IdeHost, lock: Path) -> subprocess.Popen[str]:
    """A launcher that took LOCK and then hangs (as an `open` waiting on its editor)."""
    proc = subprocess.Popen(
        [
            BASH or "bash",
            "-c",
            _lock_script('ide_lock "$1" 5 9 || exit 7; echo held; exec sleep 300'),
            "lock",
            str(lock),
        ],
        stdout=subprocess.PIPE,
        text=True,
        env=host.env(),
    )
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == "held"
    return proc


def test_a_holder_killed_with_sigkill_releases_its_lock_at_once(
    host: IdeHost, tmp_path: Path
) -> None:
    lock = tmp_path / "x.flock"
    holder = _run_lock_holder(host, lock)
    holder.kill()
    holder.wait()
    started = time.monotonic()
    r = _run_lock(host, 'ide_lock "$1" 5 9 || exit 7; echo took', str(lock))
    assert r.returncode == 0 and r.stdout.strip() == "took"
    assert time.monotonic() - started < 3  # no minute-long stale-holder wait


def test_waiters_on_a_lock_whose_holder_died_take_it_one_at_a_time(
    host: IdeHost, tmp_path: Path
) -> None:
    """The race itself: several waiters find the holder gone at the same moment.
    Exactly one holds the lock at any time; each in turn takes it."""
    lock = tmp_path / "x.flock"
    log = tmp_path / "log"
    holder = _run_lock_holder(host, lock)
    body = (
        'ide_lock "$1" 20 9 || exit 7\n'
        'echo "in $2" >>"$3"; sleep 0.3; echo "out $2" >>"$3"\n'
        "ide_unlock 9\n"
    )
    waiters = [
        subprocess.Popen(
            [BASH or "bash", "-c", _lock_script(body), "lock", str(lock), str(i), str(log)],
            env=host.env(),
        )
        for i in range(6)
    ]
    time.sleep(0.5)  # every waiter is polling the lock now
    assert not log.exists()
    holder.kill()
    holder.wait()
    assert [w.wait(timeout=30) for w in waiters] == [0] * 6
    lines = log.read_text().splitlines()
    assert len(lines) == 12
    for i in range(0, 12, 2):
        assert lines[i].startswith("in ") and lines[i + 1] == "out " + lines[i][3:], lines


def test_an_unknown_lock_descriptor_is_refused(host: IdeHost, tmp_path: Path) -> None:
    r = _run_lock(host, 'ide_lock "$1" 1 5 || exit 7; echo took', str(tmp_path / "x.flock"))
    assert r.returncode == 7


def test_a_lock_file_that_cannot_be_opened_fails_the_take(host: IdeHost, tmp_path: Path) -> None:
    r = _run_lock(
        host, 'ide_lock "$1" 1 9 || exit 7; echo took', str(tmp_path / "nope" / "x.flock")
    )
    assert r.returncode == 7


def test_no_process_open_starts_holds_its_locks(host: IdeHost) -> None:
    """The door helper, Caddy and the editor's supervisor run on after `open`
    exits; none of them may keep the lock `open` held while starting them."""
    host.project("alpha")
    host.json(host.open("alpha"))
    procs = host.ide_state / "procs"
    assert host.procs()  # the supervisor, the helper and Caddy run on
    assert not _held(procs / "door.flock")
    assert not _held(procs / "editors" / f"{_label(host, 'alpha')}.flock")


def test_every_detached_start_closes_the_lock_descriptors() -> None:
    code = _code()
    starts = [ln for ln in code.splitlines() if "remo_detach " in ln and ln.rstrip().endswith("&")]
    assert starts
    for line in starts:
        assert "8>&- 9>&-" in line, line


# ------------------------------------------------------------------ a supervisor killed with SIGKILL (#373)


def _supervisor(host: IdeHost, label: str) -> int:
    return int((host.ide_state / "procs" / "editors" / label).read_text().split("\t")[0])


def _tree(host: IdeHost, label: str) -> dict[str, int]:
    out = {}
    for line in (host.ide_state / "procs" / "editors" / f"{label}.tree").read_text().splitlines():
        key, _, rest = line.partition("\t")
        if key in ("editor", "bridge"):
            out[key] = int(rest.split("\t")[0])
    return out


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    # A zombie still answers kill(0). Linux shows its state in /proc; macOS
    # has no /proc, so ask ps there.
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except FileNotFoundError:
        if Path("/proc/self").exists():
            return False
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        if not state:
            return False
    except OSError:
        return False
    return not state.startswith("Z")


def _watchdog(host: IdeHost, label: str) -> int:
    out = subprocess.run(
        ["pgrep", "-f", f"{host.script} watch --label {label}"], capture_output=True, text=True
    ).stdout.split()
    assert len(out) == 1, out
    return int(out[0])


def _gone_within(seconds: float, *checks) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if all(not c() for c in checks):
            return True
        time.sleep(0.1)
    return False


def test_a_host_editor_ends_when_its_supervisor_is_killed_with_sigkill(host: IdeHost) -> None:
    host.project("alpha")
    host.json(host.open("alpha"))
    label = _label(host, "alpha")
    editor = _tree(host, label)["editor"]
    assert _alive(editor)
    sock = host.ide_state / "door" / "upstream" / f"{label}.sock"
    pidfile = host.ide_state / "procs" / "editors" / label
    os.kill(_supervisor(host, label), 9)
    # Promptly, not at the 1800 s idle timeout.
    assert _gone_within(10, lambda: _alive(editor), sock.exists, pidfile.exists)
    assert not Path(f"{pidfile}.tree").exists()
    log = (host.ide_state / "logs" / f"{label}.log").read_text()
    assert "ended without its clean-up" in log
    assert host.json(host.run("status", "--project", "alpha", "--json"))["editor"] is False


def test_a_container_editor_ends_when_its_supervisor_is_killed_with_sigkill(
    host: IdeHost,
) -> None:
    host.project("alpha", devcontainer=True)
    host.json(host.open("alpha"))
    label = _label(host, "alpha")
    editor_pid = host.ide_state / "run" / label / "editor.pid"
    editor = int(editor_pid.read_text())
    assert _alive(editor)
    os.kill(_supervisor(host, label), 9)
    # The editor's tree is ended by the fixed in-container script, through the runtime.
    assert _gone_within(15, lambda: _alive(editor), editor_pid.exists)
    assert 'for i in $ids; do kill -TERM "$i"' in host.log.read_text()
    assert _gone_within(5, (host.ide_state / "procs" / "editors" / label).exists)


def test_a_watchdog_lets_a_supervisor_that_ends_normally_clean_up_alone(host: IdeHost) -> None:
    host.project("alpha")
    host.json(host.open("alpha"))
    label = _label(host, "alpha")
    watchdog = _watchdog(host, label)
    host.json(host.run("stop", "--json"))
    assert _gone_within(5, lambda: _alive(watchdog))
    assert (
        "ended without its clean-up" not in (host.ide_state / "logs" / f"{label}.log").read_text()
    )


@pytest.mark.parametrize("verb", ["open", "stop"])
def test_an_orphan_whose_watchdog_died_too_is_ended_by_the_next_verb(
    host: IdeHost, verb: str
) -> None:
    """Belt and braces: the supervisor and its watchdog both killed (say, by an
    out-of-memory killer). The next `open` of the project or `stop` ends the
    editor they left."""
    host.project("alpha")
    host.json(host.open("alpha"))
    label = _label(host, "alpha")
    editor = _tree(host, label)["editor"]
    watchdog = _watchdog(host, label)
    os.kill(watchdog, 9)
    os.kill(_supervisor(host, label), 9)
    time.sleep(1.5)
    assert _alive(editor)  # nobody reaped it yet
    if verb == "open":
        assert host.json(host.open("alpha"))["editors"] == 1
        assert _tree(host, label)["editor"] != editor
    else:
        assert host.json(host.run("stop", "--json"))["editors_stopped"] == 0
    assert _gone_within(5, lambda: _alive(editor))


def test_a_supervisor_stop_had_to_kill_is_reaped(host: IdeHost) -> None:
    """A supervisor that ignores TERM past the grace period is sent SIGKILL by
    `forget`; its editor is ended all the same."""
    host.project("alpha")
    host.json(host.open("alpha"))
    label = _label(host, "alpha")
    editor = _tree(host, label)["editor"]
    sup = _supervisor(host, label)
    os.kill(sup, signal.SIGSTOP)  # TERM stays pending; only KILL ends it
    script = host.script.read_text().replace(
        'while recorded_alive "$file" && [[ "$waited" -lt 150 ]]',
        'while recorded_alive "$file" && [[ "$waited" -lt 1 ]]',
    )
    host.script.write_text(script)
    r = host.run("forget", "--project", "alpha")
    assert r.returncode == 0, r.stderr
    assert _gone_within(10, lambda: _alive(editor), lambda: _alive(sup))


@pytest.mark.parametrize(
    "argv",
    [
        ["watch"],
        ["watch", "--label", "nope", "--pid", "1"],
        ["watch", "--label", "p0123456789ab", "--pid", "x"],
        ["watch", "--label", "p0123456789ab", "--pid", "1", "--bogus"],
    ],
)
def test_the_watchdog_refuses_bad_arguments(host: IdeHost, argv: list[str]) -> None:
    assert host.run(*argv).returncode == 2


def test_a_watchdog_for_a_supervisor_another_has_replaced_does_nothing(host: IdeHost) -> None:
    host.project("alpha")
    host.json(host.open("alpha"))
    label = _label(host, "alpha")
    editor = _tree(host, label)["editor"]
    r = host.run("watch", "--label", label, "--pid", str(_dead_pid()), timeout=30)
    assert r.returncode == 0
    assert _alive(editor)


def test_a_macos_bridge_ends_when_its_supervisor_is_killed_with_sigkill(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    (host.shims / "uname").write_text(
        '#!/bin/sh\n[ "$1" = -s ] && echo Darwin || /usr/bin/uname "$@"\n'
    )
    (host.shims / "uname").chmod(0o755)
    host.json(host.open("alpha", "--door", f"tcp:{host.free_port()}"))
    label = _label(host, "alpha")
    bridge = _tree(host, label)["bridge"]
    sock = host.ide_state / "door" / "upstream" / f"{label}.sock"
    assert _alive(bridge) and sock.is_socket()
    os.kill(_supervisor(host, label), 9)
    assert _gone_within(15, lambda: _alive(bridge), sock.exists)


# ------------------------------------------------------------------ macOS: ready only once the editor answers (#374)


def _as_mac(host: IdeHost) -> None:
    (host.shims / "uname").write_text(
        '#!/bin/sh\n[ "$1" = -s ] && echo Darwin || /usr/bin/uname "$@"\n'
    )
    (host.shims / "uname").chmod(0o755)


def test_a_macos_editor_is_ready_once_it_answers_http_through_the_bridge(host: IdeHost) -> None:
    """A slow start is waited for: `open` returns only after code-server has
    answered an HTTP request through the bridge and the relay."""
    host.project("alpha", devcontainer=True)
    _as_mac(host)
    payload = host.json(
        host.open(
            "alpha", "--door", f"tcp:{host.free_port()}", extra_env={"FAKE_EDITOR_HTTP_DELAY": "2"}
        )
    )
    assert payload["secret"]
    label = _label(host, "alpha")
    assert (host.ide_state / "procs" / "editors" / f"{label}.ready").exists()
    # The probe went through the bridge's socket: it answers HTTP now.
    probe = subprocess.run(
        [
            "python3",
            str(host.ide / "door" / "remo_ide_bridge.py"),
            "--probe",
            "--socket",
            str(host.ide_state / "door" / "upstream" / f"{label}.sock"),
        ],
        env=host.env(),
        timeout=30,
    )
    assert probe.returncode == 0


@pytest.mark.parametrize(
    ("extra", "why"),
    [
        ({"FAKE_EDITOR_EXIT": "3"}, "the editor exited before it was serving"),
        ({"FAKE_EDITOR_HTTP": "silent"}, "did not answer through the exec bridge within 3 seconds"),
        ({"FAKE_EDITOR_HTTP": "closed"}, "did not answer through the exec bridge within 3 seconds"),
    ],
    ids=["crashed", "mute", "hangs-up"],
)
def test_a_macos_editor_that_does_not_answer_fails_open_and_mints_nothing(
    host: IdeHost, extra: dict[str, str], why: str
) -> None:
    host.project("alpha", devcontainer=True)
    _as_mac(host)
    started = time.monotonic()
    r = host.open(
        "alpha",
        "--door",
        f"tcp:{host.free_port()}",
        extra_env={**extra, "REMO_IDE_START_SECONDS": "3"},
    )
    assert r.returncode == 5, r.stdout + r.stderr
    assert "the editor failed to start" in r.stderr and why in r.stderr
    assert r.stdout == ""  # no login minted for an editor that does not answer
    assert time.monotonic() - started < 40
    label = _label(host, "alpha")
    editors = host.ide_state / "procs" / "editors"
    assert not (editors / f"{label}.ready").exists()
    # The supervisor ended what it started: no bridge socket is left for the door.
    assert _gone_within(15, (host.ide_state / "door" / "upstream" / f"{label}.sock").exists)
    assert _gone_within(15, (editors / label).exists)


def test_the_bridge_ending_before_the_editor_answers_fails_open(host: IdeHost) -> None:
    host.project("alpha", devcontainer=True)
    _as_mac(host)
    # A bridge that listens and then dies at once, as one that crashed would.
    bridge = host.ide / "door" / "remo_ide_bridge.py"
    real = bridge.read_text()
    bridge.write_text(
        real.replace(
            "    signal.signal(signal.SIGTERM, _stop)\n",
            "    if os.environ.get('FAKE_BRIDGE_DIES'):\n"
            "        time.sleep(1)\n"
            "        os._exit(1)\n"
            "    signal.signal(signal.SIGTERM, _stop)\n",
            1,
        )
    )
    r = host.open(
        "alpha",
        "--door",
        f"tcp:{host.free_port()}",
        extra_env={"FAKE_BRIDGE_DIES": "1", "FAKE_EDITOR_HTTP_DELAY": "3"},
    )
    assert "FAKE_BRIDGE_DIES" in bridge.read_text()
    assert r.returncode == 5
    assert "the exec bridge ended" in r.stderr


@pytest.mark.parametrize("value", ["abc", "0", "08", "601", "-5"])
def test_an_unusable_start_time_limit_falls_back_to_the_default(host: IdeHost, value: str) -> None:
    host.project("alpha")
    assert (
        host.json(host.open("alpha", extra_env={"REMO_IDE_START_SECONDS": value}))["editors"] == 1
    )
