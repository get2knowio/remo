"""`remo cp` against a real sshd and the real rsync (spec 037 US2).

Both ends of every transfer are this machine (the fixture's "remote" host is
127.0.0.1), so each test uses its own local and "remote" temp directories.
Most tests drive ``core.rsync.transfer`` with exactly the SSH options
``remo cp`` builds; a few drive the ``remo cp`` command itself.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from remo_cli.cli.cp import cp
from remo_cli.core import rsync as rsync_module
from remo_cli.core.rsync import classify_rsync_version, transfer
from remo_cli.core.ssh import build_ssh_opts
from tests.integration.sshd_fixture import (
    SshdServer,
    missing_tools,
    require_or_skip,
    start_sshd,
    stop_sshd,
)


@pytest.fixture
def sides(tmp_path):
    local = tmp_path / "local"
    remote = tmp_path / "remote"
    local.mkdir()
    remote.mkdir()
    return local, remote


def _opts(server: SshdServer) -> tuple[list[str], str]:
    return build_ssh_opts(server.host_entry())


def _download(server, sources, dest, *, recursive=False, label="fixture"):
    opts, target = _opts(server)
    return transfer(
        opts,
        target,
        [f"{target}:{s}" for s in sources],
        str(dest),
        recursive=recursive,
        host_label=label,
    )


def _upload(server, sources, dest, *, recursive=False, label="fixture"):
    opts, target = _opts(server)
    return transfer(
        opts,
        target,
        [str(s) for s in sources],
        f"{target}:{dest}",
        recursive=recursive,
        host_label=label,
    )


def _tree(root: Path) -> dict[str, tuple[str, int]]:
    """relative path -> (content or '<dir>', mode bits) for a whole tree."""
    found: dict[str, tuple[str, int]] = {}
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        mode = path.stat().st_mode & 0o7777
        found[rel] = ("<dir>" if path.is_dir() else path.read_text(), mode)
    return found


def _make_tree(root: Path) -> None:
    (root / "site" / "assets").mkdir(parents=True)
    (root / "site" / "index.html").write_text("<h1>ok</h1>\n")
    (root / "site" / "index.html").chmod(0o640)
    (root / "site" / "assets" / "run.sh").write_text("#!/bin/sh\n")
    (root / "site" / "assets" / "run.sh").chmod(0o755)
    (root / "site" / "assets").chmod(0o750)


class TestFiles:
    def test_upload_and_download_a_file(self, sshd_env, sides):
        local, remote = sides
        (local / "a.txt").write_text("up\n")
        assert _upload(sshd_env, [local / "a.txt"], f"{remote}/") == 0
        assert (remote / "a.txt").read_text() == "up\n"

        (remote / "b.txt").write_text("down\n")
        assert _download(sshd_env, [remote / "b.txt"], local) == 0
        assert (local / "b.txt").read_text() == "down\n"

    def test_names_with_spaces_and_a_double_quote(self, sshd_env, sides):
        local, remote = sides
        odd = 'my "odd" file name.txt'
        (remote / "dir with space").mkdir()
        (remote / "dir with space" / odd).write_text("x\n")
        assert _download(sshd_env, [remote / "dir with space" / odd], local) == 0
        assert (local / odd).read_text() == "x\n"
        (local / odd).write_text("changed\n")
        assert _upload(sshd_env, [local / odd], f"{remote}/dir with space/") == 0
        assert (remote / "dir with space" / odd).read_text() == "changed\n"

    def test_multiple_sources(self, sshd_env, sides):
        local, remote = sides
        for name in ("one", "two"):
            (remote / name).write_text(name)
        assert _download(sshd_env, [remote / "one", remote / "two"], local) == 0
        assert sorted(p.name for p in local.iterdir()) == ["one", "two"]

    def test_mode_kept_ownership_not_recreated(self, sshd_env, sides):
        """Modes travel; a remote numeric owner is never recreated locally
        (as root, rsync -a would otherwise chown to it)."""
        local, remote = sides
        src = remote / "owned.txt"
        src.write_text("x")
        src.chmod(0o640)
        if os.geteuid() == 0:
            os.chown(src, 12345, 12345)
        assert _download(sshd_env, [src], local) == 0
        st = (local / "owned.txt").stat()
        assert st.st_mode & 0o777 == 0o640
        assert (st.st_uid, st.st_gid) == (os.getuid(), os.getgid())


class TestDirectories:
    def test_recursive_upload_and_download_keep_tree_and_modes(self, sshd_env, sides):
        local, remote = sides
        _make_tree(local)
        expected = _tree(local / "site")
        assert _upload(sshd_env, [local / "site"], f"{remote}/", recursive=True) == 0
        assert _tree(remote / "site") == expected

        back = local / "back"
        back.mkdir()
        assert _download(sshd_env, [remote / "site"], back, recursive=True) == 0
        assert _tree(back / "site") == expected

    def test_trailing_slash_copies_the_contents(self, sshd_env, sides):
        local, remote = sides
        _make_tree(local)
        assert _upload(sshd_env, [f"{local / 'site'}/"], f"{remote}/flat/", recursive=True) == 0
        assert (remote / "flat" / "index.html").exists()
        assert not (remote / "flat" / "site").exists()

    def test_download_of_a_directory_without_r_is_refused_by_name(self, sshd_env, sides, capsys):
        """POSIX cp: the file named alongside is copied, the directory is
        refused by name, nothing inside it arrives, exit non-zero.
        Regression: the pre-037 `rsync -az` copied the whole tree, rc 0."""
        local, remote = sides
        _make_tree(remote)
        (remote / "notes.txt").write_text("n\n")
        rc = _download(sshd_env, [remote / "site", remote / "notes.txt"], local)
        err = capsys.readouterr().err
        assert rc == 1
        assert "'site' is a directory: use -r to copy directories" in err
        assert (local / "notes.txt").read_text() == "n\n"
        assert not (local / "site").exists()

    def test_trailing_slash_directory_without_r_names_the_source(self, sshd_env, sides, capsys):
        local, remote = sides
        _make_tree(remote)
        rc = _download(sshd_env, [f"{remote / 'site'}/"], local / "dest")
        assert rc == 1
        assert f"'{remote / 'site'}/' is a directory" in capsys.readouterr().err
        assert not (local / "dest" / "index.html").exists()

    def test_cp_command_download_without_r(self, sshd_env, sides, mocker):
        local, remote = sides
        _make_tree(remote)
        mocker.patch("remo_cli.cli.cp.resolve_remo_host", return_value=sshd_env.host_entry())
        result = CliRunner().invoke(cp, [f":{remote / 'site'}", str(local)])
        assert result.exit_code == 1
        assert "'site' is a directory: use -r" in result.output
        assert not (local / "site").exists()

    def test_cp_command_recursive_download(self, sshd_env, sides, mocker):
        local, remote = sides
        _make_tree(remote)
        mocker.patch("remo_cli.cli.cp.resolve_remo_host", return_value=sshd_env.host_entry())
        result = CliRunner().invoke(cp, ["-r", f":{remote / 'site'}", str(local)])
        assert result.exit_code == 0, result.output
        assert _tree(local / "site") == _tree(remote / "site")


class TestQuoting:
    def test_known_hosts_in_a_directory_with_a_space(self, sshd_env, sides, monkeypatch, tmp_path):
        """build_ssh_opts quotes such a path; the -e string must keep it one
        argument. Regression: the pre-037 builder made ssh see a split path."""
        local, remote = sides
        spaced = tmp_path / "trust store"
        spaced.mkdir()
        shutil.copy(sshd_env.known_hosts, spaced / "known_hosts")
        monkeypatch.setenv("REMO_SSH_KNOWN_HOSTS_FILE", str(spaced / "known_hosts"))
        opts, target = _opts(sshd_env)
        assert any('"' in o for o in opts), "expected build_ssh_opts to quote the path"

        (remote / "f").write_text("ok\n")
        assert _download(sshd_env, [remote / "f"], local) == 0
        assert (local / "f").read_text() == "ok\n"

        old_e = "ssh" + "".join(f' "{o}"' for o in opts)
        old = subprocess.run(
            ["rsync", "-az", "-e", old_e, f"{target}:{remote / 'f'}", str(local / "g")],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert old.returncode != 0

    def test_paths_that_start_with_a_dash_are_paths(self, sshd_env, sides, mocker, monkeypatch):
        """A local name like ``--rsh=CMD`` (what ``remo cp -- * :dir/`` picks
        up from a glob) must be copied, never read as an rsync option.
        Regression: rsync ran CMD on this machine and copied nothing."""
        local, remote = sides
        monkeypatch.chdir(local)
        evil = "--rsh=touch PWNED"
        (local / evil).write_text("e\n")
        (local / "-v").write_text("v\n")
        mocker.patch("remo_cli.cli.cp.resolve_remo_host", return_value=sshd_env.host_entry())
        result = CliRunner().invoke(cp, ["--", evil, "-v", f":{remote}/"])
        assert result.exit_code == 0, result.output
        assert not (local / "PWNED").exists(), "rsync ran a command named by a file"
        assert (remote / evil).read_text() == "e\n"
        assert (remote / "-v").read_text() == "v\n"

        (remote / "-n").write_text("n\n")
        result = CliRunner().invoke(cp, ["--", f":{remote}/-n", "-q"])
        assert result.exit_code == 0, result.output
        assert (local / "-q").read_text() == "n\n"

    def test_remote_names_with_shell_characters(self, sshd_env, sides):
        """The remote path reaches the far rsync literally: a shell that
        expanded ``$(...)``, a backquote or ``;`` would name another file.
        (A newline is not carried: rsync's own argument escaping drops it.)"""
        local, remote = sides
        odd = "b $(echo x) `echo y`;'q' &|<> -z"
        (remote / odd).write_text("odd\n")
        assert _download(sshd_env, [remote / odd], local) == 0
        assert (local / odd).read_text() == "odd\n"
        (remote / "sub").mkdir()
        assert _upload(sshd_env, [local / odd], f"{remote}/sub/") == 0
        assert (remote / "sub" / odd).read_text() == "odd\n"


def _workstation_rsync(bin_dir: Path, version_line: str, *, old_args: bool) -> None:
    """An ``rsync`` first on this side's PATH that reports *version_line* and
    otherwise runs the real rsync — with ``--old-args`` when asked, which is
    how GNU rsync before 3.2.4 handed host paths to the far side. A call that
    already carries ``--protect-args`` runs as is (modern rsync refuses the
    two together, and that option keeps paths away from the far shell)."""
    real = shutil.which("rsync")
    assert real is not None
    real_protects = (
        classify_rsync_version(
            subprocess.run([real, "--version"], capture_output=True, text=True, check=True).stdout
        ).extra_args
        == ()
    )
    extra = "--old-args " if old_args and real_protects else ""
    bin_dir.mkdir()
    (bin_dir / "rsync").write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ]; then\n'
        f"  printf '%s\\n' '{version_line}'\n"
        "  exit 0\n"
        "fi\n"
        'for a in "$@"; do\n'
        f'  [ "$a" = "--protect-args" ] && exec {real} "$@"\n'
        '  [ "$a" = "--" ] && break\n'
        "done\n"
        f'exec {real} {extra}"$@"\n'
    )
    (bin_dir / "rsync").chmod(0o755)


