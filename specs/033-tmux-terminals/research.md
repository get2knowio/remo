# Research: tmux Sessions With Several Terminals

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-12-06

Code read at `dfc8b0b` (the default branch on 2026-12-06). Decisions R1-R16
resolve every unknown the plan's Technical Context raised. Labels follow the
spec: **Tested**, **Read**, **Inferred**. Nothing here ran on a real remo
host; the owner-run validation ([quickstart.md](quickstart.md), Part B)
confirms or overturns the decisions marked *gated*.

## R1. Delivery in three pull requests (slices)

- **Decision**: Slice 0, the tmux build pipeline, is its own small pull
  request. Slice 1, the switch itself (every host type, User Stories 1-5, 8,
  9, 10, 11, and `--exec` through a terminal), is the breaking feature pull
  request. Slice 2 (User Stories 6 and 7: `--new`, `--terminal`, terminal
  counts in the menu and `remo projects list`, counts in delete
  confirmations) follows. This run's `tasks.md` covers slices 0 and 1;
  slice 2 is listed as follow-up phases and filed as an issue.
- **Rationale**:
  - Slice 1's tmux role must commit SHA-256 digests of release assets that
    only a workflow run on the default branch can produce. A new
    `workflow_dispatch` workflow cannot be dispatched until it exists on the
    default branch (**Read**: GitHub Actions), and a static build is not
    byte-reproducible (**Inferred**), so the digests cannot be produced
    inside slice 1's own pull request. Slice 0 merging first breaks the
    cycle.
  - Slice 0 changes no product behaviour (commit type `build:`), so it can
    merge independently of the product release. Its x86_64 build also
    feeds the owner's real-host trial (validation item 1 needs an x86_64
    static tmux that does not exist yet).
  - The host scripts are shared by every host type (`host_scripts.yml`
    renders the same templates for remote and local hosts), so leaving
    `remo local` on Zellij in slice 1 would need two code paths in each
    script. Slice 1 therefore covers local hosts too.
  - User Stories 6 and 7 are additive (P2): slice 1 is usable without them
    (new terminals with `Ctrl ]` then `c`; the menu keeps a live mark).
- **Alternatives considered**: one pull request for everything (the digest
  cycle makes it impossible without committing placeholder digests); a
  remote-only slice 1 with local later (dual code paths in shared scripts);
  five slices as listed in the run brief (the stop-rule condition cannot be
  separated from the first terminal: a detached viewer would otherwise stop
  the container and kill the terminal; see R7).
- **Release** (updated 2026-12-14): the installer, host trust, and both
  tmux slices ship in one stable release. Keep #256 open until both slices
  merge and release-please refreshes the proposal. The version is chosen
  at promotion.

