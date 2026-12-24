"""The connector-side exposure editor (issue #210), run exactly as the
connector runs it: its text piped on stdin to ``python3 -I -`` with the
operation, state directory, host and project as arguments — here against a
temporary state directory instead of ``/var/lib/remo-connector``."""

from __future__ import annotations

import json
import os
import pwd
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from ansible.plugins.filter.core import to_nice_json

from remo_cli.providers.connector import exposure_edit_script

RUN_AS = pwd.getpwuid(os.getuid()).pw_name


def _role_text(exposures: list[dict]) -> str:
    """What the enrollment role writes: the same filter, the same document."""
    return to_nice_json({"version": 1, "exposures": exposures})


@pytest.fixture
def state(tmp_path: Path) -> Path:
    d = tmp_path / "remo-connector"
    d.mkdir(mode=0o700)
    (d / "connector.json").write_text(json.dumps({"version": 1, "run_as_user": RUN_AS}))
    (d / "registry.json").write_text(
        json.dumps(
            {
                "version": 2,
                "hosts": [
                    {"type": "ssh", "name": "lab", "host": "localhost"},
                    {"type": "ssh", "name": "proxmox-1/dev", "host": "10.0.0.20"},
                ],
            }
        )
    )
    exposure = d / "exposure.json"
    exposure.write_text(_role_text([{"host": "lab", "projects": ["blog", "remo"]}]))
    exposure.chmod(0o600)
    return d


def _run(*args: str) -> tuple[int, dict]:
    result = subprocess.run(
        [sys.executable, "-I", "-", *args],
        input=exposure_edit_script(),
        capture_output=True,
        text=True,
        check=False,
        cwd="/",
    )
    lines = result.stdout.splitlines()
    assert len(lines) == 1, f"expected one JSON line, got {result.stdout!r} / {result.stderr!r}"
    return result.returncode, json.loads(lines[0])


def test_expose_adds_the_pair_atomically_as_the_role_writes_it(state: Path) -> None:
    before = (state / "exposure.json").stat().st_ino
    rc, doc = _run("expose", str(state), "proxmox-1/dev", "api")
    assert rc == 0
    assert doc["outcome"] == "exposed" and doc["changed"] is True
    expected = [
        {"host": "lab", "projects": ["blog", "remo"]},
        {"host": "proxmox-1/dev", "projects": ["api"]},
    ]
    assert doc["exposures"] == expected
    path = state / "exposure.json"
    assert path.read_text() == _role_text(expected)
    info = path.stat()
    assert stat.S_IMODE(info.st_mode) == 0o600
    assert info.st_uid == pwd.getpwnam(RUN_AS).pw_uid
    assert info.st_ino != before, "written in place instead of renamed over"
    assert sorted(p.name for p in state.iterdir()) == [
        "connector.json",
        "exposure.json",
        "registry.json",
    ], "a temp or lock file was left behind"


def test_expose_another_project_on_an_exposed_host_keeps_projects_sorted(state: Path) -> None:
    rc, doc = _run("expose", str(state), "lab", "api")
    assert rc == 0 and doc["outcome"] == "exposed"
    assert doc["exposures"] == [{"host": "lab", "projects": ["api", "blog", "remo"]}]


def test_expose_already_exposed_writes_nothing(state: Path) -> None:
    path = state / "exposure.json"
    before = (path.read_text(), path.stat().st_ino, path.stat().st_mtime_ns)
    rc, doc = _run("expose", str(state), "lab", "remo")
    assert rc == 0
    assert doc["outcome"] == "already-exposed" and doc["changed"] is False
    assert (path.read_text(), path.stat().st_ino, path.stat().st_mtime_ns) == before


def test_unexpose_removes_the_pair(state: Path) -> None:
    rc, doc = _run("unexpose", str(state), "lab", "blog")
    assert rc == 0 and doc["outcome"] == "unexposed" and doc["changed"] is True
    assert (state / "exposure.json").read_text() == _role_text(
        [{"host": "lab", "projects": ["remo"]}]
    )


def test_unexpose_the_last_project_drops_the_host(state: Path) -> None:
    _run("unexpose", str(state), "lab", "blog")
    rc, doc = _run("unexpose", str(state), "lab", "remo")
    assert rc == 0 and doc["exposures"] == []
    assert (state / "exposure.json").read_text() == _role_text([])


@pytest.mark.parametrize(("host", "project"), [("lab", "nope"), ("ghost", "remo")])
def test_unexpose_absent_pair_writes_nothing(state: Path, host: str, project: str) -> None:
    path = state / "exposure.json"
    before = (path.read_text(), path.stat().st_ino)
    rc, doc = _run("unexpose", str(state), host, project)
    assert rc == 0
    assert doc["outcome"] == "not-exposed" and doc["changed"] is False
    assert (path.read_text(), path.stat().st_ino) == before


