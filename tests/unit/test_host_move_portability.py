"""A project move between Linux and macOS hosts (#369, spec 041).

The move verbs run with whatever hashing tool, tar and du the host has: GNU
sha256sum, tar and du on Linux; shasum (or a BSD sha256sum), bsdtar and BSD du
on macOS. These tests pin what a move between the two depends on, on whichever
platform they run (CI runs them on Linux and on a real macOS runner whose GNU
tar is hidden):

- the manifest digest is one platform-independent definition, recomputed here
  in Python, so a Linux manifest and a macOS manifest of the same tree agree;
  it must not depend on how the hashing tool spells odd file names;
- a stream packed by one tar implementation (including bsdtar's xattr pax
  headers) unpacks with the other, and a Mac never adds AppleDouble ``._``
  entries;
- two names a case- or normalisation-insensitive filesystem folds together are
  refused by verification, never silently merged;
- the disk-space estimate and free space come out of BSD du and df too.
"""

from __future__ import annotations

import base64
import hashlib
import io
import os
import shutil
import subprocess
import tarfile
import unicodedata
from pathlib import Path

import pytest

from remo_cli.core.project_move import Manifest, describe_difference
from tests.unit.test_host_move_verbs import MOVE_ID, Host

BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None or shutil.which("git") is None, reason="bash and git required")

# Names whose spelling hashing tools disagree on: GNU sha256sum escapes "\",
# newline and (coreutils 9) carriage return and prefixes the line with "\";
# Perl shasum escapes "\" and newline only; a tool that escapes nothing prints a
# newline in a name as a line break.
ODD_NAMES = [
    "back\\slash.txt",
    "new\nline.txt",
    "carriage\rreturn.txt",
    "tab\tname.txt",
    "-starts-with-dash.txt",
    "with space.txt",
    "\\leading-backslash",
    "ünïcödé.txt",
]


def _sha256_tool() -> list[str]:
    for candidate in (["sha256sum"], ["shasum", "-a", "256"]):
        found = shutil.which(candidate[0])
        if found:
            return [found, *candidate[1:]]
    raise AssertionError("no SHA-256 tool (sha256sum or shasum) on this host")


def _records(root: Path) -> list[bytes]:
    """The manifest's records for ROOT, one per file or symlink, in C order."""
    paths: list[bytes] = []
    for dirpath, dirnames, filenames in os.walk(os.fsencode(root)):
        for name in [*dirnames, *filenames]:
            paths.append(os.path.relpath(os.path.join(dirpath, name), os.fsencode(root)))
    records: list[bytes] = []
    for rel in sorted(set(paths)):
        full = os.path.join(os.fsencode(root), rel)
        if os.path.islink(full):
            records.append(b"l\0" + rel + b"\0-\0" + os.readlink(full) + b"\0")
        elif os.path.isfile(full):
            x = b"x" if os.access(full, os.X_OK) else b"-"
            with open(full, "rb") as fh:
                h = hashlib.sha256(fh.read()).hexdigest().encode()
            records.append(b"f\0" + rel + b"\0" + x + b"\0" + h + b"\0")
    return records


def _expected_manifest(root: Path) -> tuple[int, str]:
    """(files, digest) by the definition in remo-lib.sh's remo_move_manifest.

    Every entry under ROOT in C (byte) order; files and symlinks only. A
    regular file contributes ``f NUL path NUL x|- NUL sha256 NUL``, a symlink
    ``l NUL path NUL - NUL target NUL``; the digest is the SHA-256 of them all.
    """
    records = _records(root)
    return len(records), hashlib.sha256(b"".join(records)).hexdigest()


def _make_tree(folder: Path) -> Path:
    (folder / "sub" / "empty").mkdir(parents=True)
    for i, name in enumerate(ODD_NAMES):
        (folder / name).write_text(f"content {i}\n", encoding="utf-8")
        (folder / "sub" / name).write_text(f"nested {i}\n", encoding="utf-8")
    (folder / "run.sh").write_text("#!/bin/sh\necho hi\n")
    (folder / "run.sh").chmod(0o755)
    (folder / "link").symlink_to("run.sh")
    (folder / "odd\nlink").symlink_to("back\\slash.txt")
    return folder


def _manifest(host: Host, *args: str) -> dict:
    return host.json("move", "manifest", *args, "--json")


def _as_manifest(doc: dict) -> Manifest:
    return Manifest.from_payload(doc)


@pytest.fixture
def src(tmp_path: Path) -> Host:
    return Host(tmp_path / "src")


@pytest.fixture
def dst(tmp_path: Path) -> Host:
    return Host(tmp_path / "dst")


# ---------------------------------------------------------------------------
# the manifest digest
# ---------------------------------------------------------------------------


def test_the_manifest_is_the_platform_independent_definition(src: Host) -> None:
    """Whatever hashing tool this host has, the digest is the one a host on
    the other platform computes for the same tree."""
    folder = _make_tree(src.projects / "app")
    doc = _manifest(src, "--project", "app")
    assert (doc["files"], doc["digest"]) == _expected_manifest(folder)


