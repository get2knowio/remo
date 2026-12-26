"""remo-term, the one interface to a project's terminals (spec 033, FR-020).

Contract: specs/033-tmux-terminals/contracts/remo-term.md. The rendered script
runs under every POSIX shell present (dash, bash, sh and busybox ash when
installed) against a real tmux (3.4 or later) on a private socket folder under
/tmp; a viewer is a real tmux client on a pseudo-terminal of the test's own.
The login shell is a fake whose ``.profile`` records the terminal's
environment. Nothing here touches tmux's default socket, a remo session, a
container engine or a real project.
"""

from __future__ import annotations

import hashlib
import os
import re
import signal
import shutil
import stat
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.unit.tmux_harness import (
    PtyClient,
    clean_env,
    make_tools,
    render_template,
    require_tmux,
    short_dir,
    wait_for,
)

LIST_LINE = re.compile(r"^[0-9]+( [A-Za-z0-9._-]{0,32})?$")

SHELLS = [s for s in ("sh", "dash", "bash") if shutil.which(s)]
if shutil.which("busybox"):
    SHELLS.append("busybox sh")


class Term:
    """A project's remo-term, in a private tools folder and socket folder."""

    def __init__(
        self,
        root: Path,
        *,
        project: str = "demo",
        shell: str = "sh",
        tmux: str | None = None,
        login: Path | None = None,
    ) -> None:
        self.tmux = require_tmux()
        self.root = root
        self.project = project
        self.shell = shell.split()
        self.tools = make_tools(root, tmux=tmux)
        self.sockdir = root / "sock"
        self.sockdir.mkdir(mode=0o700, exist_ok=True)
        self.workdir = root / "work"
        self.workdir.mkdir(exist_ok=True)
        self.out = root / "out"
        self.out.mkdir(exist_ok=True)
        home = root / "home"
        home.mkdir(exist_ok=True)
        (home / ".profile").write_text(
            'env > "$REMO_TEST_OUT/env.$REMO_TERMINAL" && '
            'pwd > "$REMO_TEST_OUT/pwd.$REMO_TERMINAL" && '
            ': > "$REMO_TEST_OUT/ready.$REMO_TERMINAL"\n',
            encoding="utf-8",
        )
        # The login shell is a real binary, not a symlink to it, and not /bin/sh:
        # tmux reports a pane's program by the executable's own name on some
        # platforms (macOS) and by the name it was started under on others
        # (Linux), and /bin/sh is "bash" there. Only an unaliased path gives one
        # answer on both. remo-term compares that name with $SHELL's basename
        # (busy, Ctrl-] x), so the test must too.
        # (A test about a shell tmux names otherwise passes its own ``login``
        # and does not use wait_shell.)
        if login is None:
            login = Path(os.path.realpath(shutil.which("bash") or shutil.which("sh") or "/bin/sh"))
        self.shell_name = login.name
        self.env = clean_env(
            {"HOME": str(home), "SHELL": str(login), "REMO_TEST_OUT": str(self.out), "ENV": "", "BASH_ENV": ""}
        )

    @property
    def base(self) -> list[str]:
        return [
            *self.shell,
            str(self.tools / "remo-term"),
            "--project",
            self.project,
            "--dir",
            str(self.workdir),
            "--socket-dir",
            str(self.sockdir),
        ]

    def run(self, *args: str, extra: list[str] | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        argv = [*self.base, *(extra or []), *args]
        return subprocess.run(argv, capture_output=True, text=True, timeout=30, env=env or self.env, check=False)

    def viewer(self, *args: str, extra: list[str] | None = None) -> PtyClient:
        return PtyClient([*self.base, *(extra or []), *args], env=self.env)

    def lines(self, verb: str = "list") -> list[str]:
        r = self.run(verb)
        assert r.returncode == 0, r.stderr
        return r.stdout.splitlines()

    def sock(self) -> Path:
        socks = list(self.sockdir.glob("*.sock"))
        assert len(socks) == 1, socks
        return socks[0]

    def tmuxcmd(self, *args: str) -> str:
        r = subprocess.run(
            [self.tmux, "-S", str(self.sock()), *args], capture_output=True, text=True, timeout=15, check=False
        )
        return r.stdout

    def wait_shell(self, n: int) -> None:
        """Wait until terminal n's foreground program is the login shell."""
        seen: list[str] = []

        def at_the_shell() -> bool:
            seen.append(self.tmuxcmd("display-message", "-p", "-t", f"=remo:{n}", "#{pane_current_command}").strip())
            return seen[-1] == self.shell_name

        wait_for(at_the_shell, what=lambda: f"terminal {n}'s shell ({self.shell_name!r}; last saw {seen[-1:]!r})")

    def kill(self) -> None:
        for sock in self.sockdir.glob("*.sock"):
            subprocess.run([self.tmux, "-S", str(sock), "kill-server"], capture_output=True, check=False)


@pytest.fixture
def term() -> Iterator[Term]:
    with short_dir() as root:
        t = Term(root)
        try:
            yield t
        finally:
            t.kill()


@pytest.fixture(params=SHELLS)
def term_in_each_shell(request: pytest.FixtureRequest) -> Iterator[Term]:
    with short_dir() as root:
        t = Term(root, shell=request.param)
        try:
            yield t
        finally:
            t.kill()


def test_rendered_script_is_posix_shellcheck_clean(tmp_path: Path) -> None:
    exe = shutil.which("shellcheck")
    if exe is None:
        pytest.fail("shellcheck is required by this test and is not installed")
    script = tmp_path / "remo-term"
    script.write_text(render_template("remo-term.sh.j2"), encoding="utf-8")
    r = subprocess.run([exe, "-s", "sh", str(script)], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert script.read_text().startswith("#!/bin/sh\n")


# --------------------------------------------------------------- every verb


def test_no_server_lists_nothing_counts_zero_and_is_idle(term_in_each_shell: Term) -> None:
    t = term_in_each_shell
    r = t.run("list")
    assert (r.returncode, r.stdout) == (0, "")
    assert t.run("count").stdout.strip() == "0"
    assert t.run("idle").returncode == 0


def test_new_creates_terminals_and_returns_the_lowest_free_number(term_in_each_shell: Term) -> None:
    t = term_in_each_shell
    assert t.run("new").stdout.strip() == "1"
    assert t.run("new").stdout.strip() == "2"
    assert t.run("new").stdout.strip() == "3"
    assert t.run("end", "2").returncode == 0
    assert t.lines() == ["1", "3"]
    assert t.run("new").stdout.strip() == "2"
    assert t.lines() == ["1", "2", "3"]
    assert t.run("count").stdout.strip() == "3"
    assert t.run("idle").returncode == 1


def test_list_lines_match_the_contract_and_names_are_filtered(term: Term) -> None:
    term.run("new")
    term.run("new")
    assert term.run("name", "1", "build; rm -rf /$(x)").returncode == 0
    assert term.run("name", "2", "x" * 40).returncode == 0
    lines = term.lines()
    assert all(LIST_LINE.match(line) for line in lines), lines
    assert lines[0] == "1 buildrm-rfx"
    assert lines[1] == "2 " + "x" * 32
    assert term.run("name", "1", "").returncode == 0
    assert term.lines()[0] == "1"


def test_cap_of_32_terminals(term: Term) -> None:
    for expected in range(1, 33):
        assert term.run("new").stdout.strip() == str(expected)
    r = term.run("new")
    assert r.returncode == 5
    assert r.stdout == ""
    assert term.run("count").stdout.strip() == "32"
    r = term.run("view", "--new")
    assert r.returncode == 5


def test_busy_and_idle_both_outcomes(term: Term) -> None:
    assert term.run("new").stdout.strip() == "1"
    term.wait_shell(1)
    assert term.run("busy", "1").returncode == 1  # at a prompt: not busy
    assert term.run("new", "--", "sleep 100").stdout.strip() == "2"
    wait_for(lambda: term.run("busy", "2").returncode == 0, what="terminal 2 to run its command")
    assert term.run("idle").returncode == 1
    assert term.run("end", "1").returncode == 0
    assert term.run("end", "2").returncode == 0
    wait_for(lambda: term.run("idle").returncode == 0, what="the server to go away with its last terminal")
    assert term.lines() == []


def test_busy_print_names_the_foreground_program_only_when_busy(term: Term) -> None:
    """Spec 032 FR-044: the editor asks "End terminal N (PROGRAM) everywhere?".
    ``busy N --print`` writes the program's name (filtered like a terminal
    name) only when the answer is "busy"; at a prompt it prints nothing and
    exits 1; a bad option is a usage error; an unknown terminal is 4."""
    assert term.run("new").stdout.strip() == "1"
    term.wait_shell(1)
    idle = term.run("busy", "1", "--print")
    assert idle.returncode == 1 and idle.stdout == ""
    assert term.run("new", "--", "sleep 100").stdout.strip() == "2"
    wait_for(lambda: term.run("busy", "2").returncode == 0, what="terminal 2 to run its command")
    busy = term.run("busy", "2", "--print")
    assert busy.returncode == 0
    assert busy.stdout.splitlines() == ["sleep"]
    assert re.fullmatch(r"[A-Za-z0-9._-]{1,32}\n", busy.stdout)
    assert term.run("busy", "2", "--name").returncode == 2
    assert term.run("busy", "9", "--print").returncode == 4
    assert term.run("end", "1").returncode == 0
    assert term.run("end", "2").returncode == 0


def _bash() -> Path:
    found = shutil.which("bash")
    if not found:
        pytest.skip("bash is not installed")
    return Path(os.path.realpath(found))


def _aliased_login(root: Path, how: str) -> Path:
    """A login shell named ``sh`` that is really bash, the way macOS's /bin/sh is.

    ``link``: a symlink named ``sh`` to bash. tmux names it ``bash`` on macOS
    (the executable's own name) and ``sh`` on Linux (the name it was started
    under). ``wrapper``: a program named ``sh`` that execs bash, as macOS's
    /bin/sh does; tmux names that ``bash`` everywhere."""
    folder = root / "aliased"
    folder.mkdir(exist_ok=True)
    login = folder / "sh"
    if how == "link":
        login.symlink_to(_bash())
    else:
        login.write_text(f'#!/bin/sh\nexec {_bash()} "$@"\n', encoding="utf-8")
        login.chmod(0o755)
    return login


@pytest.mark.parametrize("how", ["link", "wrapper"])
def test_a_shell_tmux_names_differently_from_shell_reads_idle_at_its_prompt(how: str) -> None:
    """#316: busy (and Ctrl-] x) compared the foreground program with $SHELL's
    basename, so a terminal whose shell tmux names otherwise (macOS's /bin/sh
    is "bash") always read busy. remo-term records the name tmux shows for the
    shell once it has started, as the pane's @remo_shell, and compares with
    that; a command started at the prompt still reads busy."""
    with short_dir() as root:
        login = _aliased_login(root, how)
        t = Term(root, login=login)
        try:
            assert t.run("new").stdout.strip() == "1"
            wait_for(lambda: t.run("busy", "1").returncode == 1, what="terminal 1 to read idle at its prompt")
            assert t.run("busy", "1", "--print").stdout == ""
            record: list[str] = []

            def recorded() -> bool:
                record.append(t.tmuxcmd("show-options", "-pqv", "-t", "=remo:1", "@remo_shell").strip())
                return record[-1] != ""

            wait_for(recorded, what="the terminal's own record of its shell's name")
            shown = t.tmuxcmd("display-message", "-p", "-t", "=remo:1", "#{pane_current_command}").strip()
            assert record[-1] == shown
            # The wrapper is bash to tmux everywhere; the link is "sh" on Linux, "bash" on macOS.
            assert (shown == _bash().name) if how == "wrapper" else (shown in {"sh", _bash().name})
            # The server-wide fallback is still $SHELL's basename.
            assert t.tmuxcmd("show-options", "-gqv", "@remo_shell").strip() == "sh"
            assert t.run("busy", "1").returncode == 1
            t.tmuxcmd("send-keys", "-t", "=remo:1", "sleep 100", "Enter")
            wait_for(lambda: t.run("busy", "1").returncode == 0, what="terminal 1 to run sleep")
            assert t.run("busy", "1", "--print").stdout.splitlines() == ["sleep"]
        finally:
            t.kill()


def test_a_terminal_without_its_own_shell_record_falls_back_to_shell_basename(term: Term) -> None:
    """A terminal made by an older remo-term has no pane @remo_shell: busy uses
    the server-wide one ($SHELL's basename), as before."""
    assert term.run("new").stdout.strip() == "1"
    term.wait_shell(1)
    wait_for(
        lambda: term.tmuxcmd("show-options", "-pqv", "-t", "=remo:1", "@remo_shell").strip() != "",
        what="the terminal's own record",
    )
    term.tmuxcmd("set-option", "-pu", "-t", "=remo:1", "@remo_shell")
    assert term.tmuxcmd("show-options", "-pqv", "-t", "=remo:1", "@remo_shell").strip() == ""
    assert term.run("busy", "1").returncode == 1  # the basename matches: idle
    term.tmuxcmd("set-option", "-g", "@remo_shell", "not-this-shell")
    assert term.run("busy", "1").returncode == 0  # the fallback is what decides
    term.tmuxcmd("set-option", "-gu", "@remo_shell")
    assert term.run("busy", "1").returncode == 1  # no option at all: $SHELL


def test_idle_is_yes_only_when_the_server_is_certainly_gone(term: Term) -> None:
    """FR-040: only "no terminal exists" may stop a container. A socket nobody
    listens on is no server (0); a socket that cannot be reached for any other
    reason (here: permission denied) is unknown, so "keep running" (non-zero)."""
    import socket as socketlib

    digest = hashlib.sha256(str(term.workdir).encode()).hexdigest()[:8]
    sock = term.sockdir / f"demo-{digest}.sock"
    listener = socketlib.socket(socketlib.AF_UNIX)
    try:
        listener.bind(str(sock))  # bound, never listening: "no server running"
        assert term.run("idle").returncode == 0
        assert term.lines("count") == ["0"]
        sock.chmod(0)  # "error connecting ... (Permission denied)"
        r = term.run("idle")
        assert r.returncode not in (0, 1), r.stderr
        count = term.run("count")
        assert count.returncode == 7 and not count.stdout
    finally:
        listener.close()
        sock.unlink(missing_ok=True)


def test_idle_counts_a_terminal_held_only_by_a_viewer_session(term: Term) -> None:
    """A terminal is a terminal whichever session holds it: with the base
    session gone, a viewer's grouped session still holds the windows."""
    assert term.run("new", "--", "sleep 100").returncode == 0
    term.tmuxcmd("new-session", "-d", "-t", "=remo", "-s", "v-00000001")
    assert term.lines("count") == ["1"]  # one shared window in two sessions
    term.tmuxcmd("kill-session", "-t", "=remo")
    assert term.tmuxcmd("list-windows", "-a", "-F", "#{window_index}").split() == ["1"]
    assert term.lines("count") == ["1"]
    assert term.run("idle").returncode == 1


@pytest.mark.parametrize("verb", [["end", "9"], ["attach", "9"], ["busy", "9"], ["name", "9", "x"]])
def test_unknown_terminal_is_status_4(term: Term, verb: list[str]) -> None:
    assert term.run(verb[0], *verb[1:]).returncode == 4
    term.run("new")
    assert term.run(verb[0], *verb[1:]).returncode == 4


def test_view_terminal_unknown_lists_existing_on_stderr_and_exits_4(term: Term) -> None:
    term.run("new")
    r = term.run("view", "--terminal", "7")
    assert r.returncode == 4
    assert r.stdout == ""
    assert "1" in r.stderr.splitlines()[-1]


@pytest.mark.parametrize("project", ["", "../x", "a/b", ".hidden", "x" * 256, "a\nb", "a\tb"])
def test_invalid_project_is_a_usage_error(term: Term, project: str) -> None:
    t = Term(term.root, project="demo")
    r = subprocess.run(
        [*t.shell, str(t.tools / "remo-term"), "--project", project, "--dir", str(t.workdir), "list"],
        capture_output=True,
        text=True,
        env=t.env,
        check=False,
    )
    assert r.returncode == 2


@pytest.mark.parametrize("project", ["a b", "a;b", "$(id)", "it's", "x" * 65, "#{session_name}#(id)"])
def test_any_index_project_name_gets_terminals_and_is_never_run(term: Term, project: str) -> None:
    """remo's project index accepts names with spaces, quotes and `$` (spec 029):
    such a project still gets terminals, its name reaches the terminal as is,
    and nothing in it is ever run as a command or a tmux format."""
    t = Term(term.root, project=project)
    try:
        r = t.run("new")
        assert r.returncode == 0, r.stderr
        # `env > file` creates the file before it writes it: wait for the content.
        wait_for(
            lambda: (t.out / "env.1").exists() and "REMO_PROJECT=" in (t.out / "env.1").read_text(),
            what="terminal 1's environment",
        )
        env = (t.out / "env.1").read_text()
        assert f"REMO_PROJECT={project}\n" in env
        assert t.lines("count") == ["1"]
        assert not list(t.root.rglob("PWNED*"))
    finally:
        t.kill()


def test_a_folder_named_like_a_tmux_format_is_not_run(term: Term) -> None:
    """tmux expands a start directory (-c) as a format: a folder named with
    `#(...)` must reach the terminal as a path, never run."""
    folder = term.root / "w#(touch $HOME.PWNED)#{session_name}"
    folder.mkdir()
    t = Term(term.root)
    t.workdir = folder
    try:
        assert t.run("new").returncode == 0
        wait_for(lambda: (t.out / "pwd.1").exists(), what="terminal 1's folder")
        time.sleep(0.5)
        assert (t.out / "pwd.1").read_text().strip() == str(folder)
        assert not (term.root / "home.PWNED").exists()
    finally:
        t.kill()


def test_other_usage_errors(term: Term) -> None:
    assert term.run("frobnicate").returncode == 2
    assert term.run("new", "--bogus").returncode == 2
    assert term.run("end").returncode == 2
    assert term.run("list", extra=["--mouse", "sideways"]).returncode == 2
    assert term.run("list", extra=["--dir", "relative/path"]).returncode == 2


# -------------------------------------------------------------- sockets (R12)


def test_socket_folder_with_group_or_other_access_is_refused(term: Term) -> None:
    term.sockdir.chmod(0o755)
    for verb in (["list"], ["new"], ["idle"], ["count"]):
        assert term.run(*verb).returncode == 6, verb
    assert not list(term.sockdir.glob("*.sock"))
    term.sockdir.chmod(0o700)
    assert term.run("new").returncode == 0


def test_socket_folder_owned_by_someone_else_is_refused(term: Term) -> None:
    other = Path("/usr")  # root-owned on every system the tests run on
    assert other.stat().st_uid != os.getuid()
    r = term.run("new", extra=["--socket-dir", str(other)])
    assert r.returncode == 6
    assert not list(other.glob("*.sock"))


def test_socket_folder_that_is_a_link_is_refused(term: Term) -> None:
    link = term.root / "link"
    link.symlink_to(term.sockdir)
    assert term.run("new", extra=["--socket-dir", str(link)]).returncode == 6


def test_a_socket_folder_is_created_private_when_missing(term: Term) -> None:
    fresh = term.root / "fresh"
    r = term.run("new", extra=["--socket-dir", str(fresh)])
    assert r.returncode == 0
    assert stat.S_IMODE(fresh.stat().st_mode) == 0o700


def test_session_key_is_name_dash_eight_hex_of_the_folder_digest(term: Term) -> None:
    term.run("new")
    digest = hashlib.sha256(str(term.workdir).encode()).hexdigest()[:8]
    assert term.sock().name == f"demo-{digest}.sock"
    assert (term.sockdir / f"demo-{digest}.tmux").exists()


def test_session_key_filters_and_truncates_the_name() -> None:
    with short_dir() as root:
        t = Term(root, project="a.b_c-" + "z" * 58)  # 64 characters, all allowed
        try:
            assert t.run("new").returncode == 0
            name = t.sock().name
            assert len(name) <= 64 + len(".sock")
            assert name.startswith("a.b_c-zzz")
            digest = hashlib.sha256(str(t.workdir).encode()).hexdigest()[:8]
            assert name.endswith(f"-{digest}.sock")
        finally:
            t.kill()


def test_two_folders_with_one_project_name_get_two_sessions() -> None:
    with short_dir() as root:
        a = Term(root / "a" if (root / "a").mkdir() is None else root)
        b = Term(root / "b" if (root / "b").mkdir() is None else root)
        try:
            a.run("new")
            b.run("new")
            assert a.sock() != b.sock()
        finally:
            a.kill()
            b.kill()


def test_a_long_socket_path_falls_back_to_a_short_private_folder_and_says_so() -> None:
    with short_dir() as root:
        deep = root / ("d" * 90) / "state"
        deep.mkdir(parents=True, mode=0o700)
        project = f"longpath{os.getpid()}"
        t = Term(root, project=project)
        fallback = Path(f"/tmp/remo-tmux-{os.getuid()}")
        existed = fallback.exists()
        try:
            r = t.run("new", extra=["--socket-dir", str(deep)])
            assert r.returncode == 0, r.stderr
            assert str(fallback) in r.stderr
            assert not list(deep.glob("*.sock"))
            socks = list(fallback.glob(f"{project}-*.sock"))
            assert len(socks) == 1
            assert stat.S_IMODE(fallback.stat().st_mode) == 0o700
        finally:
            for sock in fallback.glob(f"{project}-*.sock"):
                subprocess.run([t.tmux, "-S", str(sock), "kill-server"], capture_output=True, check=False)
            for leftover in fallback.glob(f"{project}-*"):
                leftover.unlink(missing_ok=True)
            if not existed and fallback.exists() and not any(fallback.iterdir()):
                fallback.rmdir()


# ----------------------------------------------------------- tmux versions


def _shim_tmux(root: Path, version_line: str, name: str = "tmux-shim") -> Path:
    shim = root / name
    shim.write_text(f"#!/bin/sh\n[ \"$1\" = -V ] && {{ echo '{version_line}'; exit 0; }}\nexit 99\n", encoding="utf-8")
    shim.chmod(0o755)
    return shim


@pytest.mark.parametrize("version_line", ["tmux 3.3a", "tmux 2.9", "tmux 3.0", "tmux"])
def test_tmux_older_than_3_4_is_status_3(term: Term, version_line: str) -> None:
    shim = _shim_tmux(term.root, version_line)
    for verb in (["new"], ["view"], ["view", "--new"]):
        r = term.run(*verb, extra=["--tmux", str(shim)])
        assert r.returncode == 3, (verb, r.stderr)
    assert not list(term.sockdir.glob("*.sock"))


def test_missing_tmux_is_status_3(term: Term) -> None:
    assert term.run("new", extra=["--tmux", str(term.root / "nowhere")]).returncode == 3


@pytest.mark.parametrize("version_line", ["tmux 3.4", "tmux 3.8", "tmux 4.0", "tmux next-3.5"])
def test_tmux_3_4_or_later_is_accepted_by_the_version_check(term: Term, version_line: str) -> None:
    shim = term.root / "tmux-shim"
    shim.write_text(
        f"#!/bin/sh\n[ \"$1\" = -V ] && {{ echo '{version_line}'; exit 0; }}\nexec {term.tmux} \"$@\"\n",
        encoding="utf-8",
    )
    shim.chmod(0o755)
    assert term.run("new", extra=["--tmux", str(shim)]).returncode == 0


def test_record_is_written_before_the_server_starts_and_names_the_binary(term: Term) -> None:
    witness = term.root / "witness"
    shim = term.root / "tmux-recorder"
    shim.write_text(
        "#!/bin/sh\n"
        'case "$*" in *new-session*)\n'
        f'  ls "{term.sockdir}"/*.tmux >"{witness}" 2>&1 ;;\n'
        "esac\n"
        f'exec {term.tmux} "$@"\n',
        encoding="utf-8",
    )
    shim.chmod(0o755)
    assert term.run("new", extra=["--tmux", str(shim)]).returncode == 0
    assert witness.read_text().strip().endswith(".tmux")
    record = next(term.sockdir.glob("*.tmux"))
    assert record.read_text().strip() == str(shim)


def test_an_existing_server_is_reached_with_the_binary_in_its_record(term: Term) -> None:
    old = term.root / "tmux-old"
    old.symlink_to(term.tmux)
    assert term.run("new", extra=["--tmux", str(old)]).returncode == 0
    # A later call names another (even missing) tmux: the record wins (FR-063).
    r = term.run("list", extra=["--tmux", str(term.root / "does-not-exist")])
    assert (r.returncode, r.stdout.strip()) == (0, "1")
    r = term.run("new", extra=["--tmux", str(_shim_tmux(term.root, "tmux 3.3a"))])
    assert (r.returncode, r.stdout.strip()) == (0, "2")


def test_every_tmux_call_names_remo_socket_and_config(term: Term) -> None:
    log = term.root / "calls.log"
    shim = term.root / "tmux-logger"
    shim.write_text(f'#!/bin/sh\nprintf \'%s\\n\' "$*" >>"{log}"\nexec {term.tmux} "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    term.run("new", extra=["--tmux", str(shim)])
    term.run("list")
    term.run("count")
    term.run("idle")
    term.run("busy", "1")
    calls = [c for c in log.read_text().splitlines() if not c.startswith("-V")]
    assert calls
    for call in calls:
        assert call.startswith(f"-u -S {term.sock()} -f {term.tools}/tmux.conf "), call


def test_a_viewer_without_a_utf8_locale_still_gets_utf8(term: Term) -> None:
    """A runtime's exec into a Dev Container passes no LANG or LC_*.

    tmux then assumes the terminal cannot show UTF-8 and draws every
    non-ASCII character as "_" unless it is run with -u (seen on a Mac:
    Claude Code's markers all came out as "_").
    """
    for name in ("LANG", "LC_ALL", "LC_CTYPE"):
        term.env.pop(name, None)
    viewer = term.viewer("view", "--exec", "printf '\\342\\217\\272 utf8-ok\\n'; sleep 30")
    try:
        wait_for(lambda: b"utf8-ok" in bytes(viewer.output), what="the terminal's output")
        out = bytes(viewer.output)
        assert "\u23fa utf8-ok".encode() in out, out[-400:]
        assert b"_ utf8-ok" not in out
    finally:
        viewer.close()


# ------------------------------------------------- terminals, views, groups


def test_view_creates_terminal_1_with_the_terminal_environment_and_it_outlives_the_viewer(term: Term) -> None:
    viewer = term.viewer("view")
    try:
        wait_for(lambda: (term.out / "ready.1").exists(), what="terminal 1's fixture files to finish")
        env = dict(line.split("=", 1) for line in (term.out / "env.1").read_text().splitlines() if "=" in line)
        assert env["REMO_TERMINAL"] == "1"
        assert env["REMO_PROJECT"] == "demo"
        assert "REMO_INSTANCE" in env and env["REMO_INSTANCE"]
        assert "TMUX" not in env and "TMUX_PANE" not in env
        assert (term.out / "pwd.1").read_text().strip() == str(term.workdir)
        assert term.lines() == ["1"]
        viewer.send(b"\x1dd")  # Ctrl-] d
        assert viewer.wait_exit() == 0
    finally:
        viewer.close()
    # Detaching ended no terminal (FR-002), and a second view sees it.
    assert term.lines() == ["1"]
    second = term.viewer("view")
    try:
        wait_for(lambda: b"\x1b" in bytes(second.output), what="the second viewer to draw")
        assert term.lines() == ["1"]
        sessions = term.tmuxcmd("list-sessions", "-F", "#{session_name}").split()
        assert len([s for s in sessions if s.startswith("v-")]) == 1
    finally:
        second.close()


def test_a_dropped_viewer_leaves_no_ghost_session_and_no_terminal_ends(term: Term) -> None:
    viewer = term.viewer("view")
    wait_for(lambda: term.lines() == ["1"], what="terminal 1")
    wait_for(
        lambda: any(s.startswith("v-") for s in term.tmuxcmd("list-sessions", "-F", "#{session_name}").split()),
        what="the viewer's session",
    )
    viewer.close()  # hangs up the pty, like a dropped ssh connection (FR-026)
    wait_for(
        lambda: not any(s.startswith("v-") for s in term.tmuxcmd("list-sessions", "-F", "#{session_name}").split()),
        what="the viewer's session to go",
    )
    assert term.lines() == ["1"]


def test_ending_a_view_exec_terminal_from_elsewhere_never_takes_the_server_down(term: Term) -> None:
    """The other terminals outlive a `view --exec` terminal that someone ends
    (Ctrl-] then x, `remo-term end`). When the --exec hook detached a viewer
    whose grouped session tmux's destroy-unattached then destroyed, tmux 3.4
    (the runners' tmux) lost its whole server in about a third of these runs:
    FR-002, a terminal lives until someone ends IT."""
    assert term.run("new", "--", "sleep 100000").stdout.strip() == "1"
    for _ in range(15):
        viewer = term.viewer("view", "--exec", "sleep 100")
        try:
            wait_for(lambda: len(term.lines()) == 2, what="the --exec terminal")
            n = term.lines()[-1].split()[0]
            time.sleep(0.2)
            assert term.run("end", n).returncode == 0
            viewer.wait_exit(10)
        finally:
            viewer.close()
        assert term.run("idle").returncode == 1, "the tmux server went away with every terminal"
        assert term.lines() == ["1"]


def test_view_new_and_view_terminal_by_number_and_name(term: Term) -> None:
    term.run("new")
    term.run("name", "1", "main")
    viewer = term.viewer("view", "--new")
    try:
        wait_for(lambda: term.lines() == ["1 main", "2"], what="the new terminal")
        wait_for(lambda: b"\x1b" in bytes(viewer.output), what="the viewer to draw")
        viewer.send(b"\x1dd")
        assert viewer.wait_exit() == 0
    finally:
        viewer.close()
    shown = term.viewer("view", "--terminal", "main")
    try:
        wait_for(
            lambda: term.tmuxcmd("list-sessions", "-F", "#{session_name} #{window_index}").split()[-1:] == ["1"]
            or "1" in term.tmuxcmd("list-sessions", "-F", "#{window_index}").split(),
            what="the viewer to show terminal 1",
        )
        wait_for(lambda: b"\x1b" in bytes(shown.output), what="the viewer to draw")
        shown.send(b"\x1dd")
        assert shown.wait_exit() == 0
    finally:
        shown.close()


def test_view_exec_runs_in_a_new_terminal_and_exits_with_its_status(term: Term) -> None:
    term.run("new")
    for command, status in (("exit 7", 7), ("true", 0), ("exit 3", 3)):
        viewer = term.viewer("view", "--exec", command)
        try:
            assert viewer.wait_exit(20) == status, command
        finally:
            viewer.close()
        # The command's terminal ended with it; the existing one is untouched.
        wait_for(lambda: term.lines() == ["1"], what=f"the terminal of {command!r} to end")


def test_view_exec_runs_cmd_even_when_the_session_already_exists_and_sees_the_terminal_variables(term: Term) -> None:
    term.run("new")
    marker = term.root / "marker"
    viewer = term.viewer(
        "view", "--exec", f'printf "%s %s %s" "$REMO_PROJECT" "$REMO_TERMINAL" "${{TMUX-unset}}" > {marker}; exit 0'
    )
    try:
        assert viewer.wait_exit(20) == 0
    finally:
        viewer.close()
    assert marker.read_text() == "demo 2 unset"


def test_two_viewers_choose_their_own_terminal_and_share_the_window_list(term: Term) -> None:
    for _ in range(3):
        term.run("new")
    one = term.viewer("attach", "1")
    two = term.viewer("attach", "2")
    try:

        def shown() -> list[str]:
            out = term.tmuxcmd("list-sessions", "-F", "#{session_name} #{window_index} #{session_windows}")
            return sorted(line.split()[1] for line in out.splitlines() if line.startswith("v-"))

        wait_for(lambda: shown() == ["1", "2"], what="the two viewers to show different terminals")
        assert term.run("new").stdout.strip() == "4"
        for line in term.tmuxcmd("list-sessions", "-F", "#{session_name} #{session_windows}").splitlines():
            if line.startswith("v-"):
                assert line.split()[1] == "4"
        # A name set once is shown in both viewers' window lists.
        term.run("name", "3", "logs")
        for line in term.tmuxcmd("list-sessions", "-F", "#{session_name}").splitlines():
            if line.startswith("v-"):
                names = term.tmuxcmd("list-windows", "-t", line, "-F", "#{window_index}:#{window_name}").split()
                assert "3:logs" in names
        assert shown() == ["1", "2"]  # still their own
    finally:
        one.close()
        two.close()


def test_view_shows_the_terminal_a_viewer_showed_last(term: Term) -> None:
    """FR-070: a plain `view` attaches to the most recently shown terminal."""

    def viewer_shows() -> list[str]:
        out = term.tmuxcmd("list-sessions", "-F", "#{session_name} #{window_index}")
        return [line.split()[1] for line in out.splitlines() if line.startswith("v-")]

    for _ in range(3):
        term.run("new")
    first = term.viewer("view")
    try:
        wait_for(lambda: viewer_shows() == ["1"], what="view to show terminal 1")
        first.send(b"\x1d3")  # Ctrl-] then 3
        wait_for(lambda: viewer_shows() == ["3"], what="the viewer to move to terminal 3")
        first.send(b"\x1dd")  # Ctrl-] then d: detach
        assert first.wait_exit() == 0
    finally:
        first.close()
    second = term.viewer("view")
    try:
        wait_for(lambda: viewer_shows() == ["3"], what="the next view to show terminal 3")
    finally:
        second.close()


def test_ending_a_middle_terminal_keeps_the_others_numbers(term: Term) -> None:
    for _ in range(3):
        term.run("new")
    assert term.run("end", "2").returncode == 0
    assert term.lines() == ["1", "3"]
    assert term.run("new").stdout.strip() == "2"


# ------------------------------------------------------ Ctrl-] x (US11)


def _screen_text(viewer: PtyClient, since: int = 0) -> str:
    raw = bytes(viewer.output[since:]).decode(errors="replace")
    return re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[()][A-Za-z0-9]|\x1b[=>]", "", raw)


def test_ctrl_bracket_x_on_an_idle_shell_ends_it_at_once(term: Term) -> None:
    term.run("new")
    term.run("new")
    term.wait_shell(1)
    term.wait_shell(2)
    viewer = term.viewer("attach", "2")
    try:
        wait_for(lambda: b"\x1b" in bytes(viewer.output), what="the viewer to draw")
        viewer.send(b"\x1dx")
        wait_for(lambda: term.lines() == ["1"], what="terminal 2 to end")
    finally:
        viewer.close()


def test_ctrl_bracket_x_ends_an_idle_shell_tmux_names_differently_from_shell_at_once() -> None:
    """#316: Ctrl-] x reads the same record as busy (the pane's own
    @remo_shell before the server's), so a wrapper-started shell at its prompt
    ends without a question."""
    with short_dir() as root:
        t = Term(root, login=_aliased_login(root, "wrapper"))
        try:
            t.run("new")
            t.run("new")
            for n in (1, 2):
                wait_for(
                    lambda n=n: t.tmuxcmd("show-options", "-pqv", "-t", f"=remo:{n}", "@remo_shell").strip() != "",
                    what=f"terminal {n}'s record of its shell's name",
                )
            viewer = t.viewer("attach", "2")
            try:
                wait_for(lambda: b"\x1b" in bytes(viewer.output), what="the viewer to draw")
                viewer.send(b"\x1dx")
                wait_for(lambda: t.lines() == ["1"], what="terminal 2 to end")
                assert "(y/n)" not in _screen_text(viewer)
            finally:
                viewer.close()
        finally:
            t.kill()


def test_ctrl_bracket_x_on_a_running_program_asks_naming_it_and_ends_only_on_y(term: Term) -> None:
    term.run("new")
    assert term.run("new", "--", "sleep 100").stdout.strip() == "2"
    wait_for(lambda: term.run("busy", "2").returncode == 0, what="terminal 2 to run sleep")
    viewer = term.viewer("attach", "2")
    try:
        wait_for(lambda: b"\x1b" in bytes(viewer.output), what="the viewer to draw")
        viewer.send(b"\x1dx")
        wait_for(lambda: "(y/n)" in _screen_text(viewer), what="the confirmation")
        text = _screen_text(viewer)
        assert "sleep" in text and "End terminal 2" in text
        assert term.lines() == ["1", "2"]  # asked, not ended
        # Judge only what the viewer is sent after the answer: a tmux that redraws
        # the whole screen (3.8) leaves the prompt within any fixed tail of the
        # output, though it is closed.
        mark = len(viewer.output)
        viewer.send(b"n")
        wait_for(
            lambda: "detach: Ctrl-] d" in _screen_text(viewer, since=mark), what="the status row, redrawn without the prompt"
        )
        assert "(y/n)" not in _screen_text(viewer, since=mark)
        assert term.lines() == ["1", "2"]
        viewer.send(b"\x1dx")
        wait_for(lambda: _screen_text(viewer).count("(y/n)") >= 2, what="the second confirmation")
        viewer.send(b"y")
        wait_for(lambda: term.lines() == ["1"], what="terminal 2 to end")
    finally:
        viewer.close()


def test_a_second_viewer_of_an_ended_terminal_moves_to_another_and_ends_with_the_last(term: Term) -> None:
    term.run("new")
    term.run("new")
    watcher = term.viewer("attach", "2")
    try:
        wait_for(
            lambda: "2" in term.tmuxcmd("list-sessions", "-F", "#{window_index}").split(), what="the watcher on terminal 2"
        )
        assert term.run("end", "2").returncode == 0  # no prompt through the helper (FR-050)
        wait_for(lambda: term.lines() == ["1"], what="terminal 2 to end")
        wait_for(
            lambda: [s for s in term.tmuxcmd("list-sessions", "-F", "#{session_name} #{window_index}").splitlines() if s.startswith("v-")][0].endswith(" 1"),
            what="the watcher to move to terminal 1",
        )
        assert term.run("end", "1").returncode == 0
        assert watcher.wait_exit() == 0  # its session ended with the last window
    finally:
        watcher.close()
    wait_for(lambda: term.run("idle").returncode == 0, what="no server")


# ----------------------------------------------- a vanished server (US1.6)


def _server_pid(term: Term) -> int:
    return int(term.tmuxcmd("display-message", "-p", "#{pid}").strip())


def test_the_record_goes_with_the_last_terminal(term: Term) -> None:
    term.run("new")
    record = next(term.sockdir.glob("*.tmux"))
    assert record.exists()
    assert term.run("end", "1").returncode == 0
    wait_for(lambda: not record.exists(), what="the record to go with the last terminal")
    # A fresh view after a normal end says nothing about lost terminals.
    viewer = term.viewer("view")
    try:
        wait_for(lambda: term.lines() == ["1"], what="terminal 1")
        assert b"ended with their tmux server" not in bytes(viewer.output)
    finally:
        viewer.close()


def test_view_preserves_live_socket_and_record_when_probes_fail(term: Term) -> None:
    import shlex

    shim = term.root / "tmux-probe-fail"
    fail = term.root / "fail-probe"
    shim.write_text(
        '#!/bin/sh\n'
        f'if [ -f {shlex.quote(str(fail))} ]; then\n'
        '  for arg in "$@"; do\n'
        '    case "$arg" in has-session|list-windows) echo "tmux probe failed" >&2; exit 1;; esac\n'
        '  done\n'
        'fi\n'
        f'exec {shlex.quote(term.tmux)} "$@"\n'
    )
    shim.chmod(0o755)
    assert term.run("new", extra=["--tmux", str(shim)]).returncode == 0
    sock = term.sock()
    inode = sock.stat().st_ino
    record = next(term.sockdir.glob("*.tmux"))
    original_record = record.read_bytes()
    fail.touch()

    result = term.run("view", "--new")
    assert result.returncode == 7
    assert "could not confirm" in result.stderr
    assert sock.stat().st_ino == inode
    assert record.read_bytes() == original_record

    fail.unlink()
    assert term.lines() == ["1"]


def test_a_killed_server_is_reported_and_terminal_1_is_created_again(term: Term) -> None:
    term.run("new")
    term.run("new")
    record = next(term.sockdir.glob("*.tmux"))
    os.kill(_server_pid(term), 9)  # no exit path runs: the record and socket stay
    wait_for(lambda: term.run("idle").returncode == 0, what="the server to be gone")
    assert record.exists()
    r = subprocess.run(
        [*term.base, "view", "--new"], capture_output=True, text=True, env=term.env, timeout=20, check=False
    )
    # No tty for a viewer here, so attaching fails; what matters is what was said
    # and that a terminal was created on a fresh server.
    assert "ended with their tmux server" in r.stderr
    assert term.lines() == ["1"]
    term.kill()


def test_terminal_selection_receipt_proves_live_attach_and_is_single_use() -> None:
    with short_dir() as root:
        term = Term(root)
        assert term.run("new").returncode == 0
        missing = "a" * 32
        assert term.run("view", "--terminal", "absent", "--receipt", missing).returncode == 4
        assert term.run("check-receipt", missing).returncode == 1
        receipt = "b" * 32
        viewer = term.viewer("view", "--terminal", "1", "--receipt", receipt)
        try:
            option = "@remo_receipt_" + receipt
            wait_for(lambda: term.tmuxcmd("show-options", "-gv", option).strip() == "1")
            # No age check: even an old server and an overlapping second tab
            # must preserve the first receipt until its own control lookup.
            os.utime(term.sock(), (1, 1))
            second_nonce = "c" * 32
            second = term.viewer("view", "--terminal", "1", "--receipt", second_nonce)
            try:
                wait_for(lambda: term.tmuxcmd("show-options", "-gv", "@remo_receipt_" + second_nonce).strip() == "1")
                assert term.run("check-receipt", second_nonce).returncode == 0
                # A closed PTY is a lost transport, not a clean detach.
                os.kill(viewer.pid, signal.SIGHUP)
                viewer.wait_exit()
                assert term.run("check-receipt", receipt).returncode == 0
            finally:
                second.close()
            assert term.run("check-receipt", receipt).returncode == 1
            assert len(term.lines()) == 1
        finally:
            viewer.close()


# ------------------------------------------------ status-line (issue #312)
#
# The project status in the status row: tmux runs `remo-term status-line` for
# every viewer every second, so it must answer at once from a cache, refresh in
# the background with git bounded in time, and print only inert text.


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        timeout=30,
    )


def _repo(path: Path, branch: str = "main") -> None:
    _git(path, "init", "-q")
    _git(path, "checkout", "-q", "-b", branch)
    (path / "a.txt").write_text("a\n", encoding="utf-8")
    _git(path, "add", "a.txt")
    _git(path, "commit", "-q", "-m", "one")


def _status_cache(t: Term) -> Path:
    return t.sockdir / f"{_session_key(t)}.status-line"


def _session_key(t: Term) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]", "", t.project)[:55]
    return f"{name}-{hashlib.sha256(str(t.workdir).encode()).hexdigest()[:8]}"


def _status_line(t: Term, env: dict[str, str] | None = None) -> tuple[str, float]:
    """One status-line run: (stdout, seconds it took). It never fails."""
    start = time.monotonic()
    r = t.run("status-line", env=env)
    took = time.monotonic() - start
    assert r.returncode == 0, r.stderr
    assert r.stderr == ""
    assert r.stdout.count("\n") <= 1  # one line or nothing
    return r.stdout.rstrip("\n"), took


def _settled_status(t: Term, env: dict[str, str] | None = None) -> str:
    """Drop the cache, then run status-line until its background refresh has
    written a fresh one; return what the next run prints."""
    cache = _status_cache(t)
    cache.unlink(missing_ok=True)
    _status_line(t, env)
    wait_for(cache.exists, what="the status cache to be written")
    return _status_line(t, env)[0]


def _shim_git(t: Term, body: str) -> dict[str, str]:
    """An env whose PATH finds a fake ``git`` (body: sh) before the real one."""
    bin_dir = t.root / "shimbin"
    bin_dir.mkdir(exist_ok=True)
    shim = bin_dir / "git"
    shim.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    shim.chmod(0o755)
    return {**t.env, "PATH": f"{bin_dir}{os.pathsep}{t.env.get('PATH', '')}"}


def test_status_line_clean_and_dirty_repository(term_in_each_shell: Term) -> None:
    t = term_in_each_shell
    _repo(t.workdir)
    assert _settled_status(t) == "main"
    (t.workdir / "new.txt").write_text("x\n", encoding="utf-8")  # untracked counts as changed
    assert _settled_status(t) == "main*"
    (t.workdir / "new.txt").unlink()
    (t.workdir / "a.txt").write_text("changed\n", encoding="utf-8")
    assert _settled_status(t) == "main*"


def test_status_line_shows_ahead_behind_and_a_detached_head(term: Term) -> None:
    _repo(term.workdir)
    _git(term.workdir, "checkout", "-q", "-b", "feat", "--track", "main")
    (term.workdir / "b.txt").write_text("b\n", encoding="utf-8")
    _git(term.workdir, "add", "b.txt")
    _git(term.workdir, "commit", "-q", "-m", "two")
    assert _settled_status(term) == "feat ↑1"
    _git(term.workdir, "checkout", "-q", "main")
    _git(term.workdir, "commit", "-q", "--allow-empty", "-m", "three")
    _git(term.workdir, "checkout", "-q", "feat")
    assert _settled_status(term) == "feat ↑1↓1"
    _git(term.workdir, "checkout", "-q", "--detach", "HEAD")
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=term.workdir, capture_output=True, text=True, check=True
    ).stdout.strip()
    assert _settled_status(term) == "@" + head[:7]