- **Slice 2 confirmation coverage**: The terminal menu shows the count and
  its existing delete confirmation names the count. FR-092 also names
  rebuild. There is no interactive rebuild command in the host menu, and
  the protocol's JSON mutation verbs do not prompt. The rebuild confirmation
  lives in the frozen web console and count coverage there remains open
  under [#314](https://github.com/get2knowio/remo/issues/314).

## R2. tmux build pipeline (slice 0)

- **Decision**: `scripts/tmux/build.sh` builds tmux 3.8 statically against
  musl inside an Alpine container, from source tarballs of tmux, libevent and
  ncurses whose SHA-256 are committed in `scripts/tmux/sources.sha256`.
  `.github/workflows/tmux-build.yml` runs it for `x86_64` (native runner)
  and `aarch64` (native arm runner), on `pull_request` (paths filter: build
  only, upload a workflow artifact) and on `workflow_dispatch` with a
  `publish` input (default false). Publishing creates release
  `tmux-3.8-r1` with `make_latest=false`, `prerelease=false`, assets
  `tmux-3.8-r1-linux-x86_64.tar.gz`, `…-linux-aarch64.tar.gz`, `SHA256SUMS`,
  each tarball holding `bin/tmux`, `terminfo/` (the three entries of FR-031,
  compiled with `tic -x`) and `licenses/` (FR-064), with
  `actions/attest-build-provenance` on both tarballs.
- **Rationale**: Constitution IX allows GitHub releases only; the existing
  test `tests/unit/test_release_workflows.py` already forbids PyPI actions in
  every workflow. `make_latest=false` keeps `install.sh`'s
  `releases/latest/download/manifest.json` and `remo self-update` (which
  filter `v*` and `rc-*` tags) untouched. Native arm runners avoid QEMU.
- **Alternatives**: building in `dev-build.yml` (mixes a third-party binary
  into remo's wheel pipeline); distribution packages (Debian 12 and Ubuntu
  22.04 ship tmux older than 3.4, **Inferred**); upstream static binaries
  (tmux publishes none, **Read**).

## R3. Installed layout on a host (clarified 2026-12-06)

- **Decision**:
  - `~/.local/share/remo/tmux/<ver>/` - the build for the host's own
    architecture (`bin/tmux`, `terminfo/`, `licenses/`), used host-side on
    hosts remo configures.
  - `~/.local/share/remo/container-tools/<ver>/` - `tmux` (for the container
    architecture), `terminfo/`, `tmux.conf`, `remo-term`, `VERSION`.
  - `<ver>` is the release id (`3.8-r1`), so a rebuild with the same tmux
    version is still a new folder (FR-063).
  - The download task verifies the tarball's digest against
    `ansible/roles/tmux/defaults/main.yml` `tmux_sha256[<ver>][<arch>]`
    before unpacking (`get_url` `checksum: sha256:…`), and fails with both
    digests on a mismatch, or naming the missing pin when there is none.
- **Rationale**: user-owned folders need no root, so the same task file
  serves remote hosts and `remo local setup` (FR-065), and per-version folders
  make an upgrade never strand a running server.
- **Alternatives**: `/usr/local/bin/tmux` (needs root on local hosts and
  hides older versions while their servers run).

## R4. Getting the tools into a dev container (FR-032; *gated* on validation item 2)

- **Decision**: two paths, one probe.
  1. **Deacon mount at creation**: when Deacon's `up` creates a container
     (first `up`, a consented rebuild), Remo passes
     `--mount type=bind,source=$HOME/.local/share/remo/container-tools,target=/opt/remo,readonly`
     to Deacon 0.5.0 (**Tested**). The parent folder is mounted, so later
     versions appear in the container without recreating it. Reference CLI
     0.92.0 rejects `readonly` in the mount argument (**Tested**).
  2. **Stream into a running container**: the reference CLI always uses
     this path. For either runtime, when the probe finds neither
     `/opt/remo/<ver>/remo-term` nor `/tmp/remo-tools/<ver>/remo-term`, the
     host runs `tar -C <container-tools>/<ver> -cf - . | <runtime> exec -i
     --workspace-folder <dir> sh -c '<fixed unpack script>'`; the container
     unpacks into `/tmp/remo-tools/<ver>` and sets modes `0555`. If the image
     has no `tar`, the unpack script exits 3. For Deacon, Remo offers to
     recreate with the read-only mount. For the reference CLI, it asks the
     operator to supply an image with `tar`.
  - The probe is one `exec` of a fixed `sh -c` that prints nothing; only its
    exit status is read (FR-033).
- **Rationale**: almost every container existing at migration time lacks the
  mount, and `up` on an existing container cannot add one, so path 2 is
  required; path 1 keeps the read-only property for every new container.
  `docker cp` was rejected because copying into a container-controlled
  filesystem from the host has had symlink-race escapes (**Read**:
  CVE-2018-15664); with a tar stream the host only writes into a pipe.
- **Alternatives**: always recreate (forbidden without consent; slow);
  deacon `--merge-config` fragment with `mounts` (works on create only, the
  same as `--mount`, and hit an `exec` failure in the exploration with 0.5.0,
  **Tested**); bake into image (FR-030 forbids).

## R5. tmux configuration (FR-010 to FR-019, FR-120 to FR-123)

- **Decision**: one file, `ansible/roles/tmux/templates/tmux.conf.j2`,
  rendered once into each `container-tools/<ver>/tmux.conf` and used by
  every remo tmux server (host or container) with `-f`. Its content is
  specified in [contracts/tmux-config.md](contracts/tmux-config.md):
  `prefix C-]`, `prefix2 None`, `unbind -a` for every table then only the
  FR-012 keys, `escape-time 10`, `base-index 1`, `renumber-windows off`,
  `window-size latest`, `extended-keys on`, `focus-events on`,
  `set-clipboard on`, `allow-passthrough off`, `terminal-features` for RGB,
  `mouse on` (overridden off per viewer by `--mouse off`), `status 1`,
  `status-position bottom`, a `status-format[0]` with window ranges at the
  left (only when `#{session_windows} > 1`) and `#[range=user|detach]` hint
  at the right with the FR-121 width ladder, `MouseDown1Status` bound to
  detach on `user|detach` and select-window on a window range.
- **Gated**: clickable ranges and the binding (validation item 9); key pass
  through and extended keys (items 3, 4).

## R6. Per-viewer sessions (FR-019)

- **Decision**: one tmux server per project holds one base session `remo`
  whose windows are the terminals. Each viewer runs
  `new-session -t remo -s v-<random>` (a grouped session) with
  `destroy-unattached on` set on that viewer session, so it disappears when
  its client detaches and never ends a window. The base session has
  `destroy-unattached off` and lives while any window lives.
- **Rationale**: grouped sessions keep their own current window (**Read**),
  which gives each viewer its own shown terminal. `destroy-unattached on`
  exists in 3.4's minimum; `keep-group` is not needed because the base
  session is never attached.
- **Gated**: validation item 5 (the explorations used one session per
  terminal, not groups).

## R7. Stop rule terminal condition (FR-040 to FR-044)

- **Decision**: `remo-session-shell` keeps every existing condition (the
  lock, no other live `pid-*`, both keep-running markers, the `owner`
  record, the engine query, record match, no exec sessions) and adds, last,
  `remo_timeout 10 <runtime> exec … sh <tools>/remo-term idle`: only exit 0
  means "no terminal exists". The function that evaluates the rule moves to
  `remo-lib.sh` (`remo_stop_rule_check`) so `remo-host sessions list` and the
  menu can run it (FR-043) for projects whose `owner` record exists and whose
  container runs. A configuration change or `.devcontainer-rebuild` with
  terminals open prints one line and attaches without rebuilding (FR-044).
- **Rationale**: a detach now leaves the tmux server running in the
  container with no exec session open; today's inputs would read that as
  "stop" (**Tested** with zmx). The condition cannot be deferred to a later
  slice.

## R8. Migration from Zellij (FR-080 to FR-083)

- **Decision**: a shared task file
  `ansible/tasks/multiplexer_switch_probe.yml` runs before any host script is
  rendered (remote: at the top of `user_setup`'s host-script include; local:
  in `local_setup.yml`). It reuses today's probe (the
  `zellij list-sessions --no-formatting … | grep -F '[Created' | grep -vF
  EXITED` pipeline of `live_session_guard.yml`) and **counts only sessions
  whose name is a project in the host's index** (`projects.tsv` or the
  projects folder), so a person's own Zellij sessions on a local machine
  never block the switch. Any live project session sets
  `remo_switch_deferred: true`; host scripts, `host-info`, the `.bashrc`
  blocks, Zellij's configuration and binary are then left untouched, and a
  final task names the sessions and how to end them. Otherwise the switch
  runs: tmux role, host scripts, `host-info` with `multiplexer=tmux`,
  removal of remo's `config.kdl`/`layouts/minimal.kdl` only when their
  content equals what the last Zellij-era template rendered (the two
  templates' expected renders are kept as test fixtures and as
  `ansible/roles/user_setup/files/zellij-legacy/*.sha256`), the `.bashrc`
  hand-over block removed, the menu hook testing `REMO_TERMINAL` instead of
  `ZELLIJ`, the macOS `~/.local/state/remo/zellij` folder removed when
  empty, and a note that the Zellij binary is unused.
