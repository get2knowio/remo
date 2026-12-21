# Tasks: Move a Project Between Hosts

**Input**: `specs/041-project-move/` (spec, plan, research, data-model, contracts)

**Tests**: required by the spec (FR-023, SC-001..SC-006) and Constitution VI; written
with or before each implementation task.

Format: `- [ ] Tnnn [P?] [USn?] description (path)`.

## Phase 1: Setup

- [X] T001 Record the core-suite baseline failures of origin/main in this container for later comparison (specs/041-project-move/tasks.md "Implementation Notes")

## Phase 2: Foundational (blocks every story)

- [X] T002 Typed errors `MoveInterruptedError(stage, message)` and `MoveVerificationError` (subclasses of `OperationFailedError`) (src/remo_cli/core/errors.py) + tests (tests/unit/core/test_errors.py)
- [X] T003 `run_remo_host_words(prefix, words, timeout)` and `remo_host_command_words(words)` — quoted `remo-host` argv for verbs with free-form flags, same exit/JSON/protocol checks as `run_remo_host_json` (src/remo_cli/core/remo_host_client.py) + tests (tests/unit/core/test_remo_host_client.py)
- [X] T004 Pure move model: `new_move_id()`, `MOVE_ID_RE`, `HostMoveState.from_payload`, `Manifest.from_payload`, `manifests_match()`/`describe_difference()`, `decide_stage()` over the data-model table, `MOVE_OPERATIONS` (src/remo_cli/core/project_move.py)
- [X] T005 [P] Tests for T004: every `decide_stage` row, malformed payloads, manifest differences named (tests/unit/core/test_project_move.py)
- [X] T006 Host helpers in remo-lib: `remo_move_valid_id`, `remo_move_file_list` (git / find / include-ignored / submodule expansion / missing tracked files), `remo_move_manifest DIR LISTFILE` (batched hashing, x-bit, symlinks, git summary), `remo_move_dest`, `remo_move_free_bytes` (ansible/roles/user_setup/templates/remo-lib.sh.j2)
- [X] T007 Host verbs `move state|stop|pack|manifest|receive|discard|install|retire` and `backups list|delete`, capabilities operations, usage header, dispatch (ansible/roles/user_setup/templates/remo-host.sh.j2)
- [X] T008 [P] Rendered-script tests for every verb: payload shapes, every exit-2/3/5 path, idempotent install/retire, retire refusing a live or changed source, backups delete refusing an unexpected path, tab-record clearing, approval-line revoke, BSD-safe tar flags (tests/unit/test_host_move_verbs.py)
- [X] T009 `tab_records.repoint(old_host, project, new_host) -> int` (src/remo_cli/core/tab_records.py) + tests (tests/unit/core/test_tab_records.py)

## Phase 3: US1 + US2 — move with every change kept, never retire unverified (P1)

- [X] T010 [US1] Business logic `providers/project_move.py`: `resolve_hosts()` (incl. `--from` detection via the inventory probe), `preflight()` (every refusal of FR-004/FR-006 with the fix named), `run_move()` step runner (stop → pack|receive pipe → manifests → compare → install → retire → repoint), confirmation callback, progress writer, `MoveResult`; injectable `prefix_for` seam (src/remo_cli/providers/project_move.py)
- [X] T011 [US2] Interruption handling: per-stage `MoveInterruptedError` with recovery text; staging discarded on failure before install; Ctrl-C handled; rerun via `decide_stage` (`finish-retire` verifies content equality first; `already-moved` re-points and reports) (src/remo_cli/providers/project_move.py)
- [X] T012 [P] [US1] Engine tests with two temp-HOME hosts: local→remote shape, uncommitted + untracked + branch + stash + hook survive; ignored files excluded / included with `--include-ignored`; non-Git folder copied whole; backup kept and listed; `--delete-source` (tests/unit/providers/test_project_move.py)
- [X] T013 [P] [US2] Engine tests: each preflight refusal (missing folder, not found, ambiguous/none `--from`, same host, collision by name and by folder, low disk, engine down, runtime missing, plain project skips engine checks, too-old tools on either side, running job, unreachable host); decline on live project (nothing changed); verification mismatch (staging discarded, source intact); failure injected at stop/copy/manifest/install/retire with the stage named and the source usable; rerun after each interruption completes or reports already moved; source changed before retire → nothing retired (tests/unit/providers/test_project_move.py)
- [X] T014 [US1] CLI `remo projects move` (Click only): flags per contracts/cli.md, `json_command`, confirmation via `confirm(..., yes_flag="--yes")`, JSON mode never prompts (src/remo_cli/cli/projects.py)
- [X] T015 [P] [US1] CLI tests: text and JSON outputs, one document on stdout on success and failure, exit 0/1/2/3, end-of-input decline names `--yes`, `--yes` proceeds, JSON without `--yes` declines (tests/unit/cli/test_projects_move_cmd.py)

## Phase 4: US3 — every direction (P2)

- [X] T016 [US3] Engine tests for remote→local and remote→remote shapes (both prefixes non-local), round trip local→remote→local (tests/unit/providers/test_project_move.py)
- [X] T017 [P] [US3] Real-sshd integration: local host (temp HOME, real `LocalAccess`) ↔ fixture SSH host (rendered scripts under a temp HOME); uncommitted file and stash survive both ways (tests/integration/test_project_move_sshd.py)
- [X] T018 [US3] Incus smoke step: `remo local setup` on the runner, move a project runner → container → runner, assert the uncommitted file and the stash survive and the backup is listed (.github/workflows/smoke-test.yml)