WORKSTATIONS = ["as-installed", "old-args-env", "gnu-3.2.3"]


def _use_workstation(kind: str, monkeypatch, tmp_path: Path) -> None:
    """This side's rsync: as installed; with ``RSYNC_OLD_ARGS=1`` in the
    environment; or one that reports GNU 3.2.3 and behaves like it."""
    if kind == "old-args-env":
        monkeypatch.setenv("RSYNC_OLD_ARGS", "1")
    elif kind == "gnu-3.2.3":
        wsbin = tmp_path / "wsbin"
        _workstation_rsync(wsbin, "rsync  version 3.2.3  protocol version 31", old_args=True)
        monkeypatch.setenv("PATH", f"{wsbin}{os.pathsep}{os.environ['PATH']}")


class TestHostPathCharacters:
    """A host path arrives exactly as typed, whatever the local rsync's
    defaults (#404)."""

    @pytest.fixture(autouse=True)
    def fresh_probe(self, monkeypatch):
        monkeypatch.setattr(rsync_module, "_PROBES", {})

    @pytest.mark.parametrize("workstation", WORKSTATIONS)
    @pytest.mark.parametrize(
        "name",
        [
            "d sp \"dq\" 's' $HOME `echo b` (p) $(echo x)",
            # The same without the parentheses: shell syntax that parses.
            "d sp \"dq\" 's' $HOME `echo b` $(echo x)",
        ],
        ids=["with-parentheses", "without-parentheses"],
    )
    def test_host_path_with_special_characters_lands_where_asked(
        self, sshd_env, sides, mocker, monkeypatch, tmp_path, workstation, name
    ):
        local, remote = sides
        _use_workstation(workstation, monkeypatch, tmp_path)
        # Every component is a real directory, the last one included.
        odd = remote / name
        odd.mkdir(parents=True)
        (local / "a.txt").write_text("up\n")
        mocker.patch("remo_cli.cli.cp.resolve_remo_host", return_value=sshd_env.host_entry())

        up = CliRunner().invoke(cp, [str(local / "a.txt"), f":{odd}/"])
        assert up.exit_code == 0, up.output
        assert (odd / "a.txt").read_text() == "up\n"

        (odd / "b c.txt").write_text("down\n")
        down = CliRunner().invoke(cp, [f":{odd}/b c.txt", f"{local}/"])
        assert down.exit_code == 0, down.output
        assert (local / "b c.txt").read_text() == "down\n"

        assert sorted(p.name for p in remote.iterdir()) == [odd.relative_to(remote).parts[0]]

    @pytest.mark.parametrize("workstation", WORKSTATIONS)
    def test_host_path_with_a_newline_is_one_path(
        self, sshd_env, sides, mocker, monkeypatch, tmp_path, workstation
    ):
        """A newline in a host path never splits it in two: what follows it
        stays part of the same path (see test_remote_names_with_shell_characters)."""
        local, remote = sides
        _use_workstation(workstation, monkeypatch, tmp_path)
        (local / "a.txt").write_text("up\n")
        mocker.patch("remo_cli.cli.cp.resolve_remo_host", return_value=sshd_env.host_entry())
        name = "x\ny z\n"

        CliRunner().invoke(cp, [str(local / "a.txt"), f":{remote}/{name}"])
        CliRunner().invoke(cp, [f":{remote}/{name}", str(local / "b")])

        # rsync may drop the newline or keep it, by version; either way
        # the name stays one path and nothing is left anywhere else.
        names = [p.name for p in remote.iterdir()]
        assert len(names) <= 1, names
        assert all(n.startswith("x") and n.rstrip("\n").endswith("y z") for n in names), names

    def test_openrsync_is_refused_before_contacting_the_host(
        self, sshd_env, sides, mocker, monkeypatch, tmp_path
    ):
        local, remote = sides
        wsbin = tmp_path / "wsbin"
        _workstation_rsync(wsbin, "openrsync: protocol version 29", old_args=True)
        monkeypatch.setenv("PATH", f"{wsbin}{os.pathsep}{os.environ['PATH']}")
        (local / "a.txt").write_text("up\n")
        (remote / "d sp").mkdir()
        resolve = mocker.patch(
            "remo_cli.cli.cp.resolve_remo_host", return_value=sshd_env.host_entry()
        )

        result = CliRunner().invoke(cp, [str(local / "a.txt"), f":{remote}/d sp/"])

        assert result.exit_code == 1
        assert "brew install rsync" in result.output
        resolve.assert_not_called()
        assert sorted(p.name for p in remote.iterdir()) == ["d sp"]
        assert list((remote / "d sp").iterdir()) == []