- **Rationale**: the existing guard's rule ("an upgrade must never hide live
  work") applied to the whole switch. A second run finds `host-info`
  already at `multiplexer=tmux` and changes nothing (Principle VII).
- **`--only`**: `ALL_TOOLS` replaces `zellij` with `tmux`; `--only zellij`
  raises `click.BadParameter` naming `tmux` (FR-083).

## R9. Host-info and capabilities (FR-082, FR-091)

- **Decision**: `host-info` gains `multiplexer=tmux`; `models/host_info.py`
  parses it (absent → `zellij`). `remo-host capabilities` reports
  `"zellij": false`, `"tmux": true`, and operations `terminals.count`,
  `terminals.list`. `sessions list` adds `"terminals": <int|null>` per
  project; `zellij_state` is `active` when terminals ≥ 1, else `absent`
  (never `exited`, never a new value: older CLIs reject unknown values in
  `lookup`). `sessions lookup` keeps its shape. `RemoteCapability` gains
  `tmux: bool = False`; `ProjectEntry` gains `terminals: int | None`.
- **Rationale**: the pre-connect probe already reads `host-info` in the same
  round trip; capabilities serve the deprecated console and other clients.
  `remo resume` needs no change (FR-074 is met by the `active` mapping).
- **Web console**: frozen; it keeps reading `zellij_state`. Its generated
  types are untouched (no FastAPI model changes), so no regeneration.
