# Contract: remo's tmux build and its release (slice 0; FR-060, FR-061, FR-064)

## Sources

`scripts/tmux/sources.sha256`, `sha256sum -c` format, one line per source
tarball: tmux 3.8, libevent (2.1.x stable), ncurses (6.x). The build fails
before compiling when any digest does not match.

## Build

`scripts/tmux/build.sh <arch> <out-dir> <release>` runs inside
`alpine:<pinned digest>` (image pinned by digest, on a supported Alpine
branch), natively for `<arch>`, and refuses a `<release>` that does not
start with the tmux version it builds (`3.8-r<N>`). It builds static against
musl, runs `tmux -V` and `file` (statically linked), compiles
`tmux-256color`, `xterm-256color`, `screen-256color` with `tic -x -o
terminfo`, copies the licence files of tmux, libevent, ncurses and musl
(linked statically; its text is committed as
`scripts/tmux/licenses/musl-COPYRIGHT` and the build fails if the image's
musl is another version) into `licenses/`, and writes
`tmux-<release>-linux-<arch>.tar.gz` with members `bin/tmux`, `terminfo/…`,
`licenses/…` only (no absolute paths, no `..`, no links).

The terminfo search path compiled into tmux is the system one
(`/etc/terminfo:/lib/terminfo:/usr/share/terminfo:/usr/lib/terminfo`), never
the build prefix; remo puts its own `terminfo/` first with `TERMINFO_DIRS`.

## Workflow `.github/workflows/tmux-build.yml`

- `pull_request` (paths: `scripts/tmux/**`, the workflow file): matrix
  `x86_64` on `ubuntu-24.04`, `aarch64` on `ubuntu-24.04-arm`; build under
  the throwaway release name `3.8-r0` and upload a workflow artifact; never
  publish. No `pull_request_target`, and no expression is interpolated into
  `run:` shell (values go through `env:`).
- `workflow_dispatch` with inputs `release` (e.g. `3.8-r1`, validated
  against `^[0-9]+\.[0-9]+[a-z]?-r[0-9]+$`) and `publish` (boolean, default
  false): the same build; when `publish` and the run is on the default
  branch, a separate job with `contents: write`, `id-token: write`,
  `attestations: write` (and no checkout) attests both tarballs first, then
  creates release `tmux-<release>` at the built commit with
  `make_latest=false`, `prerelease=false`, uploading both tarballs and
  `SHA256SUMS`. It refuses a release name or tag that already exists.
- Every action pinned by full commit SHA (`tests/unit/test_workflow_action_pins.py`).
- No PyPI action or `pypi` environment (`tests/unit/test_release_workflows.py`).

## Consumers

`ansible/roles/tmux/defaults/main.yml`:

    tmux_release: "3.8-r1"
    tmux_releases: ["3.8-r1"]
    tmux_sha256:
      "3.8-r1":
        x86_64: "<64 hex from SHA256SUMS>"
        aarch64: "<64 hex from SHA256SUMS>"
    tmux_download_base: "https://github.com/get2knowio/remo/releases/download"

The digests are copied from the published `SHA256SUMS` into this file by
hand in slice 1 (task T054, owner-supplied values); a release without both
digests fails the play and the unit test `tests/unit/test_tmux_pins.py`.
