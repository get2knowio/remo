"""The host's switch from Zellij to tmux is deferred by live sessions and
otherwise runs once (spec 033, FR-080 to FR-083; contracts/migration.md).

The REAL ``ansible/local_setup.yml`` (probe, tmux role with a local ``file://``
release and its real digest, host scripts, clean-up) runs against a throwaway
HOME and a fake ``zellij``; the same task files serve remote hosts. The probe
cases are the ones of the former zellij live-session guard, ported.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

import pytest

from tests.unit.test_local_setup_playbook import ANSIBLE_DIR, ANSIBLE_PLAYBOOK, _recap, _run


LEGACY_CONFIG = (
    b"// Minimal outer zellij config - session wrapper only\n"
    b"// All keybindings pass through to inner shell/zellij except Ctrl+d to detach\n\n"
    b"keybinds clear-defaults=true {\n    // Only binding: detach to return to project menu\n    shared {\n"
    b'        bind "Ctrl d" { Detach; }\n    }\n}\n\n// Use minimal layout with no tab-bar or status-bar\n'
    b'default_layout "minimal"\n\n// Hide pane frames for clean look\npane_frames false\n\n'
    b"// Disable startup tips and release notes\nshow_startup_tips false\nshow_release_notes false\n"
)


class Box:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.home = root / "home"
        self.home.mkdir(parents=True)
        self.shims = root / "shims"
        self.shims.mkdir()
        state = self.home / ".local" / "state" / "remo"
        state.mkdir(parents=True)
        self.projects = root / "code"
        for name in ("demo", "api"):
            (self.projects / name).mkdir(parents=True)
        (state / "projects.tsv").write_text(
            "".join(f"{n}\t{self.projects / n}\n" for n in ("demo", "api"))
        )
        self.zellij_dir = self.home / ".config" / "zellij"

    def fake_zellij(self, listing: str, *, crash: bool = False) -> None:
        """`zellij list-sessions` answers *listing* in every namespace asked."""
        (self.shims / "zellij.out").write_text(listing)
        body = "#!/bin/sh\n"
        if crash:
            body += "echo 'Segmentation fault' >&2\nexit 139\n"
        body += f'[ "$1" = list-sessions ] && cat "{self.shims}/zellij.out"\nexit 0\n'
        (self.shims / "zellij").write_text(body)
        (self.shims / "zellij").chmod(0o755)

    def legacy_files(self, config: bytes = LEGACY_CONFIG) -> None:
        (self.zellij_dir / "layouts").mkdir(parents=True)
        (self.zellij_dir / "config.kdl").write_bytes(config)
        (self.zellij_dir / "layouts" / "minimal.kdl").write_text(
            "// Minimal layout for outer zellij session wrapper\n"
            "// No tab-bar, no status-bar - just a single fullscreen pane\n\n"
            "layout {\n    pane borderless=true\n}\n"
        )

    def run(self):
        return _run(self.home, "-e", f"remo_local_projects_dir={self.projects}", path=f"{self.shims}:{os.environ['PATH']}")

    @property
    def host_info(self) -> Path:
        return self.home / ".local" / "state" / "remo" / "host-info"

    @property
    def launch(self) -> Path:
        return self.home / ".local" / "bin" / "project-launch"


@pytest.fixture
def box(tmp_path: Path) -> Box:
    return Box(tmp_path / "box")


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_no_zellij_binary_switches(box: Box) -> None:
    result = box.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "multiplexer=tmux" in box.host_info.read_text()
    assert box.launch.exists()
    assert "DEFERRED" not in result.stdout


def test_a_live_project_session_defers_everything_and_says_how_to_proceed(box: Box) -> None:
    (box.projects / "EXITED notes").mkdir()
    box.fake_zellij(
        "demo [Created 2h ago] \napi [Created 3days ago] (current)\n"
        "EXITED notes [Created 3days ago]\n"
    )
    box.legacy_files()
    before = {p: _digest(p) for p in box.zellij_dir.rglob("*") if p.is_file()}
    result = box.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert not box.launch.exists() and not box.host_info.exists()
    assert {p: _digest(p) for p in box.zellij_dir.rglob("*") if p.is_file()} == before
    # The CLI shows task NAMES (core/ansible_runner.py hides debug bodies), so the
    # warning and the exact commands are in names.
    assert "switch to tmux DEFERRED" in result.stdout
    assert "zellij kill-session demo" in result.stdout and "zellij kill-session api" in result.stdout
    assert "zellij kill-session 'EXITED notes'" in result.stdout
    assert "then re-run this same upgrade" in result.stdout.replace("\n", " ")
    # Everything unrelated still ran: the terminal tools are in place.
    assert (box.home / ".local/share/remo/container-tools/CURRENT").exists()


def test_a_session_that_is_not_a_project_does_not_defer(box: Box) -> None:
    box.fake_zellij("my-own-notes [Created 5h ago] \n")
    result = box.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "DEFERRED" not in result.stdout
    assert "multiplexer=tmux" in box.host_info.read_text()


@pytest.mark.parametrize(
    "listing",
    [
        "demo [Created 14days ago] (EXITED - attach to resurrect)\n",
        "No active zellij sessions found.\n",
        "",
    ],
)
def test_exited_or_no_sessions_switch(box: Box, listing: str) -> None:
    box.fake_zellij(listing)
    result = box.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "DEFERRED" not in result.stdout
    assert box.launch.exists()


def test_a_broken_zellij_does_not_block_the_switch(box: Box) -> None:
    box.fake_zellij("", crash=True)
    result = box.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert box.launch.exists()


def test_a_host_already_on_tmux_skips_the_probe(box: Box) -> None:
    assert box.run().returncode == 0
    assert "multiplexer=tmux" in box.host_info.read_text()
    box.fake_zellij("demo [Created 2h ago] \n")  # a session appears later
    again = box.run()
    assert again.returncode == 0, again.stdout + again.stderr
    assert "DEFERRED" not in again.stdout  # the probe did not run: already switched
    assert "multiplexer=tmux" in box.host_info.read_text()


def test_the_switch_run_twice_changes_nothing_the_second_time(box: Box) -> None:
    box.fake_zellij("")
    box.legacy_files()
    assert box.run().returncode == 0
    second = box.run()
    assert second.returncode == 0, second.stdout + second.stderr
    assert _recap(second.stdout)["changed"] == 0, second.stdout


def test_legacy_zellij_files_go_only_when_unedited(box: Box) -> None:
    box.fake_zellij("")
    box.legacy_files()
    result = box.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (box.zellij_dir / "config.kdl").exists()
    assert not (box.zellij_dir / "layouts" / "minimal.kdl").exists()
    assert "the binary at" in result.stdout and "is unused" in result.stdout  # the note, by task name


def test_an_edited_zellij_config_is_kept_with_a_note(tmp_path: Path) -> None:
    box = Box(tmp_path / "box")
    box.fake_zellij("")
    box.legacy_files(LEGACY_CONFIG + b'theme "mine"\n')
    result = box.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert (box.zellij_dir / "config.kdl").read_bytes().endswith(b'theme "mine"\n')
    assert not (box.zellij_dir / "layouts" / "minimal.kdl").exists()  # the unedited one went
    assert "kept, not removed" in result.stdout


def test_the_macos_session_folder_goes_only_when_empty(tmp_path: Path) -> None:
    for content, kept in ((False, False), (True, True)):
        box = Box(tmp_path / f"box{content}")
        box.fake_zellij("")
        folder = box.home / ".local" / "state" / "remo" / "zellij"
        folder.mkdir()
        if content:
            (folder / "keep").write_text("x")
        assert box.run().returncode == 0
        assert folder.exists() is kept
        shutil.rmtree(box.root, ignore_errors=True)


def test_the_macos_session_folder_symlink_is_left_in_place(box: Box) -> None:
    box.fake_zellij("")
    target = box.root / "keep-zellij"
    target.mkdir()
    folder = box.home / ".local" / "state" / "remo" / "zellij"
    folder.symlink_to(target, target_is_directory=True)
    assert box.run().returncode == 0
    assert folder.is_symlink()
    assert target.is_dir()


def test_the_probe_filters_session_names_to_the_hosts_projects() -> None:
    text = (ANSIBLE_DIR / "tasks" / "multiplexer_switch_probe.yml").read_text()
    assert "failed_when: false" in text
    assert "grep -Fxf" in text  # only names that are projects