## Phase 5: US4 — resume follows the project (P2)

- [X] T019 [US4] Re-point workstation tab records after retire and on `already-moved`; report the count (src/remo_cli/providers/project_move.py)
- [X] T020 [P] [US4] Tests: records for `{source, NAME}` re-pointed, others untouched; host-side tab records naming NAME cleared on the source (tests/unit/providers/test_project_move.py, tests/unit/test_host_move_verbs.py)

## Phase 6: US5 — backups (P3)

- [X] T021 [US5] `list_backups()` / `remove_backup()` + rendering (src/remo_cli/providers/project_move.py); CLI `remo projects backups list HOST [--json]` and `remo projects backups remove HOST ID [--yes]` (src/remo_cli/cli/projects.py)
- [X] T022 [P] [US5] Tests: list text/JSON/empty, remove asks, end-of-input declines (exit 3, `--yes` named), `--yes` removes, unknown id refused, too-old host names its upgrade (tests/unit/cli/test_projects_move_cmd.py)

## Phase 7: Polish

- [X] T023 [P] `docs/moving-projects.md` (directions, what moves/rebuilt, safety order, backups, interrupted moves, limits incl. volumes/images/live sessions/workspace approval); `docs/automation.md` (JSON table, commands with confirmations); `docs/local.md` + README links (docs/)
- [X] T024 [P] CLAUDE.md + AGENTS.md structure diagrams and commands; CLAUDE.md Recent Changes + SPECKIT pointer (oldest entry moved to docs/feature-history.md) (CLAUDE.md, AGENTS.md, docs/feature-history.md)
- [X] T025 Confirmation audit table: the new `confirm(` sites (tests/unit/test_confirm_audit.py)
- [X] T026 File the deferred-work issue: direct host-to-host transfer for remote→remote moves (gh api)
- [X] T027 File the owner-decision issue: whether retire should also revoke the source path's Deacon workspace approval (gh api)
- [X] T028 Run ruff, mypy, targeted tests, then the core suite; record results (Implementation Notes)

## Dependencies

T002–T009 before Phase 3. T010 before T011–T015. T016–T022 after T011. Polish last.

## Analysis (speckit-analyze, auto-remediated)

- Coverage: every FR-001..FR-023 maps to at least one task; every safety rule has a named test
  (source never retired before verification: `test_retire_refuses_a_changed_source_and_changes_nothing`
  plus the provider verification-mismatch tests; backup kept until confirmed: backups tests;
  interrupted moves recoverable: failure-at-each-stage and rerun tests; confirmations decline on end
  of input naming `--yes`: CLI tests and the confirm audit; `--json` contract: CLI JSON tests).
- Remediated: FR-017's "re-run with --yes" wording had no task-level test, added to T020's tests;
  clarify asked seven questions (above the usual five) because the prompt left both the stop
  semantics and the approval-revocation scope open; all were answered from current code.
- No constitution conflicts. One owner decision stays open (below).

## Owner decisions (OPEN)

- Should retiring a source also revoke a Deacon workspace approval for that path? Filed as #366
  with options. Until decided, only the reference CLI's trusted-workspaces line that remo itself
  wrote is revoked.
- Remote-to-remote moves relay the stream through the initiating machine; a direct host-to-host
  transfer is deferred as #365.

## Implementation Notes

- T001 baseline (origin/main 2609694, this container): 7 core-suite failures, all unrelated to this
  spec — `test_connector_lazy_import::test_connector_works_without_web_extra_installed`,
  `test_registry_migration::...unreadable_legacy`, `test_web_adopt_trust::...still_trusts`,
  `test_ansible_templates::test_remo_host_sessions_list_json_stdout_only`, two `test_remo_term` tests,
  `test_setup_api::...[mount_configured_readonly]`. The same seven fail on this branch; nothing new.
- Deviations from the plan:
  - No workstation-side journal: every rerun decision is derived from host state (`decide_stage`
    over `move state` on both ends), so a move can be finished from any machine.
  - A failure before install discards the destination staging folder immediately rather than
    leaving it for a rerun; after install nothing is discarded.
  - "Stop" ends terminals and stops (does not remove) the project's dev containers; `move stop`
    queries the engine only for dev-container projects and only when `docker info` answers.
  - A retire rerun finishes the whole cleanup: it re-records a backup the killed run had not yet
    recorded and retries the approval revocation (the retired record now keeps the canonical path).
- Results: `ruff check src` clean; `mypy src/remo_cli` clean; `tests/unit` (excluding the
  ownership test that times out here) 7 failed / ~4720 passed, the 7 being the baseline above;
  all other test directories 348 passed / 42 skipped; real-sshd move integration test passes as
  root (fails as `nobody` for the same environmental reason as the existing transport tests).

## Follow-up (#371, 2026-12-20)

- [X] T050 [US1] Retirement forgets the project's browser-editor data on the source (spec 041 R5): `move retire` calls `remo-ide forget --project NAME` through the `remo_ide_forget` helper shared with `projects delete`, on the first run and on a rerun, only while NAME names no other project; the `.remo-ide` marker stays in the backup (ansible/roles/user_setup/templates/remo-host.sh.j2, tests/unit/test_host_move_verbs.py, docs/moving-projects.md)
