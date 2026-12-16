---

description: "Tasks for spec 032: the remo editor in the browser"
---

# Tasks: The Remo Editor in the Browser

**Input**: Design documents from `specs/032-browser-session/`

**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md),
[data-model.md](data-model.md), [contracts/](contracts/), [quickstart.md](quickstart.md)

**Tests**: Required. Constitution VI (every refusal, skip and failure path,
no skip/xfail) and the spec's security requirements (FR-010 to FR-019)
demand test-backed verification.

**Scope of this run**: slice 1 (Phases 1–5). Slices 2 and 3 (Phases 6–8)
are follow-up and are not executed now: issues #335 and #336.

**Labels**: `[P]` parallelizable; `[USn]` user story; **`[OWNER]`** = run by
the owner by hand on real hosts; the implementing agent does not run it and
leaves it unchecked.

## Phase 1: Setup — the role's skeleton

- [X] T001 Create `ansible/roles/ide/{defaults,tasks,templates,files}` per plan.md; the role is not included by any play or role in slice 1.

## Phase 2: Foundational — the door (US4, US1)

**Purpose**: everything that keeps the editor unreachable except through a
login link (FR-010 to FR-019); contract [door.md](contracts/door.md).

- [X] T002 [US4] Write `ansible/roles/ide/files/remo_ide_door.py` (stdlib only, Python 3.8+): private folder checks, project labels and registration, the marker check, single-use 120 s login secrets, HMAC cookies with a rotating key, socket adoption by rename, the ordered decision table, the refusal log, `auth.sock`/`ctl.sock` servers and the command line of door.md.
- [X] T003 [US4] Write `ansible/roles/ide/templates/Caddyfile.j2` per door.md (admin off, HTTP/1.1, client `X-Remo-Label` deleted, `forward_auth` with `copy_headers`, upstream by label, security headers, no `Server`, no access log).
- [X] T004 [P] [US4] Tests in `tests/unit/test_ide_door.py`: every row of door.md's decision table, in order, through `decide()`; login secret expiry at 120 s with an injected clock, single use, label binding, the pending cap; cookie tamper, expiry, wrong label, wrong host id, and `logout`; `adopt` refusing a link, a regular file, a missing socket and a socket swapped after the move, and re-adopting; private-folder refusals (link, wrong mode, not a folder); private-file refusals (link, mode); `register` refusing a relative folder; `refused.log` holding no secret, cookie or query and rotating at its limit; real `auth.sock` and `ctl.sock` round trips; `serve` returning 0 without binding when another helper holds the lock; socket and folder modes.
- [X] T005 [P] [US4] Test in `tests/unit/test_ide_door.py` that renders `Caddyfile.j2` with Jinja2 for a socket bind and checks the directives door.md requires.

## Phase 3: User Story 2 — the terminal panel (P1)

**Purpose**: FR-040 to FR-047; contract [editor-extension.md](contracts/editor-extension.md).

