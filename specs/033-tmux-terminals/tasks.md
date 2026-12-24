---

description: "Tasks for spec 033: tmux sessions with several terminals"
---

# Tasks: tmux Sessions With Several Terminals

**Input**: Design documents from `specs/033-tmux-terminals/`

**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md),
[data-model.md](data-model.md), [contracts/](contracts/), [quickstart.md](quickstart.md)

**Tests**: Required. Constitution VI (every conditional path, error/skip/abort
paths, no skip/xfail) and the spec's security and stop-rule requirements
demand test-backed verification. Tests come first in each phase.

**Scope of this run**: slice 0 (Phase 1) and slice 1 (Phases 2-10). Slice 2
(Phases 11-12) is follow-up, not executed now: T071 files it as an issue.

**Labels**: `[P]` parallelizable; `[USn]` user story; **`[OWNER]`** = run by
the owner by hand on real hosts or GitHub; the implementing agent does NOT
execute it and leaves it unchecked. Every agent task obeys the hard
invariants in [plan.md](plan.md#hard-invariants-pass-verbatim-to-every-subagent)
(in particular: never start or attach to a remo/zellij/tmux session against a
real project; tests use tmux only on private sockets in a short temp folder;
never run Ansible against a host; no commit or push).

**Pull requests**: Phase 1 can be opened as its own pull request
(`build(tmux): …`) as soon as it is done. Phases 2-10 form the slice 1 pull
request (`feat(sessions)!: …`), which stays a draft until T054 (digests)
and T055–T058 (owner trial, including direct 4.4.2 upgrade and rollback).
Keep the release PR #256 open through the merges of #315 and #321. Confirm
the combined release version and publication approval after it refreshes.

## Phase 1: Setup — slice 0, the tmux build pipeline

**Purpose**: produce remo's static tmux as attested GitHub release assets
(FR-060, FR-064); contract [tmux-release.md](contracts/tmux-release.md).

- [X] T001 [P] Write tests first in tests/unit/test_tmux_build_workflow.py: parse .github/workflows/tmux-build.yml with YAML and assert the `pull_request` trigger has a paths filter on `scripts/tmux/**` and the workflow file and no publish step runs on it; `workflow_dispatch` has `release` (validated against `^[0-9]+\.[0-9]+[a-z]?-r[0-9]+$` in a step) and `publish` (boolean, default false) inputs; the matrix is exactly x86_64 on ubuntu-24.04 and aarch64 on ubuntu-24.04-arm; the publish job is conditioned on `inputs.publish`, has `contents: write`, `id-token: write`, `attestations: write`, creates the release with `make_latest` false (or `--latest=false`) and never `prerelease`, uploads both tarballs and `SHA256SUMS`, and runs `actions/attest-build-provenance` on both tarballs; the tag is `tmux-${release}`
- [X] T002 [P] Create scripts/tmux/sources.sha256 (sha256sum -c format) pinning the tmux 3.8, libevent 2.1.x-stable and ncurses 6.x source tarballs with their upstream URLs in a header comment; the digests are taken from the upstream release pages' published checksums by the owner if the agent has no network (leave the file with the three lines and a clear `REPLACE` marker only if unavailable, and record that in the report; the build fails on a marker)
- [X] T003 Create scripts/tmux/build.sh (`set -euo pipefail`, `shellcheck` clean) per contracts/tmux-release.md: args `<arch> <out-dir> <release>`; fetch sources, `sha256sum -c scripts/tmux/sources.sha256` before unpacking; build static against musl in the pinned Alpine image (by digest); verify `tmux -V` reports 3.8 and the binary is statically linked; `tic -x -o terminfo` for tmux-256color, xterm-256color, screen-256color; copy tmux, libevent and ncurses licence files to `licenses/`; tar with only `bin/tmux`, `terminfo/…`, `licenses/…` members (no absolute paths, no links) (FR-031 terminal descriptions, FR-064 licences)
- [X] T004 Create .github/workflows/tmux-build.yml per contracts/tmux-release.md, every action pinned by full commit SHA (tests/unit/test_workflow_action_pins.py must pass), no PyPI action (tests/unit/test_release_workflows.py must pass); make T001 pass
- [X] T005 [P] Add `actionlint` and `shellcheck scripts/tmux/build.sh` to the existing lint step in .github/workflows/ci.yml only if CI already runs actionlint/shellcheck somewhere; otherwise rely on T001 and note it in the report (do not add a new CI job)
- [X] T006 [P] Document the pipeline in CONTRIBUTING.md (a "remo's tmux build" section: how to dispatch, the `tmux-<release>` tag, `make_latest=false` and why, how digests reach ansible/roles/tmux/defaults/main.yml) and add scripts/tmux/ to the repository-root scripts list in CLAUDE.md and AGENTS.md

**Checkpoint**: slice 0 pull request ready (`build(tmux): static tmux build published as a non-latest GitHub release`).

- [X] T007 [OWNER] Merge the slice 0 pull request, then run quickstart.md B0: `gh workflow run tmux-build.yml --repo get2knowio/remo -f release=3.8-r1 -f publish=true`; check the release, `gh attestation verify`, and that `releases/latest` still points at the newest `v*` release; hand the two digests from `SHA256SUMS` to T054

---

## Phase 2: Foundational — tmux role, `remo-term`, configuration (blocks every story)

**Purpose**: the pieces every surface uses. Contracts:
[remo-term.md](contracts/remo-term.md), [tmux-config.md](contracts/tmux-config.md).

- [X] T008 [P] Tests first in tests/unit/test_tmux_pins.py: load ansible/roles/tmux/defaults/main.yml; every entry of `tmux_releases` (and `tmux_release`, which must be in it) matches the data-model.md `ToolFolder.release` pattern and has 64-lowercase-hex `ToolFolder.sha256` values for both `x86_64` and `aarch64`; fail with the missing release/arch named (FR-061); covers FR-060/FR-061 pins
- [X] T009 [P] Tests first in tests/ansible/test_tmux_role.py (pattern of the former test_zellij_live_session_guard.py: temp playbook, real task file, `ansible-playbook` against localhost with `connection: local`, a temp HOME, a local `file://` tarball fixture built in the test, and `tmux_download_base` pointed at it): digest match → unpacked into `ToolFolder.host_build` and `ToolFolder.container_tools` (data-model.md) with `VERSION`, `tmux.conf`, `remo-term`; second run `changed=0`; digest mismatch → failed with both digests in the message; release missing from `tmux_sha256` → failed naming it; `remo_local_install: true` → no host build, container tools only; prune removes an old release folder only when no `*.tmux` record names it (data-model.md `ToolFolder.removal`)
- [X] T010 Create ansible/roles/tmux/defaults/main.yml per contracts/tmux-release.md (`tmux_release`, `tmux_releases`, `tmux_sha256` with the two values left as clearly-invalid placeholders that make T008 fail until T054, `tmux_download_base`), and ansible/roles/tmux/meta/main.yml if the repo's roles have one
- [X] T011 Create ansible/roles/tmux/tasks/container_tools.yml: map `ansible_architecture`/`uname -m` (`arm64` → `aarch64`) to the build arch; `get_url` with `checksum: "sha256:{{ tmux_sha256[tmux_release][arch] }}"` after an `assert` that the pin exists (message names the release and arch); unpack into `~/.local/share/remo/container-tools/<release>/`; render templates/tmux.conf.j2 and templates/remo-term.sh.j2 (0555) there; write `VERSION`; skip download when `VERSION` matches; owner/group omitted when `remo_local_install | default(false)`; every registered var with `| default()` (Principle V) (FR-031, FR-061, FR-065)
- [X] T012 Create ansible/roles/tmux/tasks/main.yml: the host build into `~/.local/share/remo/tmux/<release>/` (same verify-then-unpack, configured hosts only, `when: not (remo_local_install | default(false))`), include container_tools.yml, include prune.yml; create ansible/roles/tmux/tasks/prune.yml per T009
- [X] T013 [P] Tests first in tests/unit/test_tmux_config.py, using a real tmux ≥ 3.4 (fail, never skip, when missing) on a private socket under `tempfile.mkdtemp(prefix="rt", dir="/tmp")` with `-f` the rendered tmux.conf and `kill-server` in teardown: `show -g prefix` is `C-]`, `prefix2` none; `list-keys -T prefix` lists exactly the FR-012 keys; `list-keys -T root` has only the `MouseDown1Status` binding and tmux's pane mouse defaults; `escape-time` ≤ 10; `base-index 1`, `renumber-windows off`, `window-size latest`, `extended-keys on`, `focus-events on`, `set-clipboard on`, `allow-passthrough off`, `mouse on`, `status-position bottom`; `display -p` of the status format with one window contains `detach: Ctrl-] d` and no window list, with two windows contains both numbers in the same line; at a 20-column client width the hint is `C-] d` (FR-010, FR-011, FR-013, FR-014, FR-015, FR-017, FR-018, FR-120, FR-121, FR-122; SC-002, SC-004 via `status-interval 1`)
- [X] T014 Create ansible/roles/tmux/templates/tmux.conf.j2 per contracts/tmux-config.md; make T013 pass
- [X] T015 [P] Tests first in tests/unit/test_remo_term.py: render remo-term.sh.j2; run it under `sh` (dash) and, when present, `busybox sh`, against a real tmux on a private socket folder (override via `TMPDIR`/`--dir` in a short temp folder), with a fake login shell; cover every verb and exit status in contracts/remo-term.md: `view` creates terminal 1 (driven detached via `tmux` `-d`/control of the test, never attaching the test's own terminal), `new` returns the lowest free number after an `end` (Terminal.number, data-model.md), cap 32 → exit 5 (Terminal cap), `list` lines match the contract pattern and `name` filters characters (Terminal.name), `busy`/`idle` both outcomes, `end N` unknown → 4, `attach N` unknown → 4, socket folder with mode 0755 or another owner → 6 (Session.socket), tmux older than 3.4 (a shim printing `tmux 3.3a`) → 3, `--project` invalid → 2, the `<key>.tmux` record written before the server and used for attach (Session.tmux_record, FR-063), `Session.key` derivation including truncation, terminal env has `REMO_TERMINAL` and no `TMUX`/`TMUX_PANE` (Terminal.env), `view --exec 'exit 7'` exits 7 (R10), long socket path falls back to `/tmp/remo-tmux-<uid>/` (FR-025) (FR-002 cap, FR-003, FR-004, FR-005, FR-007, FR-020 every verb, FR-024 `-S`/`-f` always passed, FR-025, FR-063)
- [X] T016 Create ansible/roles/tmux/templates/remo-term.sh.j2 (POSIX sh, `shellcheck -s sh` clean; the test renders and shellchecks it) implementing contracts/remo-term.md including the internal `shell` and `run` verbs and the per-viewer grouped session of research.md R6 (`Viewer.session`, `Viewer.mouse`, `Viewer.status` in data-model.md); make T015 pass
- [X] T017 Add to ansible/roles/user_setup/templates/remo-lib.sh.j2: `remo_tmux_socket_dir` (host-side folder rule of FR-025 with the 0700/owner refusal and the `/tmp` fallback message), `remo_tools_dir` (the current release's container-tools folder), `remo_host_tmux` (configured host: `~/.local/share/remo/tmux/<release>/bin/tmux`; local host: `REMO_TMUX` from local.env); remove `remo_pin_session_dir`; extend tests/unit/test_ansible_templates.py for each function's success and refusal paths
- [X] T018 Include the tmux role from ansible/tasks/configure_dev_tools.yml under `configure_tmux | default(true)` in place of the zellij role include (configure_zellij), keeping the comment block accurate
- [X] T019 [P] In src/remo_cli/core/validation.py replace `zellij` with `tmux` in `ALL_TOOLS`; `--only zellij`/`--skip zellij` raise `click.BadParameter` with the contracts/cli.md message (FR-083) — the check lives where `--only` is parsed today; tests in tests/unit/cli/test_configure_cmd.py (and the existing validation tests) for `--only tmux` → `-e configure_tmux=…` and the zellij error

**Checkpoint**: role, helper and configuration tested in isolation.

---

## Phase 3: User Stories 1, 2, 3 — terminals that keep running, the status row, tabs (P1) 🎯 MVP

**Goal**: `remo shell -p` lands in a tmux session (inside the dev container
when there is one) with one status row; `Ctrl ]` then `c` opens more
terminals shown as tabs; everything survives a dropped connection.

**Independent Test**: render the host scripts and drive them with the stateful
`devcontainer`/`docker` stubs of tests/unit/test_session_shell_container_ownership.py
plus a real tmux on private sockets standing in for the container's tmux
(the stub `exec` runs its command locally); assert terminals survive the
viewer's exit and a second `view` sees them. Real-host check: T056.

- [X] T020 [P] [US1] Tests first in tests/unit/test_session_shell_terminals.py: session shell invoked by project-launch for a dev-container project runs, in order, the engine check, the config-hash check, `up` (with `--mount type=bind,source=<container-tools>,target=/opt/remo,readonly` only when the container is being created: first up or consented rebuild), the tools probe, then `exec … sh /opt/remo/<release>/remo-term --project P --dir <workspace> view` (or `/tmp/remo-tools/<release>/remo-term` after a stream); the stub records argv; no host-side tmux process is ever started for a dev-container project (FR-021, invariant 12); host never reads stdout of the probe (FR-033) (FR-001 one session per project through every entry point: project-launch, project-menu, `remo-host sessions attach`, the ssh menu command; FR-005, FR-021, FR-022, FR-030: assert nothing is written inside the project folder or its `.devcontainer/`)
- [X] T021 [P] [US1] Tests first (same file): tools probe finds nothing → the tar stream runs with the fixed unpack script and then `view`; stream exits 3 (no `tar`) → message that the container must be recreated to get the mount and a consent prompt on a TTY, no recreation without "yes", refusal without a TTY (FR-032); probe finds the mount → no stream
- [X] T022 [US1] Rewrite ansible/roles/user_setup/templates/remo-session-shell.sh.j2: no `ZELLIJ_SESSION_NAME` gating; invoked as `remo-session-shell --project P [--exec CMD]` by project-launch/project-menu; keep the engine check, hash and rebuild logic, registration and `pid-*` files; add the `--mount` on create (template variable `remo_container_tools_mount` built from `devcontainer_cli_bin`, so deacon and the reference CLI both get it), the probe/stream of research.md R4, and `exec`'s command `remo-term view` (no shell `exec`, the script waits as today); make T020-T021 pass
- [X] T023 [US1] Rewrite ansible/roles/user_setup/templates/project-launch.sh.j2: remove every zellij call and the `XDG_RUNTIME_DIR`/`remo_pin_session_dir` pins; dev-container project → `remo-session-shell --project P`; plain project → `remo-term view` on the host with `remo_host_tmux`; keep `remo-host sessions record` and the `--detach` branch unchanged; nested refusal when `REMO_TERMINAL` is set and `REMO_PROJECT` equals P (FR-007, contracts/cli.md); update tests/unit/test_project_launch_tab_record.py and test_project_index.py for the new launch argv (FR-006, FR-023, FR-070)
- [X] T024 [US1] Rewrite ansible/roles/user_setup/templates/project-menu.sh.j2: launch through the same path as T023; delete `cleanup_exited_sessions`, the corrupted-session retry and the cache wipe; the ⚡ mark when `remo-host`'s terminal count (T029) is ≥ 1 (slice 2 shows the number); detaching returns to the menu (FR-075); nested refusal; update the tests that render the menu (tests/unit/test_ansible_templates.py)
- [X] T025 [US1] Update ansible/roles/user_setup/tasks/main.yml `.bashrc` blocks: PROJECT MENU guard tests `-z "$REMO_TERMINAL"` instead of `-z "$ZELLIJ"` (keep `REMOTE_CONTAINERS` and `REMO_MENU`); remove the DEVCONTAINER AUTO-START hand-over block (blockinfile `state: absent` with the same marker); update tests/unit/test_bashrc_menu_hook.py for both sides (inside a remo terminal no menu; plain ssh login menu)
- [X] T026 [P] [US2] Tests first in tests/unit/test_tmux_config.py: `send-keys` of each key of User Story 2 scenario 2 into a pane running `od -c` arrives unchanged; `C-]` `C-]` delivers one `0x1d`; `C-]` then an unbound key delivers nothing; `C-]` `d` detaches a control-mode client (`tmux -C`) of a grouped session while the window keeps running; with `--mouse off` the viewer session shows `mouse off` and the hint text is still in the status format (FR-123) (FR-010, FR-011, FR-012, FR-123)
- [X] T027 [P] [US3] Tests first in tests/unit/test_remo_term.py: two grouped viewer sessions select different windows (FR-019); a window created in one appears in the other's `#{session_windows}`; ending window 2 of 1,2,3 keeps 1 and 3 and the next `new` is 2 (FR-004); `name` shows in the window list on both viewers (US3.6) (FR-017, FR-018, FR-019; SC-004)
- [X] T028 [US1] Update src/remo_cli/models/host_info.py (`HostInfo.multiplexer`, data-model.md; absent or unknown → `zellij`) and ansible/roles/user_setup/templates/host-info.j2 (`multiplexer=tmux`); tests in tests/unit/test_host_info.py for present/absent/unknown
- [X] T029 [US1] Update ansible/roles/user_setup/templates/remo-host.sh.j2 per contracts/remo-host-protocol.md: drop `has_zellij`, `load_zellij_states`, the per-verb `XDG_RUNTIME_DIR` pins; `capabilities` reports `zellij: false`, `tmux` and the `terminals.count`/`terminals.list` operations; `sessions list` adds `terminals` (data-model.md `ProjectEntry.terminals`: count through `remo-term count` with a 2 s `remo_timeout`, in the container via the runtime's `exec` only when it is running, `null` on timeout/failure, lines validated against the contract pattern) and maps `zellij_state` per `ProjectEntry.zellij_state`; `sessions lookup` uses the same mapping; tests in tests/unit/test_ansible_templates.py (capabilities JSON, list with running/stopped/timeout/malicious output such as `3; rm -rf /` or `../x`, lookup mapping) (FR-073 `terminals` field, FR-082 capabilities, FR-091; FR-074: `remo resume` treats a project with ≥ 1 terminal as live through the `active` mapping, pinned by an added case in tests/unit/core/test_resume.py that feeds a new-host lookup payload)
- [X] T030 [P] [US1] Update src/remo_cli/models/capability.py (`RemoteCapability.tmux`) and src/remo_cli/core/remo_host_client.py (`ProjectEntry.terminals`, int or None, tolerant parse; `zellij_state` handling unchanged); tests in tests/unit/models/test_capability.py and tests/unit/core/test_remo_host_client.py (old payload without the new keys still parses; `terminals: null`)
- [X] T031 [US1] Pending-host notice: in src/remo_cli/core/ssh.py (or where `probe_host_tools`' result is consumed for `remo shell`/`remo resume`, src/remo_cli/cli/shell.py `connect_to_host`), when `HostInfo.multiplexer != "tmux"` and the host has a `.remo-version`, print the contracts/remo-host-protocol.md line once and connect unchanged; no new SSH call (pin with tests/unit/core/test_host_access_ssh_baseline.py unchanged); tests in tests/unit/cli/test_shell.py for tmux/zellij/absent (FR-082)
- [X] T032 [US1] `--exec` through a terminal (FR-072, R10): project-launch `--exec CMD` → `remo-session-shell --project P --exec CMD` → `remo-term view --exec CMD` (plain project: host `remo-term view --exec`); remove `REMO_EXEC_STATUS_FILE`'s zellij-era path and keep the host's exit status as the runtime `exec`'s exit status; rewrite tests/unit/test_project_launch_exec_status.py with a fake runtime that runs `remo-term` against a real tmux on a private socket: status 0, 7, existing terminals untouched, a session that already exists still runs CMD (behaviour change recorded in the spec's 2026-12-06 corrections)
- [X] T033 [US1] US1.6: when the container was stopped by someone else while the `<key>.tmux` record exists, the session shell says the terminals were lost with the container, removes the stale record, starts the container and creates terminal 1 (remo-term `view` on a missing server); test in tests/unit/test_session_shell_terminals.py; the same for a vanished host-side server (Edge Cases)

**Checkpoint**: MVP — sessions, status row and tabs work against shims and a real local tmux.

---

## Phase 4: User Story 4 — the container stays up while any terminal exists (P1)

**Goal**: FR-040 to FR-044. **Independent Test**: the stateful stub harness
with `remo-term idle` answering 0, 1, an error, and a 10 s hang.

- [X] T034 [P] [US4] Tests first in tests/unit/test_session_shell_container_ownership.py (extend; every existing case must still pass unchanged apart from the new condition, FR-041): viewer exits with terminals left → no stop, message says terminals are open; `idle` exits 0 and every old condition holds → stop with today's message; `idle` exits 1, 2, 124 (timeout) or the exec fails → no stop (FR-040); each keep-running marker → no stop with today's message; lock not taken → today's message
- [X] T035 [US4] Move the exit decision of remo-session-shell.sh.j2 into `remo_stop_rule_check` in remo-lib.sh.j2 (same order as today, lock first) and add the `remo_timeout 10 … remo-term idle` condition last; the session shell calls it after `view` returns; make T034 pass; the function takes the project dir and runtime as arguments so spec 032's editor launcher can call it (FR-042)
- [X] T036 [US4] FR-043: `remo-host sessions list` and `project-menu` call `remo_stop_rule_check` for projects with `terminals == 0`, an `owner` record and a running container; no timer, no background process; tests in tests/unit/test_ansible_templates.py (stops only when all conditions hold; never when `terminals` is `null`)
- [X] T037 [US4] FR-044 / US4.7: with a pending rebuild (hash change or `.devcontainer-rebuild`) and `idle` ≠ 0, print one line "A rebuild is pending; it would end N terminals. End them, then attach again." (N from `count`, digits only) and attach without rebuilding; tests for both sides in tests/unit/test_session_shell_terminals.py

**Checkpoint**: the stop rule matches FR-040 to FR-044 in every scenario of US4.

---

## Phase 5: User Story 5 — nothing new crosses the boundary or the network (P1)

**Goal**: pin invariants 11-16 with tests. **Independent Test**: the
assertions below; real-host part T056 (SC-007).

- [X] T038 [P] [US5] tests/unit/test_session_shell_terminals.py: across every launch path (view, exec, stream, stop check, count) the recorded runtime and engine argv never contain a socket path, `docker.sock`, `podman.sock`, `/run/user`, `TMUX`, `ZELLIJ`, or a `--mount` other than the read-only container-tools mount; no host-side `tmux` invocation for dev-container projects (invariants 11, 12)
- [X] T039 [P] [US5] tests/unit/test_ansible_templates.py: a malicious fake `remo-term` that prints control characters, `$(touch /tmp/x)`, paths and very long lines for `list`/`count` → `sessions list` reports `null` or ignores the lines, no file is created, nothing is evaluated (FR-033, US5.5)
- [X] T040 [P] [US5] Static guard test in tests/unit/test_ansible_templates.py: render every host-side template (remo-session-shell, project-launch, project-menu, remo-host, remo-lib, devshell) and assert that every `tmux` invocation goes through `remo_host_tmux` with `-S` under the host socket folder and is reachable only on the plain-project path, and that no template invokes `tmux`/`zellij` with a path under `/tmp/remo-tmux-`, `/opt/remo` or `/tmp/remo-tools` (FR-022, invariant 12); and that no host script opens a TCP listener (`nc -l`, `socat`, `python -m http.server`, `--listen`) (US5.6, invariant 16)

---

## Phase 6: User Story 8 — upgrade a host from Zellij (P1)

**Goal**: FR-080 to FR-083, FR-090; contract [migration.md](contracts/migration.md).
**Independent Test**: tests/ansible/test_multiplexer_switch.py runs the probe
and switch task files twice against a temp HOME with a fake `zellij`.

- [X] T041 [P] [US8] Tests first in tests/ansible/test_multiplexer_switch.py (port the probe cases of tests/ansible/test_zellij_live_session_guard.py): no zellij binary → switch; live session named after an indexed project → deferred, scripts/host-info/.bashrc/Zellij files untouched and the final message names `zellij kill-session <name>` and the upgrade command; a live session not named after a project (a person's own) → switch; EXITED only → switch; `host-info` already `multiplexer=tmux` → probe skipped; switch run twice → second `changed=0`; legacy `config.kdl` equal to a listed digest → removed, edited → kept with a note; empty `~/.local/state/remo/zellij` removed, non-empty kept; the "binary unused" note printed (FR-080, FR-081, FR-083 deferral message; Principle VI fresh system and existing state)
- [X] T042 [US8] Create ansible/tasks/multiplexer_switch_probe.yml per contracts/migration.md (moved probe, project-name filter, `failed_when: false`, `| default()` everywhere) and include it before host scripts render in ansible/roles/user_setup/tasks/main.yml and in ansible/local_setup.yml; gate ansible/roles/user_setup/tasks/host_scripts.yml, the `.bashrc` edits and the tmux role's script-affecting tasks on `not remo_switch_deferred` (FR-080, FR-081)
- [X] T043 [US8] Create ansible/roles/user_setup/files/zellij-legacy.sha256 with the SHA-256 of every distinct render of the former config.kdl.j2 and layouts/minimal.kdl.j2 (compute from `git log -p -- ansible/roles/zellij/templates/` renders with the role's defaults; document the method in a header comment); add the removal and the "binary unused" note tasks; make T041 pass
- [X] T044 [US8] Remove ansible/roles/zellij/ entirely, tests/ansible/test_zellij_live_session_guard.py, tests/unit/test_zellij_socket_dir.py, tests/unit/test_session_dir_pin.py, the top-level project-menu.sh, `zellij_session_name` from ansible/group_vars/all.yml and ansible/roles/user_setup/defaults/main.yml, and the Zellij tab rename and pins from ansible/roles/user_setup/templates/devshell.sh.j2 (FR-090); fix the comment in ansible/roles/deacon/tasks/main.yml that cites roles/zellij
- [X] T045 [P] [US8] Update the summary/comment lines naming Zellij in ansible/incus_site.yml, ansible/incus_configure.yml, ansible/proxmox_site.yml, ansible/proxmox_configure.yml (if present), ansible/ssh_configure.yml, plugins/ec2/src/remo_provider_ec2/ansible/aws_configure.yml, aws_site.yml, plugins/hetzner/src/remo_provider_hetzner/ansible/hetzner_configure.yml, hetzner_site.yml (paths as in the tree), plus `configure_zellij` → `configure_tmux` wherever those plays pass it; run the plugin suites (`uv sync --all-extras && uv run --no-sync pytest plugins/hetzner/tests plugins/ec2/tests`)
- [X] T046 [US8] Rewrite the remaining Zellij expectations across the test suite (the 32 modules and the JSON fixture listed in the spec's 2026-12-06 corrections; web tests keep `zellij_state` as a field name) so `uv run --no-sync pytest` is green with no Zellij behaviour asserted except the switch probe and the frozen console's field name; `grep -rni zellij src/ ansible/ tests/ plugins/` afterwards shows only those
- [X] T047 [US8] Update src/remo_cli/cli/added.py (configure docstring), src/remo_cli/providers/added.py (confirm prompt) and the comment in src/remo_cli/cli/web.py to say tmux; adjust their tests' expected strings

**Checkpoint**: a host with live Zellij sessions is never switched; a clean one is switched once.

---

## Phase 7: User Story 9 — projects without a dev container, and local hosts (P2, required in slice 1)

**Goal**: FR-006, FR-023, FR-062, FR-065; OQ-3 as decided.

- [X] T048 [P] [US9] Tests first in tests/unit/providers/test_local.py: `check_prerequisites` requires tmux ≥ 3.4 (shim printing `tmux 3.8`, `tmux 3.3a`, missing) with the Homebrew/apt hint, no longer requires zellij; `setup` refuses (typed error) when tmux is missing or too old on Linux and macOS alike; `_tool_path_dirs` includes the tmux dir and not zellij; local.env records `REMO_TMUX`; the migration notice replaces `_note_sessions_outside_session_dir`
- [X] T049 [US9] Update src/remo_cli/providers/local.py per T048 (`_PACKAGES`, `ZELLIJ_URL` → tmux URL, `check_prerequisites`, `_tool_path_dirs`, setup notice) and ansible/local_setup.yml (switch probe, `include_role: tmux, tasks_from: container_tools` with `remo_local_install: true`, `REMO_TMUX` in local.env); update tests/unit/test_local_setup_playbook.py (run twice → `changed=0`; container tools present; nothing written outside `~/.local/{share,state}/remo`, `~/.local/bin`, `~/.config/remo`)
- [X] T050 [P] [US9] Tests in tests/unit/test_session_shell_terminals.py for a plain project: the host-side `remo-term view` uses `remo_host_tmux` and the host socket folder; the person's default tmux socket (`/tmp/tmux-<uid>/default`, simulated by a running private server at that path in a temp `TMUX_TMPDIR`) is never touched and `tmux ls` on it does not list remo's sessions (US9.3)
- [X] T051 [US9] US9.4/US9.5: the person's own tmux inside a remo terminal starts without the nesting warning (no `TMUX` in env, covered by T015) and the nested `remo shell` refusal (T023) — add the macOS-path variant to tests run by the `host-scripts-macos` CI job (BSD `stat`/`mktemp` portability in remo-lib functions of T017)

---

## Phase 8: User Stories 10 and 11 — two screen sizes; ending a terminal (P3)

- [X] T052 [P] [US10] tests/unit/test_tmux_config.py: two control-mode clients of different sizes on one window; after keys from the narrow one the window takes its size, after keys from the wide one its size; attaching without typing does not resize (`window-size latest`)
- [X] T053 [P] [US11] tests/unit/test_tmux_config.py and test_remo_term.py: `C-]` `x` on an idle shell kills the window at once; on a window whose foreground is `sleep 100` it shows the confirmation prompt naming `sleep` and ends it only on `y`; a second viewer on that window moves to another window, or its session ends when it was the last (US11.3); `remo-term end N` ends it with no prompt (FR-050)

---

## Phase 9: Owner-run validation and the digests (gates slice 1's merge)

- [X] T054 Replace the placeholder digests in ansible/roles/tmux/defaults/main.yml with the two values from the published `SHA256SUMS` (T007), and set `tmux_release`/`tmux_releases` to the published release; run tests/unit/test_tmux_pins.py and tests/ansible/test_tmux_role.py (this task needs only the two hex values from the owner; it does not download anything)
- [ ] T055 [OWNER] quickstart.md B1 items 1-7 on one Linux host over real ssh (no remo code), including **Claude Code running in a terminal for an hour** (item 3); record results in a "Validation results" section of research.md; any failure goes back to the owner before slice 1 merges
- [ ] T056 [OWNER] quickstart.md B2 on that host with a pinned combined candidate that includes both tmux slices. Record the candidate SHA and run User Stories 1-5 and 9-11, SC-001, SC-002, SC-003, SC-005, SC-006, SC-007, SC-010.
- [ ] T057 [OWNER] quickstart.md B2 "Upgrade from Zellij" and "Rollback to 4.4.2": start at 4.4.2 with a live Zellij project session, verify deferral and continued attachment, end the session, rerun the upgrade, verify idempotency and first attach to the existing container (US8, SC-009), then restore the legacy CLI and host path and verify project data and attachment. Also run SC-011 tampered digest.
- [ ] T058 [OWNER] quickstart.md B1 item 8 and B2 "Each host type": Incus or Proxmox (nested Docker), rootless Podman, a local macOS host (`remo local setup`, desk and over ssh from another workstation), local Linux; B1 item 9 (status row and mouse in macOS Terminal, iTerm2, a Linux terminal, Windows Terminal, a phone ssh app; mouse off)

---

## Phase 10: Polish, documentation, CI (slice 1)

- [X] T059 [P] README.md: sessions are tmux; several terminals; keys (`Ctrl ]` then `d` detach, `c`, `n`/`p`, digits, `x`, `,`, `[`, `?`, `Ctrl ]` twice); the status row and clicking; mouse and the `tmux-mouse-off` marker with the selection modifier; the stop rule's new condition; the Ctrl d change (FR-110, FR-123)
- [X] T060 [P] docs/local.md: tmux detected (≥ 3.4) instead of Zellij; the container tmux downloaded into `~/.local/share/remo/` with the digest check; **the amendment of spec 029's "remo never installs anything locally"** stated plainly; remo's own socket and config, the person's tmux untouched (closes #298's concern); migration on a local host
- [X] T061 [P] docs/ec2.md, docs/hetzner.md, docs/incus.md, docs/proxmox.md, docs/ssm-connector.md, docs/provider-plugins.md: replace Zellij wording; `--only tmux`; suggest `init: true` for images without an init process (Edge Cases)
- [X] T062 [P] docs/web-session-interface.md (frozen console: attaches through tmux now; `zellij_state` kept for compatibility), docs/remo-web-speckit-input.md, docs/remo-web.html and docs/examples/orbstack-cloud-init.yaml: correct or mark historical the Zellij references
- [X] T063 [P] ansible/README.md: the tmux role, the container tools folder, the switch probe and deferral, removal of the zellij role
- [X] T064 [P] CONTRIBUTING.md and [the tmux upgrade guide](../../docs/upgrading-to-tmux.md) describe the detach key change, the status row, live Zellij deferral and the rollback procedure (FR-016, Migration 6). Link the guide from the squash commit's `BREAKING CHANGE:` footer so release-please carries it into CHANGELOG.md.
- [X] T065 CLAUDE.md and AGENTS.md: structure diagram (roles/tmux, removed roles/zellij, templates comments, scripts/tmux, new workflow), the "Host scripts (macOS)" gate row (Homebrew bash + tmux + fzf), Active Technologies line for 033, Recent Changes entry for 033 with the displaced oldest entry moved to docs/feature-history.md (do not run update-agent-context.sh blindly: it drops entries); `uv run --no-sync pytest tests/unit/test_docs_structure.py tests/unit/test_docs_examples.py tests/unit/test_docs_runtime_claims.py`
- [X] T066 [P] .github/workflows/ci.yml: install tmux (`sudo apt-get install -y tmux`) in every job that runs the core pytest suite; `host-scripts-macos`: `brew install bash tmux fzf`, and its test list swaps the removed Zellij modules for test_remo_term.py, test_tmux_config.py and test_session_shell_terminals.py
- [X] T067 [P] .github/workflows/smoke-test.yml: print the remo tmux version (`~/.local/share/remo/tmux/*/bin/tmux -V`) instead of `zellij --version`; drive `--exec` through a terminal (keep the `script -qec` wrapper and marker file); tests/unit/test_smoke_test_scope.py stays green
- [X] T068 Package data: ensure the new role, templates and task files ship in the wheel (pyproject package-data/include rules as for spec 029) and that scripts/check_plugin_wheels.sh asserts `ansible/roles/tmux/templates/remo-term.sh.j2`, `tmux.conf.j2` and `ansible/tasks/multiplexer_switch_probe.yml`, and no longer any zellij role file (Constitution IX, Tier 2)
- [X] T069 Run the full gates: `uv sync --all-extras --no-extra hetzner --no-extra ec2 && uv run --no-sync pytest`; plugin suites; `uv run ruff check src/remo_cli`; `uv run mypy src/remo_cli`; `grep -rn '\.rc ==\|\.stdout' ansible/` review; `shellcheck` of the rendered remo-term; record pre-existing failures separately; `tests/unit/test_architecture_provider_literals.py` stays green (FR-100); host-script tests also run on the macOS job (FR-101)
- [X] T070 File follow-up issues with `gh issue create --repo get2knowio/remo` (no private details): (a) pin the reference `@devcontainers/cli` version installed by roles/devcontainers (it is unpinned from npm); (b) confirm or replace the gated decisions after the owner's validation (R4 mount flags, R5 click binding, R6 grouped sessions, FR-026 ghost viewers), if T055-T058 change them; (c) `remo-term status-line` project status (spec "Future project status"); (d) zmx under tmux per terminal (OQ-1, decided later). Record the numbers in this file
  - **Filed**: (a) get2knowio/remo#310, (b) #311, (c) #312, (d) #313.
  - *(2026-12-23)* (c) #312 built: `remo-term status-line`, `--status on|off`, the `~/.config/remo/tmux-status-on` marker and the status-row segment (spec amendment in "Status Row and Future Project Status"; tests in test_remo_term.py, test_tmux_config.py, test_session_shell.py).
- [X] T071 File the slice 2 issue (`gh issue create --repo get2knowio/remo`, title "spec 033 slice 2: `remo shell --new/--terminal` and terminal counts"), body listing Phases 11-12 below; comment on issue #306 that the Zellij half is done by this feature and the deacon half remains; record the numbers here
  - **Filed**: slice 2 issue get2knowio/remo#314; comment on #306 posted (the Zellij half is done by this feature, the deacon half remains).

**Pull request text (parent)**: closes #298 and #307 (`Closes #298`, `Closes #307`), links #306 (Zellij half), #303, #256 (combined release) and the slice 0 pull request, and records Tier 2 and owner-run evidence.

---

## Phase 11 (slice 2): User Story 6 — terminals from the command line (P2)

- [X] T072 [US6] Tests first in tests/unit/cli/test_shell.py: `--new` and `--terminal N|NAME` require `-p`, are refused with `--exec`/`--detach` (FR-071), are refused before connecting on a pending or older host with the upgrade command (US6.6, `PreconditionError`)
- [X] T073 [US6] src/remo_cli/cli/shell.py options and src/remo_cli/core/ssh.py `build_project_launch_remote_cmd(project, detach, exec_cmd, new=False, terminal=None)` (quoted `--new`/`--terminal`); every existing argv byte-identical (tests/unit/core/test_host_access_ssh_baseline.py)
- [X] T074 [US6] project-launch.sh.j2 and remo-session-shell.sh.j2 pass `--new`/`--terminal` to `remo-term view`; unknown terminal → message with the list (validated lines only) and exit without changes (US6.3); template tests
- [X] T075 [US6] README.md and docs: the two flags

## Phase 12 (slice 2): User Story 7 — see which projects have terminals (P2)

- [ ] T076 [US7] project-menu.sh.j2: show the count (or `?`) in place of ⚡ and in the legend; delete/rebuild confirmations name the count (FR-092); template tests. Menu counts and the host delete confirmation are covered by tests. The rebuild confirmation remains open under [#314](https://github.com/get2knowio/remo/issues/314); see [research R1](research.md#r1-delivery-in-three-pull-requests-slices).
- [X] T077 [US7] src/remo_cli/providers/projects.py and src/remo_cli/cli/projects.py: `TERMINALS` column from the host's `terminals` field (`?` for `null`); tests in tests/unit/cli/test_projects_cmd.py
- [X] T078 [US7] SC-008 measurement: counts for ten running containers run in parallel within the 2 s cap; test with a slow stub
- [ ] T079 [OWNER] [US6] [US7] Real-host checks of terminal selection, US7 and SC-008 (quickstart B3)

---

## Dependencies & execution order

- Phase 1 → T007 [OWNER] → T054. Phase 1 is independent of everything else.
- Phase 2 blocks Phases 3-8. T010 placeholders keep T008 red until T054, by design (FR-061: a release without digests fails).
- Phase 3 (US1-US3) before Phase 4 (US4 reuses the session shell) and Phase 5.
- Phase 6 (US8) after Phase 3 (it switches to the new scripts) and before T046's suite-wide rewrite completes.
- Phase 7 after Phases 3 and 6 (local setup uses the probe and the role).
- Phase 8 after Phase 2.
- Phase 10 after Phases 3-8; T069 last among agent tasks; T070/T071 any time after T069.
- Phase 9 [OWNER] tasks gate the slice 1 merge, not the implementation.
- Phases 11-12 after slice 1 merges.

## Parallel opportunities

- Phase 1: T001, T002, T006 together.
- Phase 2: T008, T009, T013, T015 (test files) together; T019 alongside.
- Phase 3: T020/T021, T026, T027 test tasks together; T028 and T030 together.
- Phase 5: T038, T039, T040 together.
- Phase 10: T059-T064, T066, T067 together.

## Implementation strategy

MVP is Phases 2-4 (US1-US4): the session over ssh with the status row,
tabs and the stop rule, which is the smallest safe thing to trial (a detach
without the stop-rule condition would kill terminals). Then US5 tests, the
migration (US8, required before any real host with Zellij sessions is
upgraded), local hosts (shared scripts), US10/US11 tests, docs and CI.
