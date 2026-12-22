"""ansible/local_setup.yml run for real, twice, in a throwaway HOME (spec 029 FR-012, SC-008).

Offline by construction: the play needs no Galaxy collection, so this invokes
ansible-playbook directly rather than through ``run_playbook`` (which would try
to install collections first).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.unit.ide_harness import ide_release_fixture
from tests.unit.tmux_harness import tmux_release_fixture

REPO_ROOT = Path(__file__).resolve().parents[2]
ANSIBLE_DIR = REPO_ROOT / "ansible"
PLAYBOOK = ANSIBLE_DIR / "local_setup.yml"

ANSIBLE_PLAYBOOK = Path(sys.executable).parent / "ansible-playbook"

RC_FILES = (".bashrc", ".zshrc", ".profile", ".bash_profile", ".zprofile")

SCRIPTS = (
    "remo-lib.sh",
    "remo-host",
    "project-menu",
    "project-launch",
    "devshell",
    "remo-session-shell",
    "remo-ide",
)


def _play() -> dict:
    return yaml.safe_load(PLAYBOOK.read_text())[0]


def test_play_is_local_unprivileged_and_factless() -> None:
    play = _play()
    assert play["hosts"] == "localhost"
    assert play["connection"] == "local"
    assert play["become"] is False
    assert play["gather_facts"] is False
    assert play["vars"]["remo_local_install"] is True


def test_play_includes_the_shared_script_tasks() -> None:
    text = PLAYBOOK.read_text()
    assert "tasks_from: host_scripts" in text


def test_play_has_no_rc_file_tasks() -> None:
    # Comments may mention the rc files; the tasks must not touch them.
    code = "\n".join(
        line for line in PLAYBOOK.read_text().splitlines() if not line.lstrip().startswith("#")
    )
    for needle in ("blockinfile", "lineinfile", ".bashrc", ".zshrc", ".profile", "bash_profile"):
        assert needle not in code


def _run(home: Path, *extra: str, path: str | None = None) -> subprocess.CompletedProcess[str]:
    # remo's tmux comes from a local file:// release built here and checked against
    # its real digest: the play runs offline with verification on (spec 033).
    fixture_root = home.parent.parent / f"dl-{home.parent.name}"
    fixture_root.mkdir(exist_ok=True)
    tmux_args = [*tmux_release_fixture(fixture_root), *ide_release_fixture(fixture_root)]
    env = {
        "PATH": path or os.environ["PATH"],
        "HOME": str(home),
        "ANSIBLE_NOCOLOR": "1",
        "ANSIBLE_FORCE_COLOR": "0",
        "ANSIBLE_LOCAL_TEMP": str(home / ".ansible" / "tmp"),
        # A local connection expands ~ against the account in /etc/passwd.
        # Keep module files in the same throwaway HOME as the controller.
        "ANSIBLE_REMOTE_TEMP": str(home / ".ansible" / "module-tmp"),
        "ANSIBLE_HOME": str(home / ".ansible"),
        "ANSIBLE_RETRY_FILES_ENABLED": "0",
    }
    return subprocess.run(
        [
            str(ANSIBLE_PLAYBOOK),
            "local_setup.yml",
            "-e",
            f"ansible_python_interpreter={sys.executable}",
            "-e",
            "remo_bash_path=/usr/bin/env-bash-for-test",
            "-e",
            "remo_version=9.9.9",
            *tmux_args,
            *extra,
        ],
        cwd=ANSIBLE_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _recap(out: str) -> dict[str, int]:
    match = re.search(r"localhost\s+:\s+(ok=\d+.*)", out)
    assert match, out
    return {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", match.group(1))}


def _snapshot(root: Path) -> dict[str, str]:
    snap: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and ".ansible" not in p.parts:
            snap[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return snap


@pytest.mark.skipif(not ANSIBLE_PLAYBOOK.exists(), reason="ansible-playbook not installed")
def test_local_setup_installs_then_second_run_changes_nothing(tmp_path: Path) -> None:
    sandbox = tmp_path / "sandbox"
    home = sandbox / "home"
    home.mkdir(parents=True)
    # Pre-seeded rc files: the play must not touch a byte of them.
    seeded = {name: f"# my {name}\nexport KEEP=1\n" for name in RC_FILES}
    for name, text in seeded.items():
        (home / name).write_text(text)
    siblings = sandbox / "elsewhere"
    siblings.mkdir()
    (siblings / "sentinel").write_text("x")

    first = _run(home)
    assert first.returncode == 0, first.stdout + first.stderr
    assert _recap(first.stdout)["changed"] > 0

    bin_dir = home / ".local" / "bin"
    for name in SCRIPTS:
        assert (bin_dir / name).is_file(), name
    for name in SCRIPTS[1:]:
        assert os.access(bin_dir / name, os.X_OK), name
    assert (bin_dir / "remo-host").read_text().startswith("#!/usr/bin/env-bash-for-test\n")
    state = home / ".local" / "state" / "remo"
    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert (state / "tabs").is_dir()
    assert (state / "local.env").read_text() == (
        "REMO_BASH=/usr/bin/env-bash-for-test\nREMO_PROJECTS_DIR=\nREMO_PATH=\nREMO_TMUX=\nREMO_CADDY=\n"
    )
    assert (home / ".remo-version").read_text() == "9.9.9"
    # remo's tools for dev containers (spec 033): downloaded, digest-checked,
    # and nothing else written outside the folders a local setup owns.
    tools = home / ".local" / "share" / "remo" / "container-tools"
    assert (tools / "CURRENT").read_text() == "3.8-r1\n"
    for name in ("tmux", "tmux.conf", "remo-term", "VERSION"):
        assert (tools / "3.8-r1" / name).exists(), name
    assert not (home / ".local" / "share" / "remo" / "tmux").exists()  # no host build on a local machine
    # The browser editor (spec 032): code-server, the helpers and the extension;
    # Caddy is a detected prerequisite on a local machine and is never downloaded.
    ide = home / ".local" / "share" / "remo" / "ide"
    assert (ide / "CURRENT").read_text() == "4.150.0 detected\n"
    assert (ide / "door" / "remo_ide_door.py").is_file()
    assert (ide / "door" / "remo_ide_bridge.py").is_file()
    assert (ide / "extension" / "remo-terminals.vsix").is_file()
    assert not (ide / "caddy" / "2.11.9-x86_64").exists()
    assert not list((ide / "caddy").glob("*/caddy"))
    assert (ide / "Caddyfile.loopback").is_file()
    assert "bind 127.0.0.1" in (ide / "Caddyfile.loopback").read_text()
    allowed = (".local/share/remo", ".local/state/remo", ".local/bin", ".remo-version")
    for p in home.rglob("*"):
        rel = p.relative_to(home).as_posix()
        if p.is_file() and not rel.startswith(".ansible") and rel not in RC_FILES:
            assert rel.startswith(allowed), rel
    assert (state / "host-info").read_text() == (
        "host_kind=local\nmenu_command=1\ninstalled_by=9.9.9\nmultiplexer=tmux\nterminal_selection=1\n"
    )
    assert stat.S_IMODE((state / "host-info").stat().st_mode) == 0o644

    before = _snapshot(sandbox)
    second = _run(home)
    assert second.returncode == 0, second.stdout + second.stderr
    recap = _recap(second.stdout)
    assert recap["changed"] == 0, second.stdout
    assert recap["failed"] == 0

    for name, text in seeded.items():
        assert (home / name).read_text() == text, f"{name} was modified"
    # Nothing outside HOME was written, and the second run changed no file.
    assert _snapshot(sandbox) == before
    assert (siblings / "sentinel").read_text() == "x"
    assert sorted(p.name for p in sandbox.iterdir()) == ["elsewhere", "home"]


@pytest.mark.skipif(not ANSIBLE_PLAYBOOK.exists(), reason="ansible-playbook not installed")
def test_no_version_marker_without_a_version(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    result = _run(home, "-e", "remo_version=")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (home / ".remo-version").exists()
    # the default shebang is what remote hosts get
    result2 = _run(home, "-e", "remo_bash_path=/bin/bash")
    assert result2.returncode == 0
    assert (home / ".local" / "bin" / "remo-host").read_text().startswith("#!/bin/bash\n")


def test_projects_dir_is_persisted_verbatim_and_idempotent(tmp_path: Path) -> None:
    """#281: local.env records the projects folder (spaces intact) so a setup
    after `remo remove local` can restore it; a re-run changes nothing."""
    home = tmp_path / "home"
    home.mkdir()
    folder = tmp_path / "My Projects"
    folder.mkdir()
    # One JSON -e document, exactly as providers/local.setup passes it.
    doc = json.dumps({"remo_local_projects_dir": str(folder)})
    first = _run(home, "-e", doc)
    assert first.returncode == 0, first.stdout + first.stderr
    env = home / ".local" / "state" / "remo" / "local.env"
    assert env.read_text() == (
        f"REMO_BASH=/usr/bin/env-bash-for-test\nREMO_PROJECTS_DIR={folder}\nREMO_PATH=\nREMO_TMUX=\nREMO_CADDY=\n"
    )
    assert f'PROJECTS_DIR="{folder}"' in (home / ".local" / "bin" / "remo-host").read_text()

    second = _run(home, "-e", doc)
    assert second.returncode == 0, second.stdout + second.stderr
    assert _recap(second.stdout)["changed"] == 0, second.stdout

    cleared = _run(home, "-e", json.dumps({"remo_local_projects_dir": ""}))
    assert cleared.returncode == 0, cleared.stdout + cleared.stderr
    assert env.read_text() == "REMO_BASH=/usr/bin/env-bash-for-test\nREMO_PROJECTS_DIR=\nREMO_PATH=\nREMO_TMUX=\nREMO_CADDY=\n"


def _render_host_info(**variables: object) -> str:
    import jinja2

    path = ANSIBLE_DIR / "roles" / "user_setup" / "templates" / "host-info.j2"
    env = jinja2.Environment(keep_trailing_newline=True)
    env.filters["bool"] = bool  # ansible's filter; plain bool is enough for True/False
    return env.from_string(path.read_text()).render(**variables)


def test_host_info_template_remote_and_local() -> None:
    assert _render_host_info(remo_version="1.2.3") == (
        "host_kind=remote\nmenu_command=1\ninstalled_by=1.2.3\nmultiplexer=tmux\nterminal_selection=1\n"
    )
    assert _render_host_info(remo_local_install=True) == (
        "host_kind=local\nmenu_command=1\ninstalled_by=\nmultiplexer=tmux\nterminal_selection=1\n"
    )
    assert _render_host_info(remo_local_install=False).startswith("host_kind=remote\n")


def test_host_info_tasks_are_defensive_and_ordered() -> None:
    tasks = yaml.safe_load(
        (ANSIBLE_DIR / "roles/user_setup/tasks/host_scripts.yml").read_text()
    )
    names = [t["name"] for t in tasks]
    assert names[-2:] == ["Ensure the remo state directory exists", "Install host-info record"]
    text = (ANSIBLE_DIR / "roles/user_setup/tasks/host_scripts.yml").read_text()
    assert ".local/state/remo/host-info" in text


@pytest.mark.skipif(not ANSIBLE_PLAYBOOK.exists(), reason="ansible-playbook not installed")
def test_tool_path_is_recorded_in_local_env_and_rerun_is_a_no_op(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    extra = ("-e", json.dumps({"remo_local_path": "/opt/homebrew/bin:/opt/my tools/bin"}))
    first = _run(home, *extra)
    assert first.returncode == 0, first.stdout + first.stderr
    env = home / ".local" / "state" / "remo" / "local.env"
    assert "REMO_PATH=/opt/homebrew/bin:/opt/my tools/bin\n" in env.read_text()
    second = _run(home, *extra)
    assert _recap(second.stdout)["changed"] == 0, second.stdout


_BSD_TAR_SHIM = """#!/bin/sh
# Stands in for macOS's tar: it reports itself as bsdtar, which is what makes
# ansible.builtin.unarchive refuse it ("GNU tar required"), and otherwise
# extracts with the real tar.
case "$1" in
  --version) echo "bsdtar 3.5.3 - libarchive 3.5.3 zlib/1.2.12 liblzma/5.0.5 bz2lib/1.0.8"; exit 0 ;;