def test_expose_host_missing_from_connector_registry_is_refused(state: Path) -> None:
    path = state / "exposure.json"
    before = path.read_text()
    rc, doc = _run("expose", str(state), "elsewhere", "remo")
    assert rc == 3
    assert doc["refused"]["code"] == "host-not-in-registry"
    assert path.read_text() == before


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "[]",
        json.dumps({"version": 2, "exposures": []}),
        json.dumps({"version": 1, "exposures": {"lab": ["remo"]}}),
        json.dumps({"version": 1, "exposures": ["lab"]}),
        json.dumps({"version": 1, "exposures": [{"host": "lab", "projects": "remo"}]}),
        json.dumps({"version": 1, "exposures": [{"projects": ["remo"]}]}),
        json.dumps(
            {
                "version": 1,
                "exposures": [
                    {"host": "lab", "projects": ["remo"]},
                    {"host": "lab", "projects": ["blog"]},
                ],
            }
        ),
    ],
)
@pytest.mark.parametrize("op", ["expose", "unexpose"])
def test_invalid_exposure_file_is_refused_and_never_overwritten(
    state: Path, content: str, op: str
) -> None:
    path = state / "exposure.json"
    path.write_text(content)
    rc, doc = _run(op, str(state), "lab", "api" if op == "expose" else "remo")
    assert rc == 3
    assert doc["refused"]["code"] == "exposure-invalid"
    assert path.read_text() == content


def test_missing_exposure_file_is_refused_not_created(state: Path) -> None:
    (state / "exposure.json").unlink()
    rc, doc = _run("expose", str(state), "lab", "remo")
    assert rc == 3
    assert doc["refused"]["code"] == "exposure-missing"
    assert not (state / "exposure.json").exists()


def test_exposure_path_that_is_not_a_regular_file_is_refused(state: Path) -> None:
    (state / "exposure.json").unlink()
    (state / "exposure.json").mkdir()
    rc, doc = _run("expose", str(state), "lab", "remo")
    assert rc == 3
    assert doc["refused"]["code"] == "exposure-invalid"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: (d / "connector.json").unlink(),
        lambda d: (d / "connector.json").write_text("{broken"),
        lambda d: (d / "connector.json").write_text(json.dumps({"version": 1})),
        lambda d: (d / "connector.json").write_text(
            json.dumps({"version": 1, "run_as_user": "no-such-user-remo-test"})
        ),
    ],
    ids=["missing", "not-json", "no-run-as-user", "unknown-run-as-user"],
)
def test_not_enrolled_connector_is_refused(state: Path, mutate) -> None:
    mutate(state)
    path = state / "exposure.json"
    before = path.read_text()
    rc, doc = _run("expose", str(state), "lab", "api")
    assert rc == 3
    assert doc["refused"]["code"] == "not-enrolled"
    assert path.read_text() == before


def test_missing_state_dir_is_not_enrolled(tmp_path: Path) -> None:
    rc, doc = _run("expose", str(tmp_path / "absent"), "lab", "remo")
    assert rc == 3
    assert doc["refused"]["code"] == "not-enrolled"


def test_unreadable_connector_registry_is_refused(state: Path) -> None:
    (state / "registry.json").write_text("{nope")
    rc, doc = _run("expose", str(state), "lab", "api")
    assert rc == 3
    assert doc["refused"]["code"] == "registry-unreadable"


def test_usage_errors_exit_2_with_one_json_line(state: Path) -> None:
    rc, doc = _run("expose", str(state), "lab")
    assert rc == 2 and doc["refused"]["code"] == "usage"
    rc, doc = _run("rename", str(state), "lab", "remo")
    assert rc == 2 and doc["refused"]["code"] == "usage"


def test_script_imports_only_the_standard_library() -> None:
    """It runs under the connector's system python3, where remo_cli and
    third-party packages are not importable."""
    text = exposure_edit_script()
    assert "remo_cli" not in text.split('"""', 2)[2]
    for line in text.splitlines():
        if line.startswith(("import ", "from ")):
            module = line.split()[1].split(".")[0]
            assert module in sys.stdlib_module_names or module == "__future__", line


def test_script_parses_as_python_3_9() -> None:
    """Debian 11's system python3 is 3.9; the script must not need newer syntax."""
    import ast

    ast.parse(exposure_edit_script(), feature_version=(3, 9))