# A stand-in hashing tool, put on PATH as sha256sum, for each way a real one
# prints names. "plain" escapes nothing (a newline in a name breaks the line,
# as with a BSD-style tool); "shasum" is Perl shasum's own output.
PLAIN_TOOL = """#!/bin/sh
[ "$1" = -- ] && shift
if [ "$#" -eq 0 ]; then
    h=$({real} | cut -c1-64) || exit 1
    printf '%s  -\\n' "$h"
    exit 0
fi
for f in "$@"; do
    h=$({real} <"$f" | cut -c1-64) || exit 1
    printf '%s  %s\\n' "$h" "$f"
done
"""


def _tool_shim(mode: str) -> str | None:
    real = " ".join(_sha256_tool())
    if mode == "plain":
        return PLAIN_TOOL.format(real=real)
    shasum = shutil.which("shasum")
    if shasum is None:
        return None
    return f'#!/bin/sh\nexec {shasum} -a 256 "$@"\n'


@pytest.mark.parametrize("mode", ["plain", "shasum"])
def test_the_digest_does_not_depend_on_how_the_tool_spells_names(src: Host, mode: str) -> None:
    """A newline in a name split a non-escaping tool's line in two, so every
    later file got the wrong hash and a Linux↔macOS move of such a tree failed
    verification. Names are now never read back from the tool's output."""
    shim = _tool_shim(mode)
    if shim is None:
        pytest.skip("shasum is not installed")
    folder = _make_tree(src.projects / "app")
    src.shim("sha256sum", shim)
    doc = _manifest(src, "--project", "app")
    assert (doc["files"], doc["digest"]) == _expected_manifest(folder)


# ---------------------------------------------------------------------------
# tar between implementations
# ---------------------------------------------------------------------------


def _tar_implementations() -> dict[str, str]:
    """The tar implementations on this host, by kind: "gnu" and/or "bsd"."""
    found: dict[str, str] = {}
    for name in ("tar", "gtar", "gnutar", "bsdtar"):
        path = shutil.which(name)
        if path is None:
            continue
        version = subprocess.run([path, "--version"], capture_output=True, text=True).stdout
        if "GNU tar" in version:
            found.setdefault("gnu", path)
        elif "bsdtar" in version:
            found.setdefault("bsd", path)
    return found


TARS = _tar_implementations()
TAR_PAIRS = [(a, b) for a in sorted(TARS) for b in sorted(TARS)]


def _use_tar(host: Host, kind: str) -> None:
    host.shim("tar", f'#!/bin/sh\nexec {TARS[kind]} "$@"\n')


def _set_xattr(path: Path) -> bool:
    """Give PATH an extended attribute, the way the host platform does it."""
    if hasattr(os, "setxattr"):
        try:
            os.setxattr(path, "user.remo.test", b"value")
            return True
        except OSError:
            return False
    xattr = shutil.which("xattr")  # macOS
    if xattr is None:
        return False
    return subprocess.run([xattr, "-w", "com.example.remo", "value", str(path)], capture_output=True).returncode == 0


def _member_names(stream: bytes) -> list[str]:
    with tarfile.open(fileobj=io.BytesIO(stream), mode="r|*") as archive:
        return [m.name for m in archive]


def test_this_host_has_a_tar_to_test() -> None:
    assert TARS, "no GNU tar or bsdtar on PATH"


@pytest.mark.parametrize(("pack_with", "receive_with"), TAR_PAIRS, ids=[f"{a}-to-{b}" for a, b in TAR_PAIRS])
def test_a_copy_between_tar_implementations_verifies(src: Host, dst: Host, pack_with: str, receive_with: str) -> None:
    folder = _make_tree(src.projects / "app")
    xattr_set = _set_xattr(folder / "run.sh")
    _use_tar(src, pack_with)
    _use_tar(dst, receive_with)
    packed = src.run("move", "pack", "--project", "app")
    assert packed.returncode == 0, packed.stderr.decode()
    # A Mac's tar adds an AppleDouble "._NAME" entry for a file with extended
    # attributes unless COPYFILE_DISABLE is set; Linux would unpack it as a
    # file the source never had.
    names = _member_names(packed.stdout)
    assert not [n for n in names if os.path.basename(n).startswith("._")], (xattr_set, names)
    received = dst.run("move", "receive", "--name", "app", "--move-id", MOVE_ID, "--json", stdin=packed.stdout)
    assert received.returncode == 0, received.stderr.decode()
    staging = dst.projects / f".remo-move.app.{MOVE_ID}"
    assert (staging / "sub" / "empty").is_dir()
    source = _manifest(src, "--project", "app")
    copy = _manifest(dst, "--staging", MOVE_ID, "--name", "app")
    # Name the entries that differ before comparing digests, so a failure on
    # a platform we cannot run here (macOS) says what the copy changed.
    only_source = sorted(set(_records(folder)) - set(_records(staging)))
    only_copy = sorted(set(_records(staging)) - set(_records(folder)))
    assert (only_source, only_copy) == ([], []), (only_source, only_copy)
    assert (copy["files"], copy["digest"]) == (source["files"], source["digest"])
    assert (copy["files"], copy["digest"]) == _expected_manifest(folder)