class TestErrors:
    def test_missing_remote_source(self, sshd_env, sides, capsys):
        local, remote = sides
        rc = _download(sshd_env, [remote / "nope.txt"], local)
        err = capsys.readouterr().err
        assert rc != 0
        assert "A source path does not exist" in err

    def test_upload_into_a_missing_destination_parent(self, sshd_env, sides, capsys):
        local, remote = sides
        (local / "a.txt").write_text("x")
        rc = _upload(sshd_env, [local / "a.txt"], f"{remote}/no/such/dir/")
        err = capsys.readouterr().err
        assert rc != 0
        assert "The destination directory does not exist" in err

    def test_unwritable_destination(self, sshd_env, sides, capsys):
        """Non-root: a 0500 directory refuses the write (Permission denied).
        Root ignores modes, so there the destination sits under a regular
        file instead — still a refusal with an actionable hint. rsync's own
        reason ("Not a directory") usually arrives too, but rsync can lose it
        when the receiver exits first (measured: 2 of 60 runs under load), so
        the hint for that case must not depend on it."""
        local, remote = sides
        (local / "a.txt").write_text("x")
        if os.geteuid() == 0:
            (remote / "plainfile").write_text("")
            rc = _upload(sshd_env, [local / "a.txt"], f"{remote}/plainfile/sub/")
            err = capsys.readouterr().err
            assert rc == 3
            assert "Transfer failed." in err
            assert (
                "is a file, not a directory" in err
                or "rsync could not use a source or destination path (exit 3)" in err
            )
        else:
            locked = remote / "locked"
            locked.mkdir(mode=0o500)
            try:
                rc = _upload(sshd_env, [local / "a.txt"], f"{locked}/")
                err = capsys.readouterr().err
                assert rc != 0
                assert "Permission denied at the destination" in err
            finally:
                locked.chmod(0o700)

    def test_connection_failure(self, sshd_env, sides, capsys):
        local, remote = sides
        host = sshd_env.host_entry()
        host.instance_id = "1"  # nothing listens on port 1
        opts, target = build_ssh_opts(host)
        rc = transfer(opts, target, [f"{target}:/x"], str(local), host_label="fixture")
        assert rc == 255
        assert "check that 'remo shell fixture' works" in capsys.readouterr().err


@pytest.fixture(scope="module")
def no_rsync_server(tmp_path_factory) -> SshdServer:
    """A server whose sessions cannot find rsync (empty session PATH)."""
    require_or_skip(missing_tools())
    root = tmp_path_factory.mktemp("sshd-norsync")
    server = start_sshd(root, session_path=str(root / "empty-bin"))
    try:
        yield server
    finally:
        stop_sshd(server)


def test_rsync_missing_on_the_host(no_rsync_server, sides, monkeypatch, capsys):
    for key, value in no_rsync_server.env().items():
        monkeypatch.setenv(key, value)
    local, remote = sides
    (local / "a.txt").write_text("x")
    rc = _upload(no_rsync_server, [local / "a.txt"], f"{remote}/", label="bare")
    err = capsys.readouterr().err
    assert rc != 0
    assert "rsync is missing on bare: install it there" in err