def _assert_inert(text: str) -> None:
    assert not any(ord(c) < 0x20 or ord(c) == 0x7F for c in text), repr(text)
    assert "#" not in text.replace("##", ""), repr(text)  # every "#" doubled: drawn as itself


def test_status_line_renders_a_hostile_branch_name_inert(term: Term) -> None:
    # git refuses control characters and "[" in branch names, but the text is
    # treated as untrusted whatever produced it: a fake git reports one.
    env = _shim_git(
        term,
        "printf '# branch.oid 0123456789abcdef\\n'\n"
        "printf '# branch.head a#[fg=red]\\033]0;x\\007b\\tc\\001#(touch pwned)\\n'\n"
        "printf '? new.txt\\n'",
    )
    out = _settled_status(term, env)
    _assert_inert(out)
    assert out == "a##[fg=red]]0;xbc##(touch~*"
    assert not (term.workdir / "pwned").exists()


def test_status_line_real_branch_with_tmux_formats_is_escaped(term: Term) -> None:
    _repo(term.workdir, branch="x#{session_name}#(id)")
    out = _settled_status(term)
    _assert_inert(out)
    assert out == "x##{session_name}##(id)"


def test_status_line_long_branch_is_shortened(term: Term) -> None:
    _repo(term.workdir, branch="b" * 60)
    assert _settled_status(term) == "b" * 23 + "~"


