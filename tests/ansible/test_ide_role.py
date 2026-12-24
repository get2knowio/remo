"""The ide role installs code-server and Caddy only after checking their
pinned SHA-256 (spec 032, FR-060, FR-061; contracts/ide-artifacts.md).

The role runs for real through ``ansible-playbook`` against localhost with
``connection: local``, a temp HOME, ``file://`` release fixtures built here and
the download bases pointed at them. Test digests are passed as extra vars;
a test pins that the role refuses placeholder digests before any download.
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
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLES = REPO_ROOT / "ansible" / "roles"
CS = "4.150.0"
CADDY = "2.11.9"
PLACEHOLDER = "IDE-DIGEST-NOT-SET-SEE-TASKS-T040"


def _arch() -> str:
    return "aarch64" if platform.machine().lower() in {"aarch64", "arm64"} else "x86_64"


def _asset_arch() -> str:
    return {"x86_64": "amd64", "aarch64": "arm64"}[_arch()]


def _tarball(path: Path, members: dict[str, tuple[bytes, int]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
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
        top = f"code-server-{CS}-linux-{_asset_arch()}"
        self.cs_digest = _tarball(
            self.base / "cs" / f"v{CS}" / f"{top}.tar.gz",
            {
                f"{top}/bin/code-server": (b"#!/bin/sh\necho code-server\n", 0o755),
                f"{top}/lib/node": (b"node\n", 0o755),
                f"{top}/package.json": (b'{"version": "4.150.0"}\n', 0o644),
            },
        )
        self.caddy_digest = _tarball(
            self.base / "caddy" / f"v{CADDY}" / f"caddy_{CADDY}_linux_{_asset_arch()}.tar.gz",
            {"caddy": (b"#!/bin/sh\necho caddy\n", 0o755), "LICENSE": (b"Apache-2.0\n", 0o644)},
        )
        self.scratch = root / "scratch"
        self.scratch.mkdir()

    def pins(self, cs: str | None = None, caddy: str | None = None) -> dict[str, object]:
        cs = cs or self.cs_digest
        caddy = caddy or self.caddy_digest
        return {
            "code-server": {CS: {"x86_64": cs, "aarch64": cs}},
            "caddy": {CADDY: {"x86_64": caddy, "aarch64": caddy}},
        }

    def run(
        self,
        *,
        extra: dict[str, object] | None = None,
        digests: bool = True,
        roles: Path = ROLES,
    ) -> subprocess.CompletedProcess[str]:
        ansible = shutil.which("ansible-playbook")
        if ansible is None:
            pytest.fail("ansible-playbook is required by this test and is not installed")
        variables: dict[str, object] = {
            "remo_user": os.environ.get("USER")
            or subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip(),
            "remo_scripts_home": str(self.home),
            "ide_code_server_download_base": f"file://{self.base}/cs",
            "ide_caddy_download_base": f"file://{self.base}/caddy",
            "ansible_become": False,
        }
        if digests:
            variables["ide_sha256"] = self.pins()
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
                    - ide
                """
            ),
            encoding="utf-8",
        )
        env = {
            **os.environ,
            "ANSIBLE_ROLES_PATH": str(roles),
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_LOCALHOST_WARNING": "0",
            "ANSIBLE_INVENTORY_UNPARSED_WARNING": "0",
            # As ansible/ansible.cfg does (and ansible-core 2.24 will by default):
            # facts reach the role only through ansible_facts.
            "ANSIBLE_INJECT_FACT_VARS": "False",
            "ANSIBLE_LOCAL_TEMP": str(self.root / "ansible-tmp"),
            "ANSIBLE_REMOTE_TEMP": str(self.root / "module-tmp"),
            "HOME": str(self.home),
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
    def ide(self) -> Path:
        return self.home / ".local" / "share" / "remo" / "ide"

    @property
    def cs_dir(self) -> Path:
        return self.ide / "code-server" / f"{CS}-{_arch()}"

    @property
    def caddy_dir(self) -> Path:
        return self.ide / "caddy" / f"{CADDY}-{_arch()}"


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def _changed(result: subprocess.CompletedProcess[str]) -> int:
    for line in result.stdout.splitlines():
        if "changed=" in line and "ok=" in line:
            return int(line.split("changed=")[1].split()[0])
    raise AssertionError(result.stdout)


def test_matching_digests_install_both_artifacts_the_helper_and_the_extension(env: Env) -> None:
    r = env.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (env.cs_dir / "bin" / "code-server").stat().st_mode & 0o111
    assert (env.cs_dir / "lib" / "node").exists()
    assert (env.cs_dir / "VERSION").read_text().strip() == CS
    assert (env.caddy_dir / "caddy").stat().st_mode & 0o111
    assert (env.caddy_dir / "VERSION").read_text().strip() == CADDY
    assert not list(env.ide.glob("*/*.partial"))
    helper = env.ide / "door" / "remo_ide_door.py"
    assert helper.read_bytes() == (ROLES / "ide" / "files" / "remo_ide_door.py").read_bytes()
    assert helper.stat().st_mode & 0o777 == 0o755
    vsix = env.ide / "extension" / "remo-terminals.vsix"
    with zipfile.ZipFile(vsix) as zf:
        assert "extension/extension.js" in zf.namelist()
        assert (
            zf.read("extension/sync.js")
            == (ROLES / "ide" / "files" / "remo-terminals" / "sync.js").read_bytes()
        )
    assert (env.ide / "CURRENT").read_text() == f"{CS} {CADDY}\n"
    assert not list(env.scratch.glob("remo-ide-*"))


def test_a_second_run_changes_nothing(env: Env) -> None:
    assert env.run().returncode == 0
    second = env.run()
    assert second.returncode == 0, second.stdout + second.stderr
    assert _changed(second) == 0, second.stdout


def test_a_changed_extension_source_is_packed_again(env: Env) -> None:
    assert env.run().returncode == 0
    src = env.ide / "extension" / "src" / "sync.js"
    src.write_text("// tampered\n")
    r = env.run()
    assert r.returncode == 0, r.stdout + r.stderr
    with zipfile.ZipFile(env.ide / "extension" / "remo-terminals.vsix") as zf:
        assert (
            zf.read("extension/sync.js")
            == (ROLES / "ide" / "files" / "remo-terminals" / "sync.js").read_bytes()
        )


def test_a_package_left_stale_by_an_interrupted_run_is_packed_again(env: Env) -> None:
    # An upgrade copies new extension sources, then the run stops before the
    # pack (here: the pack fails; in the field, a dropped connection). The
    # next run copies nothing new, so it must still see that the package is
    # older than its sources rather than keep it for good.
    roles = env.root / "roles"
    shutil.copytree(ROLES / "ide", roles / "ide")
    assert env.run(roles=roles).returncode == 0
    upgraded = b"// remo-terminals, next release\n"
    (roles / "ide" / "files" / "remo-terminals" / "sync.js").write_bytes(upgraded)
    blocker = env.ide / "extension" / "remo-terminals.vsix.part"
    blocker.mkdir()
    assert env.run(roles=roles).returncode != 0
    blocker.rmdir()
    r = env.run(roles=roles)
    assert r.returncode == 0, r.stdout + r.stderr
    with zipfile.ZipFile(env.ide / "extension" / "remo-terminals.vsix") as zf:
        assert zf.read("extension/sync.js") == upgraded


@pytest.mark.parametrize("which", ["code-server", "caddy"])
def test_a_digest_mismatch_fails_naming_both_digests_and_leaves_nothing(
    env: Env, which: str
) -> None:
    wrong = "0" * 64
    pins = env.pins(cs=wrong) if which == "code-server" else env.pins(caddy=wrong)
    real = env.cs_digest if which == "code-server" else env.caddy_digest
    r = env.run(extra={"ide_sha256": pins})
    assert r.returncode != 0
    assert wrong in r.stdout
    assert real in r.stdout  # the digest the file really has
    folder = env.cs_dir if which == "code-server" else env.caddy_dir
    assert not folder.exists()
    assert not folder.with_name(folder.name + ".partial").exists()
    assert not list(env.scratch.glob("remo-ide-*"))


def test_placeholder_pins_fail_before_any_download(env: Env) -> None:
    # The shipped pins are real since T040; a release that ever ships a
    # placeholder again must be refused before any download.
    placeholder = {
        "code-server": {CS: {"x86_64": PLACEHOLDER, "aarch64": PLACEHOLDER}},
        "caddy": {CADDY: {"x86_64": PLACEHOLDER, "aarch64": PLACEHOLDER}},
    }
    r = env.run(extra={"ide_sha256": placeholder})
    assert r.returncode != 0
    assert "The editor's artifact digests are not set" in r.stdout
    assert "tasks.md T040" in r.stdout
    assert "Download the release" not in r.stdout
    assert not env.ide.exists()


@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
def test_one_missing_pin_fails_for_both_architectures(env: Env, arch: str) -> None:
    pins = env.pins()
    del pins["caddy"][CADDY][arch]  # type: ignore[index]
    r = env.run(extra={"ide_sha256": pins})
    assert r.returncode != 0
    assert f"caddy {CADDY}" in r.stdout
    assert not env.ide.exists()


def test_a_version_without_pins_fails_naming_it(env: Env) -> None:
    r = env.run(extra={"ide_code_server_version": "9.9.9"})
    assert r.returncode != 0
    assert "code-server 9.9.9" in r.stdout
    assert not env.ide.exists()


@pytest.mark.parametrize("arch", ["riscv64", ""])
def test_an_unsupported_architecture_fails_before_download(env: Env, arch: str) -> None:
    r = env.run(extra={"ide_machine_architecture": arch})
    assert r.returncode != 0
    assert "Unsupported editor architecture" in r.stdout
    assert not env.ide.exists()


def test_an_installed_version_folder_is_never_replaced(env: Env) -> None:
    # FR-061: a running editor's folder stays as it is, whatever the download.
    env.cs_dir.mkdir(parents=True)
    (env.cs_dir / "VERSION").write_text(f"{CS}\n")
    (env.cs_dir / "in-use").write_text("running\n")
    r = env.run(extra={"ide_sha256": env.pins(cs="1" * 64)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert (env.cs_dir / "in-use").read_text() == "running\n"
    assert not (env.cs_dir / "bin").exists()


def test_an_incomplete_folder_is_installed_again(env: Env) -> None:
    env.cs_dir.mkdir(parents=True)
    (env.cs_dir / "leftover").write_text("x")
    r = env.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (env.cs_dir / "leftover").exists()
    assert (env.cs_dir / "VERSION").exists()


def test_no_registered_variable_is_read_without_a_default() -> None:
    """Principle V: the role never reads .rc/.stdout/.stat/.changed of a registered result bare."""
    import re

    bare = re.compile(
        r"\b(?:ide_\w+)\.(?:rc|stdout|stderr|stat\.\w+|changed|path)\b(?!\s*\|\s*default)"
    )
    for path in (ROLES / "ide" / "tasks").glob("*.yml"):
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if "is defined" in line:
                continue
            assert not bare.search(line), f"{path.name}:{number}: {line.strip()}"


# ---- slices 2 and 3: the door's configuration, the bridge, local machines ----


def _active(text: str) -> str:
    """A Caddyfile without its comments."""
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


def test_a_remote_host_gets_a_unix_socket_door_and_the_bridge(env: Env) -> None:
    r = env.run()
    assert r.returncode == 0, r.stdout + r.stderr
    door_state = env.home / ".local" / "state" / "remo" / "ide" / "door"
    config = _active((env.ide / "Caddyfile").read_text())
    assert f"bind unix/{door_state}/door.sock|0600" in config
    assert "http:// {" in config
    assert "127.0.0.1" not in config and ":__REMO_IDE_PORT__" not in config
    assert f"reverse_proxy unix/{door_state}/auth.sock" in config
    assert not (env.ide / "Caddyfile.loopback").exists()  # only a local machine has a loopback door
    bridge = env.ide / "door" / "remo_ide_bridge.py"
    assert bridge.read_bytes() == (ROLES / "ide" / "files" / "remo_ide_bridge.py").read_bytes()
    assert bridge.stat().st_mode & 0o777 == 0o755


def test_a_local_machine_gets_a_loopback_door_and_downloads_no_caddy(env: Env) -> None:
    r = env.run(
        extra={
            "remo_local_install": True,
            "ide_sha256": {"code-server": env.pins()["code-server"], "caddy": {}},
        }
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert (env.cs_dir / "VERSION").exists()
    assert not env.caddy_dir.exists()
    assert not any((env.ide / "caddy").iterdir())  # nothing of Caddy was downloaded or unpacked
    assert (
        r.stdout.count("Download the release and check its pinned digest") == 1
    )  # code-server only
    assert (env.ide / "CURRENT").read_text() == f"{CS} detected\n"
    loop = _active((env.ide / "Caddyfile.loopback").read_text())
    assert "http://:__REMO_IDE_PORT__ {" in loop and "\tbind 127.0.0.1\n" in loop
    assert "unix/" in loop  # the door's own sockets stay unix sockets
    assert "bind unix/" not in loop
    unix = _active((env.ide / "Caddyfile").read_text())
    assert "bind unix/" in unix and "127.0.0.1" not in unix


def test_a_local_machine_still_refuses_a_code_server_without_a_pin(env: Env) -> None:
    r = env.run(extra={"remo_local_install": True, "ide_sha256": {"code-server": {}, "caddy": {}}})
    assert r.returncode != 0
    assert "code-server" in r.stdout and not env.ide.exists()


def test_the_door_configuration_is_unchanged_by_a_second_run(env: Env) -> None:
    assert env.run().returncode == 0
    before = (env.ide / "Caddyfile").read_bytes()
    second = env.run()
    assert second.returncode == 0 and _changed(second) == 0
    assert (env.ide / "Caddyfile").read_bytes() == before