- [X] T006 [US2] `remo-term busy N --print` in `ansible/roles/tmux/templates/remo-term.sh.j2`, with a test in `tests/unit/test_remo_term.py` (idle: status 1, nothing written; busy: status 0 and the program; bad option: 2; no terminal: 4).
- [X] T007 [US2] Amend `specs/033-tmux-terminals/contracts/remo-term.md` additively with `busy N --print`.
- [X] T008 [US2] Write the extension: `ansible/roles/ide/files/remo-terminals/{package.json,extension.js,sync.js}`.
- [X] T009 [US2] Write `ansible/roles/ide/files/remo-terminals/viewer.sh` (watchdog that hangs up a viewer whose editor window is gone, research R7).
- [X] T010 [P] [US2] Tests: `ansible/roles/ide/files/remo-terminals/test/sync.test.js` (`node --test`: list parsing, titles, the create/remove/retitle plan with pending and held numbers, the end question, `REMO_IDE_TERM` validation), `test/extension.test.js` (`extension.js` against a stub editor API and a fake remo-term: no `REMO_IDE_TERM` → nothing; tabs and their launch options; following ends, creations and renames; "+"; the trash icon's question, cancel, confirm and the idle case; deactivation ends no terminal) and `tests/unit/test_ide_extension.py`, which runs them and fails (does not skip) without `node`; it also checks `package.json`'s identity, profile id and engine.
- [X] T011 [P] [US2] Test in `tests/unit/test_ide_extension.py` that `viewer.sh` hangs up its command when the owner process ends, leaves it alone while the owner lives, and refuses a bad owner pid with status 2.
- [X] T012 [US2] Write `ansible/roles/ide/files/pack_vsix.py`; test in `tests/unit/test_ide_extension.py` that two packs are byte-identical, hold exactly the manifest, content types and the four files under `extension/`, and that the manifest's identity matches `package.json`.

## Phase 4: The pinned artifacts (FR-060, FR-061)

**Purpose**: contract [ide-artifacts.md](contracts/ide-artifacts.md).

- [X] T013 Write `ansible/roles/ide/defaults/main.yml` with code-server 4.150.0 and Caddy 2.11.9, download bases, and the placeholder pins (T040 fills them, #334).
- [X] T014 Write `ansible/roles/ide/tasks/{main.yml,fetch_artifact.yml}`: architecture, refuse missing or placeholder pins before any download, download/verify/unpack each artifact into its own `<version>-<arch>` folder only when absent, install the helper, pack the extension when its source changed, write `CURRENT`; every registered variable read with `| default()`.
- [X] T015 [P] Tests in `tests/unit/test_ide_pins.py`: every pin is 64 hex digits or the placeholder; while any is the placeholder, no playbook or role under `ansible/` includes the `ide` role; every registered variable in the role is read with `| default()`.
- [X] T016 [P] Tests in `tests/ansible/test_ide_role.py` (real `ansible-playbook` against localhost, `file://` fixtures, digests through extra vars): installs both artifacts, the helper and the vsix; a second run changes nothing; a placeholder pin fails before any download, naming T040; a wrong digest fails naming both digests and leaves no folder or scratch behind; an existing version folder is never replaced.
- [X] T017 Assert in `scripts/check_plugin_wheels.sh` that the wheel carries the `ide` role's helper, Caddyfile template and extension sources.
- [X] T018 Add the `ide` role to the structure diagrams in `CLAUDE.md` and `AGENTS.md` (one path per line); the Recent Changes entry comes with slice 2, when the feature is user-visible.

## Phase 5: Qualification of slice 1

- [X] T019 Run quickstart Part A for real (Caddy 2.11.9, the helper, OpenSSH forwarding, tmux, code-server 4.150.0, Chromium); record results in research.md R2, R3, R6, R7, R13.
- [X] T020 Lint, types, the touched suites, the full core suite and the Tier 2 wheel check; record results and baseline failures in the pull request.

## Phase 6: Slice 2 — `remo ide` (#335; not in this run)

- [ ] T040 Commit the SHA-256 pins of code-server 4.150.0 and Caddy 2.11.9 for x86_64 and aarch64, computed from the downloaded assets and compared with upstream's published digests (#334). Blocked here: no github.com egress.
- [ ] T041 [US1] [US6] `remo-host ide open|stop|logout` and the `ide` capability (contracts/remo-host-protocol.md), through `remo_prepare_runtime`.
- [ ] T042 [US1] The launcher: start the door and the editor once, adopt the socket, process-group clean-up, the stop rule when the editor ends (FR-050, FR-051).
- [ ] T043 [US1] The FR-031 mounts on every `up` (incl. rebuild) of a marked project; refuse the reference CLI with a typed error (#337).
- [ ] T044 [US1] Injected editor settings and data folders (research R8), idle stop at 1800 s (FR-052).
- [ ] T045 [US1] [US7] `src/remo_cli/cli/ide.py`: `remo ide [HOST] [-p] [--no-open] [--port]`, `--stop`, `--logout` (contracts/cli.md), with the ssh forward built by `build_ssh_base_cmd`.
- [ ] T046 [US5] Tests for every scenario of User Story 5 against a fake runtime.
- [ ] T047 Include the `ide` role in the configure plays and `remo local setup`; delete the placeholder guard's allowance only after T040.
- [ ] T048 [US3] Docs (FR-080): README, docs/local.md, per-provider docs, the terminal-only layout, the keys, memory cost, stop and log out; `docs/web-session-interface.md` pointer.
- [ ] T049 [OWNER] Quickstart Part B on a Hetzner or EC2 host and on an Incus or Proxmox container (SC-001 to SC-010, validation items 1–9).

## Phase 7: Slice 3 — local hosts (#336; not in this run)

- [ ] T060 Loopback door on Linux local hosts.
- [ ] T061 Loopback door on macOS local hosts with the container's published loopback port behind it.
- [ ] T062 Caddy as a detected prerequisite on local hosts (FR-062).
- [ ] T063 Tests and docs for both.
- [ ] T064 [OWNER] Real Linux and macOS local-host runs.

## Deferred Work

- [ ] T070 [Deferral] Editor for reference-CLI projects per research R10 (#337).
  - **Decision**: refuse with a typed error in slice 2.
  - **Rationale**: the reference CLI 0.92.0 rejects read-only mounts.
  - **Acceptance**: a verified per-container copy; `remo ide` works for a reference-CLI project on a real host.

## Dependencies

Phase 1 → Phase 2 → (Phase 3 ∥ Phase 4) → Phase 5. Slice 2 needs T040
first; slice 3 needs slice 2.

## Issues filed

- #334 spec 032: commit SHA-256 pins for code-server 4.150.0 and Caddy 2.11.9 (T040)
- #335 spec 032 slice 2: `remo ide`, the host launcher and wiring the ide role (T041–T049)
- #336 spec 032 slice 3: the browser editor on local hosts (T060–T064)
- #337 spec 032: browser editor for projects run with the reference devcontainer CLI (T070)