def test_status_line_in_a_folder_that_is_not_a_repository_is_empty(term: Term) -> None:
    out = _settled_status(term)
    assert out == ""
    assert _status_cache(term).read_text().splitlines()[1:] in ([], [""])


def test_status_line_without_git_is_empty(term: Term) -> None:
    _repo(term.workdir)
    # A PATH with every tool of the host except git.
    bin_dir = term.root / "nogit"
    bin_dir.mkdir()
    for d in term.env["PATH"].split(os.pathsep):
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            src = Path(d) / name
            dst = bin_dir / name
            if name != "git" and not dst.exists() and os.access(src, os.X_OK) and src.is_file():
                dst.symlink_to(src)
    env = {**term.env, "PATH": str(bin_dir)}
    assert subprocess.run(["sh", "-c", "command -v git"], env=env, capture_output=True, check=False).returncode != 0
    assert _settled_status(term, env) == ""


def test_status_line_with_a_slow_git_answers_at_once_and_runs_one_bounded_refresh(term: Term) -> None:
    calls = term.root / "git-calls"
    env = _shim_git(term, f'echo "$$" >>"{calls}"\nexec sleep 30')
    cache = _status_cache(term)
    # The last good text, older than the cache's lifetime.
    cache.write_text("0\nmain*\n", encoding="utf-8")
    out, took = _status_line(term, env)
    assert out == "main*"  # the cached text, at once
    assert took < 0.9, took  # tmux shows "not ready" for a run that takes a second
    wait_for(calls.exists, what="the background refresh to run git")
    for _ in range(5):  # more refreshes asked while git hangs: still one git
        out, took = _status_line(term, env)
        assert out == "main*" and took < 0.9, (out, took)
    wait_for(lambda: cache.read_text().splitlines()[1:] == ["main*?"], timeout=8, what="the stale mark")
    pids = calls.read_text().split()
    assert len(pids) == 1, pids
    # git was killed (one second), not left running.
    wait_for(lambda: not _alive(int(pids[0])), timeout=5, what="the slow git to be killed")
    assert _status_line(term, env)[0] == "main*?"
    assert not list(term.sockdir.glob("*.lock")) and not list(term.sockdir.glob("*.status-git.*"))


