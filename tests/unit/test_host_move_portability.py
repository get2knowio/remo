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


def _form(path: bytes) -> bytes:
    """A path as the manifest compares it (#369): each component that is valid
    UTF-8 in Unicode NFC, any other component byte for byte."""
    parts = []
    for part in path.split(b"/"):
        try:
            parts.append(unicodedata.normalize("NFC", part.decode("utf-8")).encode("utf-8"))
        except UnicodeDecodeError:
            parts.append(part)
    return b"/".join(parts)


def _records(root: Path) -> list[bytes]:
    """The manifest's records for ROOT, one per file or symlink, ordered by
    the compared (NFC) form of the path."""
    paths: list[bytes] = []
    for dirpath, dirnames, filenames in os.walk(os.fsencode(root)):
        for name in [*dirnames, *filenames]:
            paths.append(os.path.relpath(os.path.join(dirpath, name), os.fsencode(root)))
    records: list[bytes] = []
    for form, rel in sorted((_form(p), p) for p in set(paths)):
        full = os.path.join(os.fsencode(root), rel)
        if os.path.islink(full):
            records.append(b"l\0" + form + b"\0-\0" + _form(os.readlink(full)) + b"\0")
        elif os.path.isfile(full):
            x = b"x" if os.access(full, os.X_OK) else b"-"
            with open(full, "rb") as fh:
                h = hashlib.sha256(fh.read()).hexdigest().encode()
            records.append(b"f\0" + form + b"\0" + x + b"\0" + h + b"\0")
    return records


