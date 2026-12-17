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

## Phase 6: Slice 2 — `remo ide` (#335)

- [X] T040 Commit the SHA-256 pins of code-server 4.150.0 and Caddy 2.11.9 for x86_64 and aarch64 (#334). Caddy's match the publisher's checksums file. **Caveat: code-server's two pins have NOT been compared with GitHub's per-asset digests; the owner does that before merge** ([evidence](evidence.md)).
- [X] T041 [US1] [US6] `remo-host ide ...` and the `ide` capability, through `remo_prepare_runtime`.
  - [X] T041a `capabilities` gains `ide` and the six `ide.*` operations only when code-server, Caddy, the door helper and python3 are installed (`remo_ide_installed`); `models/capability.py` reads it.
  - [X] T041b `remo-host ide {list,status,enable,open,stop,logout}` dispatch to `remo-ide`; exit 4 for an unknown verb or a missing `remo-ide`, 2 for none.
  - [X] T041c Tests: `tests/unit/test_remo_host_ide_surface.py`, `tests/unit/models/test_capability.py`.
- [X] T042 [US1] The launcher `remo-ide.sh.j2`: door and editor started once, socket adopted, editor-tree clean-up, stop rule on end (FR-050, FR-051).
  - [X] T042a Door + editor start once and are reused; second open starts nothing.
  - [X] T042b Clean-up kills only the editor's own process tree (TERM then KILL) and removes sockets.
  - [X] T042c Tests for every refusal: no marker (10), reference runtime (11), unsupported image (12), uid mismatch (13), not installed (14), recreate needed (15), other door mode (16), no engine (17); loose state folder; zombie supervisor.
- [X] T043 [US1] FR-031 mounts on every `up` and rebuild of a marked project (`remo_up_mounts`); the reference CLI is refused with a typed error (#337).
  - [X] T043a Tests: `tests/unit/test_ide_mounts_on_up.py` (session shell, project launch, devshell, rebuild); mount guards in `test_terminals_host_scripts.py` list the four allowed targets.
- [X] T044 [US1] Injected editor settings and data folders (R8), idle stop at 1800 s (FR-052); tested in `test_remo_ide_host.py`.
- [X] T045 [US1] [US7] `src/remo_cli/cli/ide.py`, `providers/ide.py`, `core/ide.py`: `remo ide [HOST] [-p] [--no-open] [--port] [--yes] [--stop] [--logout]`; forward argv from `build_ssh_base_cmd`.
  - [X] T045a Tests for the forward argv, refusal hints, probe, secret never printed (`tests/unit/core/test_ide.py`), the provider mapping, and every CLI path including declining on end of input (`tests/unit/cli/test_ide_cmd.py`); confirm site pinned in `test_confirm_audit.py`.
- [X] T046 [US5] Tests for every scenario of User Story 5 against a fake runtime (`test_remo_ide_host.py`, `ide_host_harness.py`).
- [X] T047 Include the `ide` role in the configure plays (`user_setup`, `--only ide`, tool name `ide`) and `remo local setup`; the placeholder guard still refuses placeholders (pins now real).
  - [X] T047a Role tests: remote unix door and bridge, local loopback door without a Caddy download, missing pin, idempotent Caddyfile (`tests/ansible/test_ide_role.py`).
- [X] T048 [US3] Docs (FR-080): README, docs/local.md, per-provider docs, docs/getting-started.md, operator handbook boundary, support matrix, `docs/web-session-interface.md` pointer, CLAUDE.md and AGENTS.md; docs tests updated with the text.
- [ ] T049 [OWNER] Quickstart Part B on a Hetzner or EC2 host and on an Incus or Proxmox container (SC-001 to SC-010, validation items 1–9).

## Phase 7: Slice 3 — local hosts (#336)

- [X] T060 Loopback door on Linux local hosts (`--door tcp:PORT`, `Caddyfile.loopback`, no forward).
- [X] T061 Loopback door on macOS local hosts: **ruling** — editor on the container's loopback behind a host-side exec relay (`remo_ide_bridge.py`), not a published port (see the spec's 2026-12-17 reconciliation). Tested offline only.
- [X] T062 Caddy as a detected prerequisite on local hosts (FR-062): `caddy >= 2.11` optional row, `REMO_CADDY`, warning in setup, tests in `tests/unit/providers/test_local.py`.
- [X] T063 Tests and docs for both (`test_ide_bridge.py`, `test_remo_ide_host.py` loopback cases, `test_local_setup_playbook.py`, docs/local.md).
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
- #371 spec 032: remove a project's browser-editor data when `projects move` retires the source
- #372 spec 032: share the pre-connect steps of `remo shell` with `remo ide`
- #373 spec 032: an editor outlives its supervisor when the supervisor is killed with SIGKILL
- #374 spec 032: the macOS bridge reports ready before code-server answers
- #375 spec 032: lock-break race in `ide_lock` stale-holder detection
