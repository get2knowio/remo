#!/bin/sh
# Build remo's static tmux (spec 033, FR-060/FR-061/FR-064; contract
# specs/033-tmux-terminals/contracts/tmux-release.md).
#
#   scripts/tmux/build.sh <arch> <out-dir> <release>
#
#   arch     x86_64 or aarch64; must be the architecture of this machine (the
#            build is native, never emulated)
#   out-dir  where tmux-<release>-linux-<arch>.tar.gz is written
#   release  e.g. 3.8-r1: the tmux version, then -r<N> for remo's rebuild count
#
# Run on a workstation or a CI runner, the script starts itself inside the
# pinned Alpine image (needs Docker). Inside that image it compiles tmux,
# libevent and ncurses statically against musl, from source tarballs whose
# SHA-256 are committed in scripts/tmux/sources.sha256.
set -eu

TMUX_VERSION=3.8
LIBEVENT_VERSION=2.1.13-stable
NCURSES_VERSION=6.5
# musl comes from the build image, not a download; its licence text is
# committed (scripts/tmux/licenses/musl-COPYRIGHT, from the musl-1.2.6 source
# tarball). The build fails if the image's musl is another version, so the
# notice is re-checked whenever the image moves.
MUSL_VERSION=1.2.6

TMUX_FILE="tmux-${TMUX_VERSION}.tar.gz"
LIBEVENT_FILE="libevent-${LIBEVENT_VERSION}.tar.gz"
NCURSES_FILE="ncurses-${NCURSES_VERSION}.tar.gz"

TMUX_URL="https://github.com/tmux/tmux/releases/download/${TMUX_VERSION}/${TMUX_FILE}"
LIBEVENT_URL="https://github.com/libevent/libevent/releases/download/release-${LIBEVENT_VERSION}/${LIBEVENT_FILE}"
NCURSES_URL="https://ftp.gnu.org/gnu/ncurses/${NCURSES_FILE}"

# The build image is pinned by digest (the multi-arch index, so both runners
# resolve it), so a moved tag cannot change the toolchain under a published
# release. Keep it on a supported Alpine branch: musl is linked into the binary.
ALPINE_IMAGE="alpine:3.24@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf"

die() {
    echo "build.sh: $*" >&2
    exit 1
}

[ "$#" -eq 3 ] || die "usage: build.sh <x86_64|aarch64> <out-dir> <release>"
ARCH=$1
OUT_DIR=$2
RELEASE=$3

case "$ARCH" in
    x86_64 | aarch64) ;;
    *) die "unsupported architecture '$ARCH' (x86_64 or aarch64)" ;;
esac
printf '%s\n' "$RELEASE" | grep -Eq '^[0-9]+\.[0-9]+[a-z]?-r[0-9]+$' ||
    die "release '$RELEASE' does not look like 3.8-r1"
case "$RELEASE" in
    "${TMUX_VERSION}"-r*) ;;
    *) die "release '$RELEASE' must start with the tmux version this script builds (${TMUX_VERSION}-r<N>)" ;;
esac

HERE=$(cd "$(dirname "$0")" && pwd)
SOURCES="$HERE/sources.sha256"
[ -f "$SOURCES" ] || die "missing $SOURCES"

# A marker in the digest file means a value was never verified. Fail before
# any download, on the workstation and in the container alike.
if grep -v '^#' "$SOURCES" | grep -q 'REPLACE'; then
    echo "build.sh: $SOURCES still has a REPLACE marker for:" >&2
    grep -v '^#' "$SOURCES" | grep 'REPLACE' >&2
    die "put the verified SHA-256 of each source tarball in the file (see its header)"
fi
for f in "$TMUX_FILE" "$LIBEVENT_FILE" "$NCURSES_FILE"; do
    grep -v '^#' "$SOURCES" | grep -Eq "^[0-9a-f]{64}  ${f}\$" ||
        die "$SOURCES has no 64-hex digest line for $f"
done

if [ -z "${REMO_TMUX_BUILD_IN_CONTAINER:-}" ]; then
    command -v docker >/dev/null 2>&1 || die "docker is required"
    mkdir -p "$OUT_DIR"
    OUT_ABS=$(cd "$OUT_DIR" && pwd)
    REPO_ROOT=$(cd "$HERE/../.." && pwd)
    exec docker run --rm \
        -e REMO_TMUX_BUILD_IN_CONTAINER=1 \
        -e "HOST_UID=$(id -u)" -e "HOST_GID=$(id -g)" \
        -v "$REPO_ROOT:/src:ro" \
        -v "$OUT_ABS:/out" \
        "$ALPINE_IMAGE" \
        sh /src/scripts/tmux/build.sh "$ARCH" /out "$RELEASE"
fi

# ---- inside the pinned Alpine image from here on ----

[ "$(uname -m)" = "$ARCH" ] || die "this machine is $(uname -m), not $ARCH; run it on a native $ARCH machine"

# byacc: tmux's configure requires a yacc even though the tarball ships cmd-parse.c.
apk add --no-cache build-base byacc curl file linux-headers pkgconf >/dev/null
case "$(apk info -e -v musl)" in
    "musl-${MUSL_VERSION}-r"*) ;;
    *) die "the image's musl is $(apk info -e -v musl), not ${MUSL_VERSION}: update licenses/musl-COPYRIGHT and MUSL_VERSION" ;;
esac
MUSL_COPYRIGHT="$HERE/licenses/musl-COPYRIGHT"
[ -f "$MUSL_COPYRIGHT" ] || die "missing $MUSL_COPYRIGHT"

