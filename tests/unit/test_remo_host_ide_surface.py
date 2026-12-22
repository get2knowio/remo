"""remo-host's browser-editor surface (spec 032): the additive ``ide`` capability
and operations, the ``ide`` dispatch, and the ``projects delete`` clean-up hook.

remo-host stays the one protocol surface; ``remo-ide`` does the work (its own
behaviour is tested in ``test_remo_ide_host.py``).  Here ``remo-ide`` is a
recording stand-in, so only the wiring is under test.
"""

from __future__ import annotations

import json
import platform
from pathlib import Path

import pytest

from tests.unit.test_ansible_templates import (
    BASH,
    _install_lib,
    _render_remo_host,
    _run_remo_host,
)

pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available in this sandbox")

IDE_OPS = (
    "ide.list",
    "ide.status",
    "ide.enable",
    "ide.open",
    "ide.stop",
    "ide.logout",
    "ide.workspace",
)


def _host(tmp_path: Path, *, with_ide_parts: bool, with_remo_ide: bool = True) -> Path:
    projects = tmp_path / "projects"
    projects.mkdir(exist_ok=True)
    script = tmp_path / "remo-host"
    script.write_text(_render_remo_host(str(projects), devcontainer_cli_bin="deacon"))
    script.chmod(0o755)
    _install_lib(tmp_path)
    home = tmp_path / "home"
    if with_ide_parts:
        ide = home / ".local" / "share" / "remo" / "ide"
        arch = "aarch64" if platform.machine().lower() in {"aarch64", "arm64"} else "x86_64"
        cs = ide / "code-server" / f"4.0.0-{arch}"
        (cs / "bin").mkdir(parents=True)
        (cs / "bin" / "code-server").write_text("#!/bin/sh\n")
        (cs / "bin" / "code-server").chmod(0o755)
        (cs / "VERSION").write_text("4.0.0\n")
        caddy = ide / "caddy" / f"2.0.0-{arch}"
        caddy.mkdir(parents=True)
        (caddy / "caddy").write_text("#!/bin/sh\n")
        (caddy / "caddy").chmod(0o755)
        (caddy / "VERSION").write_text("2.0.0\n")
        (ide / "door").mkdir()
        (ide / "door" / "remo_ide_door.py").write_text("")
        (ide / "CURRENT").write_text("4.0.0 2.0.0\n")
    if with_remo_ide:
        stand_in = tmp_path / "remo-ide"
        stand_in.write_text(
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "' + str(tmp_path / "ide.calls") + '"\nexit 0\n'
        )
        stand_in.chmod(0o755)
    return script


def _capabilities(tmp_path: Path, script: Path) -> dict:
    result = _run_remo_host(script, tmp_path, "capabilities", "--json")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_capabilities_advertise_the_editor_when_its_parts_are_installed(tmp_path: Path) -> None:
    caps = _capabilities(tmp_path, _host(tmp_path, with_ide_parts=True))
    assert caps["ide"] is True
    for op in IDE_OPS:
        assert op in caps["operations"]
    assert caps["protocol_version"] == 1  # additive: the protocol version does not move


def test_capabilities_omit_the_editor_when_it_is_not_installed(tmp_path: Path) -> None:
    caps = _capabilities(tmp_path, _host(tmp_path, with_ide_parts=False))
    assert caps["ide"] is False
    assert not any(op.startswith("ide.") for op in caps["operations"])
    assert "projects.delete" in caps["operations"]  # nothing else moved


@pytest.mark.parametrize("verb", ["list", "status", "enable", "open", "stop", "logout"])
def test_ide_verbs_are_handed_to_remo_ide(tmp_path: Path, verb: str) -> None:
    script = _host(tmp_path, with_ide_parts=True)
    result = _run_remo_host(script, tmp_path, "ide", verb, "--project", "alpha", "--json")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "ide.calls").read_text().strip() == f"{verb} --project alpha --json"


def test_ide_without_a_verb_is_a_usage_error(tmp_path: Path) -> None:
    result = _run_remo_host(_host(tmp_path, with_ide_parts=True), tmp_path, "ide")
    assert result.returncode == 2 and "usage" in result.stderr
    assert result.stdout == ""


def test_an_unknown_ide_verb_is_exit_4(tmp_path: Path) -> None:
    result = _run_remo_host(_host(tmp_path, with_ide_parts=True), tmp_path, "ide", "frobnicate")
    assert result.returncode == 4 and "unsupported subcommand" in result.stderr
    assert not (tmp_path / "ide.calls").exists()


def test_forget_is_not_a_protocol_verb(tmp_path: Path) -> None:
    # `forget` is remo-host's own internal call (`projects delete`, `move retire`), never offered.
    result = _run_remo_host(_host(tmp_path, with_ide_parts=True), tmp_path, "ide", "forget")
    assert result.returncode == 4
    assert not (tmp_path / "ide.calls").exists()


def test_ide_where_remo_ide_is_absent_is_exit_4(tmp_path: Path) -> None:
    script = _host(tmp_path, with_ide_parts=False, with_remo_ide=False)
    result = _run_remo_host(script, tmp_path, "ide", "open", "--project", "a", "--json")
    assert result.returncode == 4 and "not installed" in result.stderr
    assert result.stdout == ""


def test_projects_delete_forgets_the_editors_leftovers(tmp_path: Path) -> None:
    script = _host(tmp_path, with_ide_parts=True)
    (tmp_path / "projects" / "alpha").mkdir()
    result = _run_remo_host(script, tmp_path, "projects", "delete", "--project", "alpha", "--json")
    assert result.returncode == 0, result.stderr
    assert "forget --project alpha" in (tmp_path / "ide.calls").read_text()


def test_projects_delete_without_remo_ide_still_deletes(tmp_path: Path) -> None:
    script = _host(tmp_path, with_ide_parts=False, with_remo_ide=False)
    (tmp_path / "projects" / "alpha").mkdir()
    result = _run_remo_host(script, tmp_path, "projects", "delete", "--project", "alpha", "--json")
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "projects" / "alpha").exists()


def test_a_failing_forget_does_not_fail_the_delete(tmp_path: Path) -> None:
    script = _host(tmp_path, with_ide_parts=True)
    (tmp_path / "remo-ide").write_text("#!/bin/sh\nexit 9\n")
    (tmp_path / "projects" / "alpha").mkdir()
    result = _run_remo_host(script, tmp_path, "projects", "delete", "--project", "alpha", "--json")
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "projects" / "alpha").exists()


@pytest.mark.parametrize("verb", ["launch", "watch"])
def test_the_launchers_internal_verbs_are_not_protocol_verbs(tmp_path: Path, verb: str) -> None:
    # An editor's supervisor and its watchdog are started by remo-ide itself (#373).
    result = _run_remo_host(_host(tmp_path, with_ide_parts=True), tmp_path, "ide", verb)
    assert result.returncode == 4
    assert not (tmp_path / "ide.calls").exists()