def test_status_line_with_no_cache_and_a_slow_git_prints_nothing_at_once(term: Term) -> None:
    env = _shim_git(term, "exec sleep 30")
    out, took = _status_line(term, env)
    assert out == "" and took < 0.9, (out, took)
    wait_for(_status_cache(term).exists, timeout=8, what="the refresh to give up")
    assert _status_line(term, env)[0] == ""  # no last good text: nothing, not "?"


def test_status_line_fresh_cache_runs_no_git(term: Term) -> None:
    calls = term.root / "git-calls"
    env = _shim_git(term, f'echo x >>"{calls}"\nexit 128')
    _status_cache(term).write_text(f"{int(time.time())}\nmain\n", encoding="utf-8")
    for _ in range(3):
        assert _status_line(term, env)[0] == "main"
    time.sleep(0.5)
    assert not calls.exists()


def test_status_line_in_an_unsafe_socket_folder_prints_nothing_and_writes_nothing(term: Term) -> None:
    _repo(term.workdir)
    term.sockdir.chmod(0o755)
    try:
        out, took = _status_line(term)
        assert out == "" and took < 0.9, (out, took)
        time.sleep(1.5)
        assert not list(term.sockdir.iterdir())
    finally:
        term.sockdir.chmod(0o700)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def test_status_option_marks_the_viewer_session_and_is_validated(term: Term) -> None:
    assert term.run("--status", "maybe", "list").returncode == 2
    plain = term.viewer("view")
    try:
        wait_for(lambda: b"\x1b" in bytes(plain.output), what="the viewer to draw")
        wait_for(lambda: "v-" in term.tmuxcmd("list-sessions", "-F", "#{session_name}"), what="the viewer session")
        (viewer,) = [s for s in term.tmuxcmd("list-sessions", "-F", "#{session_name}").split() if s.startswith("v-")]
        assert term.tmuxcmd("show-options", "-t", viewer, "-v", "@remo_status").strip() == ""
    finally:
        plain.close()
    wait_for(lambda: "v-" not in term.tmuxcmd("list-sessions", "-F", "#{session_name}"), what="the viewer to go")
    on = term.viewer("view", extra=["--status", "on"])
    try:
        wait_for(lambda: "v-" in term.tmuxcmd("list-sessions", "-F", "#{session_name}"), what="the viewer session")
        (viewer,) = [s for s in term.tmuxcmd("list-sessions", "-F", "#{session_name}").split() if s.startswith("v-")]
        wait_for(
            lambda: term.tmuxcmd("show-options", "-t", viewer, "-v", "@remo_status").strip() == "1",
            what="@remo_status on the viewer",
        )
    finally:
        on.close()