def _mac_stream(entries: list[tuple[str, bytes]], *, xattrs: bool = True) -> bytes:
    """A pax stream shaped like bsdtar's on a Mac: each file carries its
    extended attributes as LIBARCHIVE.xattr.* and SCHILY.xattr.* headers."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            if xattrs:
                value = b"\x00\x01binary\xff"
                info.pax_headers = {
                    "LIBARCHIVE.xattr.com.apple.provenance": base64.b64encode(value).decode().rstrip("="),
                    "SCHILY.xattr.com.apple.provenance": value.decode("latin-1"),
                }
            archive.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.parametrize("receive_with", sorted(TARS))
def test_xattr_pax_headers_from_a_mac_unpack_cleanly(dst: Host, receive_with: str) -> None:
    _use_tar(dst, receive_with)
    stream = _mac_stream([("README.md", b"one\n"), ("sub/a.txt", b"a\n")])
    received = dst.run("move", "receive", "--name", "app", "--move-id", MOVE_ID, "--json", stdin=stream)
    assert received.returncode == 0, received.stderr.decode()
    staging = dst.projects / f".remo-move.app.{MOVE_ID}"
    assert (staging / "README.md").read_bytes() == b"one\n"
    assert (staging / "sub" / "a.txt").read_bytes() == b"a\n"
    copy = _manifest(dst, "--staging", MOVE_ID, "--name", "app")
    assert (copy["files"], copy["digest"]) == _expected_manifest(staging)


# ---------------------------------------------------------------------------
# names a filesystem folds together
# ---------------------------------------------------------------------------


def _folds(folder: Path, a: str, b: str) -> bool:
    """True when this filesystem treats names A and B as one."""
    probe = folder / "probe"
    probe.mkdir()
    try:
        (probe / a).write_text("x")
        return (probe / b).exists()
    finally:
        shutil.rmtree(probe)


NFC = unicodedata.normalize("NFC", "caf\u00e9.txt")
NFD = unicodedata.normalize("NFD", "caf\u00e9.txt")


@pytest.mark.parametrize(
    ("first", "second"),
    [("Readme.md", "README.md"), (NFC, NFD)],
    ids=["case-only", "unicode-normalisation"],
)
def test_names_the_destination_folds_together_are_refused(dst: Host, first: str, second: str) -> None:
    """A Linux tree can hold two names that a Mac's default filesystem (case-
    and normalisation-insensitive) folds into one. The copy then has one file
    fewer than the source, and verification refuses the move; on a filesystem
    that keeps both, the copy verifies."""
    assert first != second
    entries = [(first, b"first\n"), (second, b"second\n"), ("other.txt", b"other\n")]
    source_tree = dst.root / "source-tree"
    source_tree.mkdir()
    folds = _folds(source_tree, first, second)
    stream = _mac_stream(entries, xattrs=False)
    received = dst.run("move", "receive", "--name", "app", "--move-id", MOVE_ID, "--json", stdin=stream)
    assert received.returncode == 0, received.stderr.decode()
    copy = _manifest(dst, "--staging", MOVE_ID, "--name", "app")

    # The source's manifest, as a host that keeps both names computes it.
    records = b""
    for name, data in sorted((n.encode(), d) for n, d in entries):
        records += b"f\0" + name + b"\0-\0" + hashlib.sha256(data).hexdigest().encode() + b"\0"
    source = {"files": 3, "bytes": 0, "digest": hashlib.sha256(records).hexdigest(), "git": None}

    difference = describe_difference(_as_manifest(source), _as_manifest(copy))
    if folds:
        assert difference == "the copy has 2 files, the source 3"
    else:
        assert difference is None


# ---------------------------------------------------------------------------
# du and df
# ---------------------------------------------------------------------------


def test_the_estimate_and_free_space_come_from_this_hosts_du_and_df(src: Host) -> None:
    folder = src.projects / "app"
    folder.mkdir()
    for i in range(40):
        (folder / f"f{i:02d}").write_bytes(b"x" * (3000 + 100 * i))
    (folder / "big").write_bytes(os.urandom(300_000))
    os.link(folder / "big", folder / "big-again")  # one file on disk
    (folder / "link").symlink_to("big")
    on_disk = sum(
        p.lstat().st_blocks * 512 for p in folder.iterdir() if p.name != "big-again" and not p.is_symlink()
    )
    doc = src.json("move", "state", "--name", "app", "--estimate", "--json")
    assert doc["estimate_files"] == 43
    assert on_disk * 0.9 <= doc["estimate_bytes"] <= on_disk * 1.1 + 8192
    assert isinstance(doc["free_bytes"], int) and doc["free_bytes"] > 0
