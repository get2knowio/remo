"""Pure pieces of a project move: ids, parsing, comparison, stage decisions (spec 041)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from remo_cli.core.project_move import (
    MOVE_ID_RE,
    Decision,
    HostMoveState,
    MalformedHostAnswer,
    Manifest,
    decide_stage,
    describe_difference,
    human_bytes,
    new_move_id,
    space_needed,
    stale_name_form,
)

DIGEST = "a" * 64


def _state(**kw: Any) -> HostMoveState:
    payload: dict[str, Any] = {
        "name": "app", "project": None, "live": False, "terminals": 0, "container_running": False,
        "running_jobs": [], "has_devcontainer": False, "git": "none", "estimate_bytes": None,
        "estimate_files": None, "dest": "/p/app", "dest_exists": False, "free_bytes": 10,
        "docker": False, "runtime": "deacon", "runtime_present": True, "incoming": None,
        "retired": None, "staging": [],
    }
    payload.update(kw)
    return HostMoveState.from_payload(payload)


HERE = {"path": "/p/app", "source": "dir", "status": "ok"}
MISSING = {"path": "/p/app", "source": "index", "status": "missing"}
INCOMING = {"move_id": "20261217T101500Z-1a2b3c4d", "from": "laptop", "include_ignored": True}


def test_move_id_shape():
    move_id = new_move_id(datetime(2026, 12, 17, 10, 15, tzinfo=UTC))
    assert MOVE_ID_RE.match(move_id)
    assert move_id.startswith("20261217T101500Z-")
    assert new_move_id() != new_move_id()


@pytest.mark.parametrize(
    ("source", "dest", "decision"),
    [
        (HERE, None, Decision.FRESH),
        (HERE, HERE, Decision.COLLISION),
        (HERE, MISSING, Decision.COLLISION),
        (None, HERE, Decision.ON_DESTINATION),
        (None, None, Decision.NOT_FOUND),
        (MISSING, None, Decision.NOT_FOUND),
    ],
)
def test_decisions_without_an_incoming_record(source, dest, decision):
    assert decide_stage(_state(project=source), _state(project=dest)) is decision


def test_decisions_with_an_incoming_record():
    dest = _state(project=HERE, incoming=INCOMING)
    assert dest.incoming is not None and dest.incoming.include_ignored and dest.incoming.detail == "laptop"
    assert decide_stage(_state(project=HERE), dest) is Decision.FINISH_RETIRE
    assert decide_stage(_state(project=None), dest) is Decision.ALREADY_MOVED
    assert decide_stage(_state(project=MISSING), dest) is Decision.ALREADY_MOVED


def test_a_checkout_put_back_after_its_move_retired_it_is_a_collision():
    """The source retired its copy for this very move, yet lists NAME again: a
    restored backup or a new checkout, not the half of an interrupted move."""
    dest = _state(project=HERE, incoming=INCOMING)
    put_back = _state(project=HERE, retired={"move_id": INCOMING["move_id"], "backup": "/p/.remo-backup.app.x"})
    assert decide_stage(put_back, dest) is Decision.COLLISION
    older = _state(project=HERE, retired={"move_id": "20261101T000000Z-00000000", "backup": ""})
    assert decide_stage(older, dest) is Decision.FINISH_RETIRE


def test_git_lfs_fields_are_read_and_optional():
    """#368: older host tools say nothing about Git LFS (None, not False)."""
    assert (_state().lfs, _state().git_lfs) == (None, None)
    state = _state(lfs=True, git_lfs=False)
    assert (state.lfs, state.git_lfs) == (True, False)


def test_retired_record_parses():
    state = _state(retired={"move_id": INCOMING["move_id"], "backup": "/p/.remo-backup.app.x"})
    assert state.retired is not None and state.retired.detail == "/p/.remo-backup.app.x"


@pytest.mark.parametrize(
    "bad",
    [
        {"live": "yes"},
        {"terminals": "3"},
        {"terminals": True},
        {"running_jobs": "x"},
        {"project": "x"},
        {"incoming": {"from": "x"}},
        {"name": None},
        {"lfs": "yes"},
        {"git_lfs": 1},
    ],
)
def test_malformed_state(bad):
    with pytest.raises(MalformedHostAnswer):
        _state(**bad)


def _manifest(**kw: Any) -> Manifest:
    payload: dict[str, Any] = {
        "files": 3, "bytes": 30, "digest": DIGEST,
        "git": {"head": "refs/heads/main:abc", "refs_digest": "r", "status_digest": "s"},
    }
    payload.update(kw)
    return Manifest.from_payload(payload)


def test_identical_manifests_match_whatever_the_byte_estimate():
    assert describe_difference(_manifest(), _manifest(bytes=99)) is None


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"files": 2}, "2 files"),
        ({"digest": "b" * 64}, "contents"),
        ({"git": None}, "not"),
        ({"git": {"head": "refs/heads/other:abc", "refs_digest": "r", "status_digest": "s"}}, "branch or commit"),
        ({"git": {"head": "refs/heads/main:abc", "refs_digest": "x", "status_digest": "s"}}, "stash"),
        ({"git": {"head": "refs/heads/main:abc", "refs_digest": "r", "status_digest": "x"}}, "status"),
    ],
)
def test_each_difference_is_named(change, says):
    assert says in (describe_difference(_manifest(), _manifest(**change)) or "")


@pytest.mark.parametrize("bad", [{"digest": "short"}, {"files": "3"}, {"git": {"head": 1}}, {"git": "x"}, {"names": 1}])
def test_malformed_manifest(bad):
    with pytest.raises(MalformedHostAnswer):
        _manifest(**bad)


def test_the_name_form_is_read_and_optional():
    assert _manifest(names="nfc").names == "nfc"
    assert _manifest().names is None  # host tools from before names were normalised (#369)


def test_a_host_that_compares_names_the_old_way_is_named_when_digests_differ():
    """Old host tools hash a name byte for byte, new ones in NFC (#369): for a
    tree with a name not in NFC they disagree, and the mismatch must say so
    instead of reading as a corrupt copy."""
    new, old = _manifest(names="nfc"), _manifest(digest="b" * 64)
    assert stale_name_form(new, old) == "copy"
    assert stale_name_form(old, new) == "source"
    assert "Unicode spelling" in (describe_difference(new, old) or "")
    # Same digest: nothing to explain. Same form: a real difference.
    assert stale_name_form(new, _manifest()) is None
    assert describe_difference(new, _manifest()) is None
    assert stale_name_form(new, _manifest(names="nfc", digest="b" * 64)) is None
    assert describe_difference(new, _manifest(names="nfc", digest="b" * 64)) == (
        "file contents, executable bits or symlink targets differ"
    )


def test_space_and_sizes():
    assert space_needed(None) is None
    assert space_needed(1000) == 1100
    assert human_bytes(None) == "unknown"
    assert human_bytes(512) == "512 B"
    assert human_bytes(2048) == "2.0 KB"
    assert human_bytes(5 * 1024**3) == "5.0 GB"