esac
exec {real} "$@"
"""


@pytest.mark.skipif(not ANSIBLE_PLAYBOOK.exists(), reason="ansible-playbook not installed")
def test_local_setup_unpacks_downloads_with_a_bsd_tar(tmp_path: Path) -> None:
    """A Mac has BSD tar and no GNU tar; setup must still unpack its downloads.

    rc6 failed here on a real Mac: ansible.builtin.unarchive looks for `gtar`,
    then requires the `tar` it finds to be GNU tar. Both the container tmux and
    the browser editor's release are unpacked on the local machine, so both are
    exercised by this run.
    """
    real_tar = shutil.which("tar")
    assert real_tar, "tar is needed to build the release fixtures"
    shims = tmp_path / "shims"
    shims.mkdir()
    for name in ("tar", "gtar"):
        shim = shims / name
        shim.write_text(_BSD_TAR_SHIM.format(real=real_tar))
        shim.chmod(0o755)
    home = tmp_path / "sandbox" / "home"
    home.mkdir(parents=True)

    result = _run(home, path=f"{shims}{os.pathsep}{os.environ['PATH']}")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "GNU tar required" not in result.stdout + result.stderr
    tools = home / ".local" / "share" / "remo" / "container-tools"
    assert (tools / "3.8-r1" / "tmux").exists()
    ide = home / ".local" / "share" / "remo" / "ide"
    assert list(ide.glob("code-server/*/VERSION")), sorted(
        p.relative_to(ide).as_posix() for p in ide.rglob("*")
    )