def test_no_host_script_puts_a_non_ascii_character_right_after_a_bare_variable() -> None:
    """``"$text↑"`` reads ``↑`` as part of the name in some shells under a
    UTF-8 locale (macOS's /bin/sh is bash 3.2), and with ``set -u`` the
    unset name aborts the script. Write ``"${text}↑"``."""
    import re

    templates = Path(__file__).resolve().parents[2] / "ansible" / "roles"
    bare = re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*[^\x00-\x7f]")
    found = [
        f"{path.relative_to(templates)}:{number}: {line.strip()}"
        for path in sorted(templates.glob("*/templates/*.j2"))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if bare.search(line)
    ]
    assert not found, "\n".join(found)


# ------------------------------------------------ a changed tmux.conf (#416)


def _prefix_binds_d(term: Term) -> bool:
    return any(line.split()[3:4] == ["d"] for line in term.tmuxcmd("list-keys", "-T", "prefix").splitlines())


def _conf_stamp(term: Term) -> str:
    return term.tmuxcmd("show-options", "-gqv", "@remo_conf").strip()


def test_a_new_server_records_the_config_it_loaded(term: Term) -> None:
    assert term.run("new").returncode == 0
    assert re.fullmatch(r"[0-9a-f]{8}", _conf_stamp(term)), _conf_stamp(term)