- **Slice 2 capability**: `terminal_selection=1` distinguishes the new
  `project-launch` from slice 1 on the existing pre-connect lookup. A host
  that lacks it cannot receive either flag. An explicit terminal lookup
  uses the existing runtime's `exec` directly, without starting or rebuilding
  a container. The usual stop rule runs when a successful view ends. A miss
  leaves the container and tab records untouched.

## R10. `--exec` through a terminal (FR-072)

- **Decision**: `project-launch --exec CMD` calls `remo-term view --exec CMD`
  (inside the container, or on the host for a project without one), which
  creates a new terminal whose program is `remo-term run` wrapping CMD and
  writing its exit status to a per-launch file in the tmux server's own
  `/tmp` folder; the viewer attaches, and when the window ends `view` exits
  with that status. The host reads only the `exec` exit status (FR-033).
  `--detach --exec` is unchanged (`remo_detach … exec … bash -lc` into the
  log file).
- **Rationale**: today's `REMO_EXEC_STATUS_FILE` channel crosses the
  container boundary through a host file written by a host-side shell; the
  new status stays on the side where tmux runs.

## R11. Nested sessions and environment (FR-005 to FR-007)

- **Decision**: the terminal program is `remo-term shell`, which unsets
  `TMUX` and `TMUX_PANE`, exports `REMO_INSTANCE`, `REMO_PROJECT`,
  `REMO_TERMINAL=<window index>`, `cd`s to the workspace and execs the
  login shell. `project-launch` and `project-menu` refuse when
  `REMO_PROJECT` equals the target project and `REMO_TERMINAL` is set (a
  plain project's terminal runs on the host, where the menu exists).
- **Rationale**: tmux sets `TMUX` in every pane; the person's own tmux
  inside a terminal must not see it (User Story 9, scenario 4).

## R12. Sockets and versions (FR-024, FR-025, FR-063)

- **Decision**: host side `~/.local/state/remo/tmux/<key>.sock` (folder
  0700, refused otherwise, as `remo_pin_session_dir` does); when the path
  exceeds 100 bytes, `/tmp/remo-tmux-<uid>/` (0700, owned, refused
  otherwise) with one line saying so. In containers
  `/tmp/remo-tmux-<uid>/<key>.sock`. `<key>` is the project name filtered to
  `[A-Za-z0-9._-]` plus the first 8 hex of the project dir's SHA-256.
  Beside each socket `<key>.tmux` records the absolute tmux path that
  started the server; `remo-term` attaches with it. The tmux role removes a
  `tmux/<ver>` or `container-tools/<ver>` folder only when no
  `*.tmux` record names it (host side; containers are checked when their
  project is next attached).

## R13. `remo local` (FR-062, FR-065; OQ-3 decided)

- **Decision**: `providers/local.check_prerequisites` detects `tmux` ≥ 3.4
  in place of `zellij` (Homebrew/apt install hints); `local_setup.yml`
  includes the tmux role's `container_tools.yml` with
  `remo_local_install: true`, downloading the Linux build for the engine's
  architecture (`uname -m` of the host on Linux; on macOS `arm64` →
  `aarch64`, `x86_64` → `x86_64`). The host-side tmux path is recorded in
  `local.env` as `REMO_TMUX`. `_note_sessions_outside_session_dir` becomes
  the migration notice; `_tool_path_dirs` drops zellij.
- **Rationale**: OQ-3 as decided; the role code is shared, only the
  variables differ (Principle II: no provider branching).

## R14. Test strategy (what can run here)

- **Decision**: everything is tested with the repo's existing harnesses:
  Jinja renders plus `bash -n` and real execution with PATH shims
  (`test_ansible_templates.py`, `test_session_shell.py`,
  `test_session_shell_container_ownership.py`,
  `test_project_launch_exec_status.py`); `ansible-playbook` task-file tests
  (`tests/ansible/`); and a **real tmux** (≥ 3.4, present in the dev
  container and installed with apt/brew in CI) for `remo-term` and the
  configuration, always on a private socket under a short temp folder
  (`tempfile.mkdtemp(prefix="rt", dir="/tmp")`, since pytest's `tmp_path`
  can exceed the socket length) and always `kill-server` in teardown. No
  test uses the default socket, a real project, a real container engine or
  a remo session.
- **CI**: the core test job gains `sudo apt-get install -y tmux`;
  `host-scripts-macos` swaps `zellij` for `tmux` in `brew install`.

## R15. Smoke tests

- **Decision**: `smoke-test.yml` prints the remo tmux version instead of
  `zellij --version` and drives `--exec` through a terminal (the `script
  -qec` wrapper stays). The incus pull-request smoke run is the only real
  provisioning check before merge; it does not attach interactively.

## R16. Release mechanics

- **Decision** (updated 2026-12-14): slice 1's squash commit uses
  `feat(sessions)!` with a `BREAKING CHANGE:` footer linking the tmux
  upgrade guide and stating the detach key change. Slice 0 uses
  `build(tmux): …` and slice 2 uses `feat(sessions): …`. Release-please
  collects both slices in #256. The published baseline is 4.4.2. Choose
  the version and approve publication after verifying the combined candidate.
- **Rationale**: `feat!`/`BREAKING CHANGE` signals the major bump. The
  direct upgrade and rollback trial covers the version transition users
  will take. See [quickstart B2](quickstart.md#b2-combined-candidate-on-a-real-host-before-merging-slice-1).

## Validation results — 2026-12-13

Integration starts at [slice 1](https://github.com/get2knowio/remo/pull/315)
commit `75c160cb233fb3c69b2c9b2e887537639281af6c` and main commit
`55f8233abde29b8aa67c14b57dda8d9b93fedfa0` (Spec 035).

| Check | Result |
|---|---|
| [tmux release](https://github.com/get2knowio/remo/releases/tag/tmux-3.8-r1) | GitHub metadata reports x86_64 SHA-256 `2482d900cc8ce05b1fed05de3ad2c9d34b39a232c33867c1ba61f9217724d027` and aarch64 SHA-256 `d000625b516c0334817e151daa570e8c067eb928792848a439e07f550154af23`. Both match the role pins. GitHub's attestation API returns one bundle for each digest. The release download returned HTTP 618 in the test environment. Byte rehash and cryptographic attestation verification of the downloaded archives are pending. |
| Deacon 0.5.0 | Both published archive digests match the role pins. On x86_64 Linux with Docker 29.9.2, `up --mount …,readonly` produced `Mounts[].RW == false`, a write failed inside the container, and `exec --workspace-folder` accepted a tar archive on stdin. Used a disposable Alpine container. |
| Reference CLI 0.92.0 | The npm archive matches the role's SHA-512 pin. The runtime rejected the read-only mount argument and passed a separate disposable container check without a tools mount, using `exec --workspace-folder` to unpack a tar stream. |
| Owner Part B (T055–T058) | NOT RUN. The full trial requires real Remo hosts, the one-hour agent run, a live 4.4.2 Zellij migration and rollback, nested container engines, the desktop and remote terminal matrix, and the decisions in [#311](https://github.com/get2knowio/remo/issues/311). |
| Release order (updated 2026-12-14) | `v4.4.2` is the stable baseline. Keep [#256](https://github.com/get2knowio/remo/pull/256) open while both slices qualify and merge. |