def _expected_manifest(root: Path) -> tuple[int, str]:
    """(files, digest) by the definition in remo-lib.sh's remo_move_manifest.

    Every file and symlink under ROOT, ordered by the compared form of its
    path (_form: NFC per UTF-8 component, other bytes as they are). A regular
    file contributes ``f NUL path NUL x|- NUL sha256 NUL``, a symlink
    ``l NUL path NUL - NUL target NUL`` (the target in compared form too); the
    digest is the SHA-256 of them all.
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
    (folder / "lien").symlink_to("sub/ünïcödé.txt")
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


def test_a_case_only_collision_the_destination_folds_is_refused(dst: Host) -> None:
    """A Linux tree can hold two names that a Mac's default filesystem (case-
    insensitive) folds into one. The copy then has one file fewer than the
    source, and verification refuses the move; on a filesystem that keeps
    both, the copy verifies."""
    first, second = "Readme.md", "README.md"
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
# names in one Unicode form (#369)
# ---------------------------------------------------------------------------

NFC = unicodedata.normalize("NFC", "caf\u00e9")
NFD = unicodedata.normalize("NFD", "caf\u00e9")
assert NFC != NFD


def _unicode_tree(folder: Path, form: str) -> Path:
    """The same tree with every non-ASCII name spelled in FORM: a file, a
    folder, a file inside it and a symlink whose target is non-ASCII."""
    def n(text: str) -> str:
        return unicodedata.normalize(form, text)

    (folder / n("dossier \u00e9t\u00e9")).mkdir(parents=True)
    (folder / n("caf\u00e9.txt")).write_bytes(b"coffee\n")
    (folder / n("dossier \u00e9t\u00e9") / n("\u00fcber.md")).write_bytes(b"inner\n")
    (folder / n("\u00c5ngstr\u00f6m.sh")).write_text("#!/bin/sh\n")
    (folder / n("\u00c5ngstr\u00f6m.sh")).chmod(0o755)
    (folder / "plain.txt").write_bytes(b"ascii\n")
    (folder / "lien").symlink_to(n("dossier \u00e9t\u00e9/\u00fcber.md"))
    return folder


def test_nfc_and_nfd_spellings_of_a_tree_have_one_digest(src: Host, dst: Host) -> None:
    """A Mac's tar writes the names it extracts in NFD; a Linux tree is
    usually NFC. The two copies hold the same files, so their manifests must
    agree, and equal the definition (NFC paths and link targets)."""
    composed = _unicode_tree(src.projects / "app", "NFC")
    decomposed = _unicode_tree(dst.projects / "app", "NFD")
    a = _manifest(src, "--project", "app")
    b = _manifest(dst, "--project", "app")
    assert (a["files"], a["digest"]) == (b["files"], b["digest"]) == _expected_manifest(composed)
    assert _expected_manifest(decomposed) == _expected_manifest(composed)
    assert a["names"] == b["names"] == "nfc"
    assert describe_difference(_as_manifest(a), _as_manifest(b)) is None


@pytest.mark.parametrize(
    ("first", "second"),
    [(f"{NFC}.txt", f"{NFD}.txt"), (f"{NFC}/a.txt", f"{NFD}/b.txt")],
    ids=["two-files", "two-folders"],
)
def test_both_spellings_of_one_name_in_a_tree_are_refused(src: Host, first: str, second: str) -> None:
    """A Linux tree can hold a name in NFC and in NFD at once. A Mac cannot,
    and a manifest comparing names in NFC could not tell the two apart, so the
    move is refused before anything is stopped (move state --estimate) and
    the manifest itself refuses too."""
    folder = src.projects / "app"
    folder.mkdir()
    probe = src.root / "probe-fs"
    probe.mkdir()
    if _folds(probe, f"{NFC}.txt", f"{NFD}.txt"):
        pytest.skip("this filesystem folds NFC and NFD into one name, so it cannot hold both spellings")
    for i, name in enumerate((first, second, "other.txt")):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(f"{i}\n")
    for words in (("move", "state", "--name", "app", "--estimate"), ("move", "manifest", "--project", "app")):
        result = src.run(*words, "--json")
        assert result.returncode == 3, (words, result.stdout, result.stderr)
        assert result.stdout == b""
        err = result.stderr.decode()
        assert "differ only in their Unicode form" in err and f"'{NFC}" in err, err
        assert err.strip().splitlines()[-1].startswith("remo-host: move: two names"), err


def _create_or_skip(path: Path, data: bytes) -> None:
    try:
        path.write_bytes(data)
    except OSError as e:  # APFS refuses a name that is not valid UTF-8
        pytest.skip(f"this filesystem cannot hold a name that is not UTF-8: {e}")


def test_a_name_that_is_not_utf8_is_compared_byte_for_byte(src: Host) -> None:
    """Only a component that is valid UTF-8 has an NFC form; any other
    component (a Latin-1 name, an overlong form, a surrogate) passes through
    unchanged and never breaks the manifest, while the NFD folder that holds
    it is still compared in NFC."""
    folder = src.projects / "app"
    nfd_dir = os.fsencode(folder) + b"/" + NFD.encode()
    os.makedirs(nfd_dir)
    _create_or_skip(Path(os.fsdecode(nfd_dir + b"/latin1-\xe9.txt")), b"latin\n")
    _create_or_skip(Path(os.fsdecode(os.fsencode(folder) + b"/overlong-\xc0\xaf")), b"overlong\n")
    _create_or_skip(Path(os.fsdecode(os.fsencode(folder) + b"/surrogate-\xed\xa0\x80")), b"surrogate\n")
    _create_or_skip(Path(os.fsdecode(os.fsencode(folder) + b"/mixed-\xff-" + NFD.encode())), b"mixed\n")
    doc = _manifest(src, "--project", "app")
    assert (doc["files"], doc["digest"]) == _expected_manifest(folder)
    assert b"/latin1-\xe9.txt" in b"".join(_records(folder))
    assert NFC.encode() + b"/latin1-" in b"".join(_records(folder))


#: An ASCII tree's digest by the definition before names were normalised
#: (main at 2887756). Normalising never changes ASCII, so a host with this
#: change and a host without it agree on every such tree.
ASCII_DIGEST = "8380ec1503a99ab83793f57628bcbd5e6582ae314f87165c33a094ef09991bcf"


def test_an_ascii_tree_keeps_the_digest_it_had_before(src: Host) -> None:
    folder = src.projects / "app"
    (folder / "src" / "empty").mkdir(parents=True)
    (folder / "README.md").write_bytes(b"read me\n")
    (folder / "src" / "main.py").write_bytes(b"print(1)\n")
    (folder / "src" / "Z.txt").write_bytes(b"capital\n")
    (folder / "run.sh").write_bytes(b"#!/bin/sh\n")
    (folder / "run.sh").chmod(0o755)
    (folder / "link").symlink_to("src/main.py")
    doc = _manifest(src, "--project", "app")
    assert (doc["files"], doc["digest"]) == (5, ASCII_DIGEST)


# The normaliser: Perl's Unicode::Normalize, else python3, else a refusal.
FAILING = "#!/bin/sh\nexit 127\n"


def _perl_normalises() -> bool:
    perl = shutil.which("perl", path="/usr/bin:/bin")
    return perl is not None and subprocess.run([perl, "-MUnicode::Normalize", "-e", "1"]).returncode == 0


def _python_normalises() -> bool:
    py = shutil.which("python3", path="/usr/bin:/bin")
    return py is not None and subprocess.run([py, "-c", "import unicodedata"], capture_output=True).returncode == 0


@pytest.mark.parametrize("engine", ["perl", "python3"])
def test_each_normaliser_gives_the_definition(src: Host, engine: str) -> None:
    if not (_perl_normalises() if engine == "perl" else _python_normalises()):
        pytest.skip(f"{engine} cannot normalise Unicode on this host")
    src.shim("python3" if engine == "perl" else "perl", FAILING)
    folder = _unicode_tree(src.projects / "app", "NFD")
    doc = _manifest(src, "--project", "app")
    assert (doc["files"], doc["digest"]) == _expected_manifest(folder)


TRICKY_NAMES = [
    "plain",
    NFC,
    NFD,
    "\u212b",  # ANGSTROM SIGN: NFC is U+00C5
    "\u1100\u1161",  # Hangul jamo: NFC composes them into one syllable
    "a\u0301\u0327",  # marks out of canonical order
    "\u0958",  # a composition exclusion: NFC keeps it decomposed
    "\ufdd0\uffff",  # noncharacters are valid UTF-8
    "\U0001f600 emoji",
    f"{NFD}/{NFD}/x",
]
TRICKY_BYTES = [n.encode() for n in TRICKY_NAMES] + [
    b"latin1-\xe9",
    b"overlong-\xc0\xaf",
    b"surrogate-\xed\xa0\x80",
    b"too-high-\xf4\x90\x80\x80",
    b"truncated-\xe2\x82",
    b"\xff/" + NFD.encode(),
]


@pytest.mark.parametrize("engine", ["perl", "python3"])
def test_the_normalisers_agree_name_for_name(src: Host, engine: str) -> None:
    """Two hosts may pick different normalisers; both must give the same
    form for every name, including the ones that are not UTF-8."""
    if not (_perl_normalises() if engine == "perl" else _python_normalises()):
        pytest.skip(f"{engine} cannot normalise Unicode on this host")
    src.shim("python3" if engine == "perl" else "perl", FAILING)
    assert BASH is not None
    listing = b"".join(n + b"\0" for n in TRICKY_BYTES)
    mapped = subprocess.run(
        [BASH, "-c", f'. "{src.bin}/remo-lib.sh"; _remo_move_nfc map'],
        input=listing, capture_output=True, env=src.env(),
    )
    assert mapped.returncode == 0, mapped.stderr.decode()
    assert mapped.stdout.split(b"\0")[:-1] == [_form(n) for n in TRICKY_BYTES]


    def pairs(names: list[bytes]) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [BASH, "-c", f'. "{src.bin}/remo-lib.sh"; _remo_move_nfc pairs'],
            input=b"".join(n + b"\0" for n in names), capture_output=True, env=src.env(),
        )

    # NFC and NFD of one name are one name: "pairs" refuses, naming its form.
    clash = pairs(TRICKY_BYTES)
    assert (clash.returncode, clash.stdout) == (3, NFC.encode()), clash
    distinct = [n for n in TRICKY_BYTES if n != NFD.encode()]
    paired = pairs(distinct)
    assert paired.returncode == 0, paired.stderr.decode()
    fields = paired.stdout.split(b"\0")[:-1]
    assert list(zip(fields[0::2], fields[1::2])) == [(n, f) for f, n in sorted((_form(n), n) for n in distinct)]


def test_without_a_normaliser_only_a_non_ascii_tree_is_refused(src: Host, dst: Host) -> None:
    """With neither Perl's Unicode::Normalize nor python3 a host cannot put
    names in one form; it says so rather than hash them differently. An ASCII
    tree needs no normaliser."""
    for host in (src, dst):
        host.shim("perl", FAILING)
        host.shim("python3", FAILING)
    _unicode_tree(src.projects / "app", "NFC")
    for words in (("move", "state", "--name", "app", "--estimate"), ("move", "manifest", "--project", "app")):
        result = src.run(*words, "--json")
        assert result.returncode == 3, (words, result.stderr)
        assert "needs Perl's Unicode::Normalize or python3" in result.stderr.decode()
    plain = dst.projects / "app"
    plain.mkdir()
    (plain / "a.txt").write_bytes(b"a\n")
    doc = _manifest(dst, "--project", "app")
    assert (doc["files"], doc["digest"]) == _expected_manifest(plain)


def test_a_symlink_to_a_non_ascii_name_needs_the_normaliser_too(src: Host) -> None:
    """Every name is ASCII but one link's target: the target is compared in
    its form too, so without a normaliser the manifest refuses."""
    folder = src.projects / "app"
    folder.mkdir()
    (folder / "link").symlink_to(NFD)
    doc = _manifest(src, "--project", "app")
    assert (doc["files"], doc["digest"]) == _expected_manifest(folder)
    src.shim("perl", FAILING)
    src.shim("python3", FAILING)
    result = src.run("move", "manifest", "--project", "app", "--json")
    assert result.returncode == 3, result.stderr
    assert "needs Perl's Unicode::Normalize or python3" in result.stderr.decode()


@pytest.mark.parametrize(("pack_with", "receive_with"), TAR_PAIRS, ids=[f"{a}-to-{b}" for a, b in TAR_PAIRS])
def test_a_git_checkout_with_non_ascii_names_verifies(src: Host, dst: Host, pack_with: str, receive_with: str) -> None:
    """A Mac's tar extracts names in NFD while the Git index holds them in
    NFC; git there must still report the copy's working tree as the source's
    (core.precomposeUnicode), or the move is refused on the Git summary."""
    repo = src.make_repo()
    (repo / f"{NFC}.txt").write_bytes(b"tracked\n")
    (repo / NFC).mkdir()
    (repo / NFC / "inner.txt").write_bytes(b"inner\n")
    src.git(repo, "add", "-A")
    src.git(repo, "commit", "-q", "-m", "unicode")
    (repo / f"untracked-{NFC}.txt").write_bytes(b"untracked\n")
    _use_tar(src, pack_with)
    _use_tar(dst, receive_with)
    packed = src.run("move", "pack", "--project", "app")
    assert packed.returncode == 0, packed.stderr.decode()
    received = dst.run("move", "receive", "--name", "app", "--move-id", MOVE_ID, "--json", stdin=packed.stdout)
    assert received.returncode == 0, received.stderr.decode()
    source = _as_manifest(_manifest(src, "--project", "app"))
    copy = _as_manifest(_manifest(dst, "--staging", MOVE_ID, "--name", "app"))
    assert describe_difference(source, copy) is None, (source, copy)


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