def test_a_viewer_loads_a_changed_config_into_the_running_server_and_keeps_its_terminals(term: Term) -> None:
    for _ in range(2):
        assert term.run("new").returncode == 0
    stamp = _conf_stamp(term)
    pids = term.tmuxcmd("list-panes", "-s", "-t", "=remo", "-F", "#{pane_pid}").split()
    # A server started on an older tmux.conf: no fingerprint, and a binding
    # the current file has.
    term.tmuxcmd("set-option", "-gu", "@remo_conf")
    term.tmuxcmd("unbind-key", "-T", "prefix", "d")
    assert not _prefix_binds_d(term)
    viewer = term.viewer("view")
    try:
        wait_for(lambda: _conf_stamp(term) == stamp, what=lambda: f"the reload ({_conf_stamp(term)!r})")
        assert _prefix_binds_d(term)
        assert term.tmuxcmd("list-panes", "-s", "-t", "=remo", "-F", "#{pane_pid}").split() == pids
        assert term.lines() == ["1", "2"]
    finally:
        viewer.close()


def test_loading_the_config_again_adds_no_terminal_features(term: Term) -> None:
    assert term.run("new").returncode == 0
    before = term.tmuxcmd("show-options", "-s", "terminal-features")
    term.tmuxcmd("source-file", str(term.tools / "tmux.conf"))
    term.tmuxcmd("source-file", str(term.tools / "tmux.conf"))
    assert term.tmuxcmd("show-options", "-s", "terminal-features") == before
    assert before.count("RGB:extkeys:focus:clipboard") == 1


def test_a_server_on_another_tmux_version_is_not_reloaded_and_says_so(term: Term) -> None:
    # The server's record names a tmux that reports another version: a
    # configuration is only loaded into the version it was written for.
    other = term.root / "tmux-other-version"
    other.write_text(f'#!/bin/sh\n[ "$1" = -V ] && {{ echo "tmux 9.9"; exit 0; }}\nexec {term.tmux} "$@"\n', encoding="utf-8")
    other.chmod(0o755)
    assert term.run("new", extra=["--tmux", str(other)]).returncode == 0
    term.tmuxcmd("set-option", "-gu", "@remo_conf")
    term.tmuxcmd("unbind-key", "-T", "prefix", "d")
    viewer = term.viewer("view")
    try:
        wait_for(
            lambda: b"settings update once all its terminals are closed" in bytes(viewer.output),
            what=lambda: f"the version note ({bytes(viewer.output[-300:])!r})",
        )
        assert b"remo now uses 9.9" in bytes(viewer.output)
        assert not _prefix_binds_d(term)
        assert _conf_stamp(term) == ""
    finally:
        viewer.close()