# A fixed path, not mktemp: source paths end up in the binary (libevent's
# assertions name their file), and a random one would differ on every build.
WORK=/tmp/remo-tmux-build
[ ! -e "$WORK" ] || die "$WORK already exists"
mkdir "$WORK"
trap 'rm -rf "$WORK"' EXIT
trap 'exit 1' INT TERM
SRC="$WORK/src"
PREFIX="$WORK/prefix"
STAGE="$WORK/stage"
mkdir -p "$SRC" "$PREFIX" "$STAGE/bin" "$STAGE/terminfo" "$STAGE/licenses"

fetch() {
    curl -fsSL --retry 3 --proto '=https' --tlsv1.2 -o "$SRC/$1" "$2"
}
fetch "$TMUX_FILE" "$TMUX_URL"
fetch "$LIBEVENT_FILE" "$LIBEVENT_URL"
fetch "$NCURSES_FILE" "$NCURSES_URL"

# Verify before anything is unpacked: a mismatch ends the run here.
grep -v '^#' "$SOURCES" >"$WORK/sources.check"
(cd "$SRC" && sha256sum -c "$WORK/sources.check") ||
    die "a source tarball does not match scripts/tmux/sources.sha256"

JOBS=$(nproc)
for f in "$NCURSES_FILE" "$LIBEVENT_FILE" "$TMUX_FILE"; do
    tar -xzf "$SRC/$f" -C "$SRC"
done

# ncurses: static, wide-character, with its own tic/infocmp for the terminfo
# entries below. The terminfo search path compiled into tmux is the usual
# system one, never the build prefix: a static tmux then finds the host's or
# the image's own database, and remo adds its folder with TERMINFO_DIRS. A
# prefix under /tmp would make every host's tmux read entries from a path any
# local user could create.
(
    cd "$SRC/ncurses-${NCURSES_VERSION}"
    ./configure --prefix="$PREFIX" --without-shared --with-normal --without-debug \
        --without-ada --without-cxx --without-cxx-binding --without-manpages \
        --without-tests --without-gpm --enable-widec --enable-pc-files \
        --with-default-terminfo-dir=/usr/share/terminfo \
        --with-terminfo-dirs=/etc/terminfo:/lib/terminfo:/usr/share/terminfo:/usr/lib/terminfo \
        --with-pkg-config-libdir="$PREFIX/lib/pkgconfig" >/dev/null
    make -j"$JOBS" >/dev/null
    make install >/dev/null
)

(
    cd "$SRC/libevent-${LIBEVENT_VERSION}"
    ./configure --prefix="$PREFIX" --disable-shared --enable-static \
        --disable-openssl --disable-samples --disable-libevent-regress >/dev/null
    make -j"$JOBS" >/dev/null
    make install >/dev/null
)

(
    cd "$SRC/tmux-${TMUX_VERSION}"
    PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig" \
        CFLAGS="-Os" LDFLAGS="-L$PREFIX/lib" \
        ./configure --prefix="$PREFIX" --enable-static >/dev/null
    make -j"$JOBS" >/dev/null
    strip tmux
)

TMUX_BIN="$SRC/tmux-${TMUX_VERSION}/tmux"
[ "$("$TMUX_BIN" -V)" = "tmux ${TMUX_VERSION}" ] ||
    die "built binary reports '$("$TMUX_BIN" -V)', expected 'tmux ${TMUX_VERSION}'"
file "$TMUX_BIN" | grep -Eq 'statically linked|static-pie linked' ||
    die "built binary is not statically linked: $(file "$TMUX_BIN")"
cp "$TMUX_BIN" "$STAGE/bin/tmux"
chmod 0755 "$STAGE/bin/tmux"

# Terminal descriptions (FR-031), compiled with the ncurses just built.
for name in tmux-256color xterm-256color screen-256color; do
    TERMINFO=/usr/share/terminfo "$PREFIX/bin/infocmp" -x "$name" >"$WORK/$name.src"
    "$PREFIX/bin/tic" -x -o "$STAGE/terminfo" "$WORK/$name.src"
done
# The archive carries plain files only: no links.
[ -z "$(find "$STAGE" -type l -o \( -type f -links +1 \))" ] ||
    die "the staged tree contains links"

# Licence notices (FR-064).
cp "$SRC/tmux-${TMUX_VERSION}/COPYING" "$STAGE/licenses/tmux-COPYING"
cp "$SRC/libevent-${LIBEVENT_VERSION}/LICENSE" "$STAGE/licenses/libevent-LICENSE"
cp "$SRC/ncurses-${NCURSES_VERSION}/COPYING" "$STAGE/licenses/ncurses-COPYING"
# musl, the C library, is linked into the binary too.
cp "$MUSL_COPYRIGHT" "$STAGE/licenses/musl-COPYRIGHT"

ARCHIVE="tmux-${RELEASE}-linux-${ARCH}.tar.gz"
tar -czf "$WORK/$ARCHIVE" -C "$STAGE" bin terminfo licenses

# Members: relative, no '..', nothing outside bin/, terminfo/, licenses/.
tar -tzf "$WORK/$ARCHIVE" >"$WORK/members"
if grep -Ev '^(bin|terminfo|licenses)(/|$)' "$WORK/members" >/dev/null ||
    grep -E '(^/|(^|/)\.\.(/|$))' "$WORK/members" >/dev/null; then
    die "unexpected member in $ARCHIVE"
fi
grep -qx 'bin/tmux' "$WORK/members" || die "bin/tmux is missing from $ARCHIVE"

cp "$WORK/$ARCHIVE" "$OUT_DIR/$ARCHIVE"
if [ -n "${HOST_UID:-}" ]; then
    chown "$HOST_UID:${HOST_GID:-$HOST_UID}" "$OUT_DIR/$ARCHIVE"
fi
echo "built $OUT_DIR/$ARCHIVE"
