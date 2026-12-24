"""The tmux role downloads remo's static tmux only after checking its pinned
SHA-256 (spec 033, FR-060/FR-061/FR-063/FR-065, hard invariant 14).

The role runs for real through ``ansible-playbook`` against localhost with
``connection: local``, a temp HOME, a ``file://`` tarball fixture built here and
``tmux_download_base`` pointed at it. Test digests are passed as extra vars,
because the defaults pin the published release's real digests (tasks.md T054),
which the fixture tarball does not match. A test pins that a pin which is not
a digest makes the role refuse to run, and another that the shipped pins
refuse a tarball that is not the published one.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import tarfile
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLES = REPO_ROOT / "ansible" / "roles"
RELEASE = "3.8-r1"


def _arch() -> str:
    return "aarch64" if platform.machine().lower() in {"aarch64", "arm64"} else "x86_64"


def _tarball(path: Path, *, tag: str = "ok") -> str:
    """A tmux release tarball with the members the build contract lists."""
    path.parent.mkdir(parents=True, exist_ok=True)
    members = {
        "bin/tmux": (f"#!/bin/sh\necho 'tmux 3.8 {tag}'\n".encode(), 0o755),
        "terminfo/t/tmux-256color": (b"terminfo\n", 0o644),
        "licenses/tmux-LICENSE": (b"ISC\n", 0o644),
    }
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, (data, mode) in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            info.mtime = 0
            tar.addfile(info, io.BytesIO(data))
    path.write_bytes(buffer.getvalue())
    return hashlib.sha256(buffer.getvalue()).hexdigest()


class Env:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.home = root / "home"
        self.home.mkdir()
        self.base = root / "dl"
        self.asset = self.base / f"tmux-{RELEASE}" / f"tmux-{RELEASE}-linux-{_arch()}.tar.gz"
        self.digest = _tarball(self.asset)
        self.scratch = root / "scratch"
        self.scratch.mkdir()

    def run(
        self,
        *,
        extra: dict[str, object] | None = None,
        digests: bool = True,
        local: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        ansible = shutil.which("ansible-playbook")
        if ansible is None:
            pytest.fail("ansible-playbook is required by this test and is not installed")
        variables: dict[str, object] = {
            "remo_user": os.environ.get("USER") or subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip(),
            "remo_scripts_home": str(self.home),
            "tmux_download_base": f"file://{self.base}",
            "ansible_become": False,
            "remo_local_install": local,
        }
        if digests:
            variables["tmux_sha256"] = {RELEASE: {"x86_64": self.digest, "aarch64": self.digest}}
        variables.update(extra or {})
        play = self.root / "play.yml"
        play.write_text(
            textwrap.dedent(
                """\
                - hosts: localhost
                  connection: local
                  gather_facts: true
                  gather_subset: [min]
                  roles:
                    - tmux
                """
            ),
            encoding="utf-8",
        )
        env = {
            **os.environ,
            "ANSIBLE_ROLES_PATH": str(ROLES),
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_LOCALHOST_WARNING": "0",
            "ANSIBLE_INVENTORY_UNPARSED_WARNING": "0",
            # As ansible/ansible.cfg does (and ansible-core 2.24 will by default):
            # facts reach the role only through ansible_facts.
            "ANSIBLE_INJECT_FACT_VARS": "False",
            "ANSIBLE_LOCAL_TEMP": str(self.root / "ansible-tmp"),
            "ANSIBLE_REMOTE_TEMP": str(self.root / "module-tmp"),
            "HOME": str(self.home),
            # The role's scratch folders land here, never in the shared /tmp.
            "TMPDIR": str(self.scratch),
        }
        env.pop("ANSIBLE_CONFIG", None)
        return subprocess.run(
            [ansible, "-i", "localhost,", str(play), "-e", json.dumps(variables)],
            capture_output=True,
            text=True,
            timeout=300,
            cwd=self.root,
            env=env,
            check=False,
        )

    @property
    def host_dir(self) -> Path:
        return self.home / ".local" / "share" / "remo" / "tmux" / RELEASE

    @property
    def tools_dir(self) -> Path:
        return self.home / ".local" / "share" / "remo" / "container-tools" / RELEASE


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def _changed(result: subprocess.CompletedProcess[str]) -> int:
    for line in result.stdout.splitlines():
        if "changed=" in line and "ok=" in line:
            return int(line.split("changed=")[1].split()[0])
    raise AssertionError(result.stdout)


def test_a_matching_digest_installs_the_host_build_and_the_container_tools(env: Env) -> None:
    r = env.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (env.host_dir / "bin" / "tmux").stat().st_mode & 0o111
    assert (env.host_dir / "terminfo" / "t" / "tmux-256color").exists()
    assert (env.host_dir / "licenses" / "tmux-LICENSE").exists()
    assert (env.host_dir / "VERSION").read_text().strip() == RELEASE
    assert (env.tools_dir / "tmux").stat().st_mode & 0o777 == 0o555
    assert (env.tools_dir / "terminfo" / "t" / "tmux-256color").exists()
    assert (env.tools_dir / "VERSION").read_text().strip() == RELEASE
    assert (env.tools_dir / "tmux.conf").read_text().startswith("# remo tmux configuration")
    assert (env.tools_dir / "remo-term").read_text().startswith("#!/bin/sh")
    assert (env.tools_dir / "remo-term").stat().st_mode & 0o777 == 0o555
    assert (env.tools_dir.parent / "CURRENT").read_text().strip() == RELEASE


def test_a_second_run_changes_nothing(env: Env) -> None:
    assert env.run().returncode == 0
    second = env.run()
    assert second.returncode == 0, second.stdout + second.stderr
    assert _changed(second) == 0, second.stdout


def test_a_digest_mismatch_fails_naming_both_digests_and_installs_nothing(env: Env) -> None:
    wrong = "0" * 64
    r = env.run(extra={"tmux_sha256": {RELEASE: {"x86_64": wrong, "aarch64": wrong}}})
    assert r.returncode != 0
    assert wrong in r.stdout
    assert env.digest in r.stdout  # the digest the file really has
    assert not env.host_dir.exists()
    assert not (env.tools_dir / "tmux").exists()
    # The refused download leaves no scratch folder behind.
    assert not list(env.scratch.glob("remo-tmux-*"))


def test_a_release_missing_from_the_pins_fails_naming_it(env: Env) -> None:
    r = env.run(extra={"tmux_sha256": {"3.7-r9": {"x86_64": env.digest, "aarch64": env.digest}}})
    assert r.returncode != 0
    assert RELEASE in r.stdout
    assert "digests are not set" in r.stdout
    assert not env.host_dir.exists()


@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
def test_a_release_with_only_one_pin_fails(env: Env, arch: str) -> None:
    r = env.run(extra={"tmux_sha256": {RELEASE: {arch: env.digest}}})
    assert r.returncode != 0
    assert "digests are not set" in r.stdout
    assert not env.host_dir.exists()
    assert not env.tools_dir.exists()


@pytest.mark.parametrize("arch", ["riscv64", ""])
def test_an_unsupported_or_unknown_architecture_fails_before_download(env: Env, arch: str) -> None:
    r = env.run(extra={"tmux_machine_architecture": arch})
    assert r.returncode != 0
    assert "Unsupported tmux architecture" in r.stdout
    assert "Download remo's tmux build" not in r.stdout
    assert not env.host_dir.exists()
    assert not env.tools_dir.exists()


def test_a_release_this_remo_does_not_list_is_refused(env: Env) -> None:
    r = env.run(extra={"tmux_release": "9.9-r1"})
    assert r.returncode != 0
    assert "9.9-r1" in r.stdout


def test_a_pin_that_is_not_a_digest_makes_the_role_fail_before_any_download(env: Env) -> None:
    # A release added without its digests (the state the defaults shipped in
    # until tasks.md T054): the role refuses, it never skips verification.
    unset = "TMUX-BUILD-DIGEST-NOT-SET-SEE-TASKS-T054"
    r = env.run(extra={"tmux_sha256": {RELEASE: {"x86_64": unset, "aarch64": unset}}})
    assert r.returncode != 0
    assert "remo's tmux build digests are not set; see specs/033-tmux-terminals/tasks.md T054" in r.stdout
    assert not env.host_dir.exists()
    assert not env.tools_dir.exists()


def test_the_shipped_pins_refuse_a_tarball_that_is_not_the_published_build(env: Env) -> None:
    # No test digests: the role's own defaults, which pin the published
    # release. The fixture tarball is a different file, so nothing installs.
    r = env.run(digests=False)
    assert r.returncode != 0
    assert env.digest in r.stdout
    assert not env.host_dir.exists()
    assert not env.tools_dir.exists()


def test_a_local_install_gets_the_container_tools_and_no_host_build(env: Env) -> None:
    r = env.run(local=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (env.home / ".local" / "share" / "remo" / "tmux").exists()
    assert (env.tools_dir / "tmux").exists()
    assert (env.tools_dir / "remo-term").exists()
    again = env.run(local=True)
    assert _changed(again) == 0, again.stdout


def test_prune_removes_a_host_build_only_when_no_record_names_it_and_keeps_container_tools(env: Env) -> None:
    share = env.home / ".local" / "share" / "remo"
    for name in ("3.7-r1", "3.6-r2"):
        for kind in ("tmux", "container-tools"):
            folder = share / kind / name
            folder.mkdir(parents=True)
            (folder / "VERSION").write_text(name)
    (share / "tmux" / "notes").mkdir()  # not a release folder: never touched
    state = env.home / ".local" / "state" / "remo" / "tmux"
    state.mkdir(parents=True)
    (state / "demo-12345678.tmux").write_text(f"{share}/tmux/3.6-r2/bin/tmux\n")
    r = env.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (share / "tmux" / "3.7-r1").exists()
    # Container tools stay: a dev container's server records its tmux inside the
    # container, where the host cannot see it (FR-063).
    assert (share / "container-tools" / "3.7-r1").exists()
    assert (share / "container-tools" / "3.6-r2").exists()
    assert (share / "tmux" / "3.6-r2").exists()  # a live server still runs from it
    assert (share / "tmux" / "notes").exists()
    assert (share / "container-tools" / RELEASE).exists()
    # The record goes (its server ended): the next run removes the folder.
    (state / "demo-12345678.tmux").unlink()
    assert env.run().returncode == 0
    assert not (share / "tmux" / "3.6-r2").exists()


def test_no_registered_variable_is_read_without_a_default() -> None:
    """Principle V: the role never reads .rc/.stdout/.stat of a registered result bare."""
    import re

    bare = re.compile(r"\b(?:\w+)\.(?:rc|stdout|stderr)\b(?!\s*\|\s*default)")
    for path in (REPO_ROOT / "ansible" / "roles" / "tmux" / "tasks").glob("*.yml"):
        for number, line in enumerate(path.read_text().splitlines(), 1):
            assert not bare.search(line), f"{path.name}:{number}: {line.strip()}"
