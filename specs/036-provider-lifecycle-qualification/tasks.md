---
description: "Task list for 036 provider lifecycle, persistence and registry safety"
---

# Tasks: Provider Lifecycle, Persistence and Registry Safety

**Input**: Design documents from `specs/036-provider-lifecycle-qualification/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: Required. Constitution VI requires every failure and skip path
to be covered, and each FR below has a test task.

**Organization**: Tasks are grouped by user story. `[P]` means a different
file with no dependency on an unfinished task.

## Phase 1: Setup

- [X] T001 Record the baseline before any change. Run the targeted suites
  named in quickstart.md §1 on the unmodified branch, and note any
  pre-existing failures (e.g. root-only environment tests). The baseline
  goes in the "Baseline" section of
  specs/036-provider-lifecycle-qualification/evidence.md (create the file).

---

## Phase 2: Foundational

- [X] T002 Audit the destroy, teardown and probe seams against
  research.md R2, R3 and R5. Confirm that the anchors still hold:
  - `core/lifecycle.run_destroy`'s `finally` removal
  - the `incus info` and `/etc/pve` checks in the two teardown roles
  - `build_plan`'s `probe.complete` gate
  - `_paginate_instances` and `_hetzner_api_paged`

  List any drift in specs/036-provider-lifecycle-qualification/evidence.md
  before changing code.

**Checkpoint**: Seams confirmed; user stories can proceed in parallel.

---

## Phase 3: User Story 1 — Destroy only what I asked for (Priority: P1) 🎯 MVP

**Goal**: Destroy removes the registry entry only after a successful
teardown. Teardown never reads "could not ask" as "gone". An explicit
forget path exists.

**Independent Test**: The tests in contracts/destroy-and-forget.md and
contracts/teardown-existence.md pass in the core suite. Registry retention
holds on every failure mode.

### Tests for User Story 1

- [X] T003 [P] [US1] (FR-001, FR-002) Rewrite and extend tests/unit/core/test_lifecycle.py
  to the destroy contract (contracts/destroy-and-forget.md). Each case
  checks the registry state (data-model.md "Destroy outcome").
  - Replace `test_registry_removal_runs_even_when_teardown_fails` with
    `test_registry_entry_kept_when_teardown_fails`, which also asserts the
    re-run hint.
  - Add `KeyboardInterrupt` retention.
  - Add re-run-after-failure removes the entry.
  - Add an EOF-at-prompt abort with exit 3 and no teardown.
  - Add a removal failure after a successful teardown: warning only.
- [X] T004 [P] [US1] Update the destroy-failure case in
  tests/unit/cli/providers/test_incus_snapshot.py (around line 258) to
  assert the entry is still registered and that the output names
  `remo remove dev1` / re-run `destroy`. Add a passing-teardown CLI case
  that asserts removal.
- [X] T005 [P] [US1] (FR-004) Add forget-path tests in
  tests/unit/providers/test_added_update_remove.py per
  contracts/destroy-and-forget.md:
  - provider entry without `--forget`: refused, and the hint names
    `--forget`
  - with `--forget` and `--yes`: removed, and no provider module imported
  - with `--forget`, declined: exit 1, registry unchanged
  - `--forget` on `ssh`/`local`: identical to today
  - unknown name: exit 1

  Add a CLI flag test in tests/unit/cli/ (the existing `remo remove` CLI
  test module, or a new tests/unit/cli/test_remove_forget.py).
- [X] T006 [P] [US1] Create tests/ansible/test_teardown_existence.py. It
  loads ansible/roles/incus_container_teardown/tasks/main.yml and
  ansible/roles/proxmox_container_teardown/tasks/main.yml with yaml, then
  renders the existence/`failed_when` expressions with jinja2 (with
  Ansible's `search`/`default` behavior emulated, as other
  tests/ansible modules do). Cases:
  - rc 0: exists
  - rc 1 + "Error: Instance not found": absent
  - rc 1 + "permission denied": play fails
  - undefined (skipped) result: safe

  It also asserts that the Proxmox lookup no longer contains `|| true` or
  `2>/dev/null`, and that a readable-`/etc/pve/lxc` precheck task exists.

### Implementation for User Story 1

- [X] T007 [US1] Change src/remo_cli/core/lifecycle.py `run_destroy`
  step 5. Call `remove_known_host` only after `teardown()` returns. On any
  `BaseException` from teardown, print the re-run hint with
  `print_warning` (using `type_name`/`provider_label`; no literals) and
  re-raise. Update the module and function docstrings to cite Spec 036
  FR-002 as superseding 018's "best-effort always".
- [X] T008 [P] [US1] Change ansible/roles/incus_container_teardown/tasks/main.yml
  per contracts/teardown-existence.md:
  - absent only on rc≠0 with stderr matching "not found"
    (case-insensitive)
  - a new fail task "Cannot determine whether container … exists" for any
    other rc≠0

  Every register access uses `| default()`.
- [X] T009 [P] [US1] Change ansible/roles/proxmox_container_teardown/tasks/main.yml
  per contracts/teardown-existence.md:
  - add a precheck that `/etc/pve/lxc` is a readable and searchable
    directory, failing with a message that names the node user and #75
  - in the VMID lookup, drop `2>/dev/null … || true`; rc 1 means absent
    and rc ≥ 2 fails
- [X] T010 [US1] (FR-004) Add `forget: bool = False` to
  src/remo_cli/providers/added.py `remove()`. For provider-managed entries
  with `forget`, confirm with `default=False` (unless `assume_yes`) using
  the warning elements in contracts/destroy-and-forget.md, then call
  `remove_known_host(existing.type, name)`. Without `forget`, keep the
  refusal message and append a `--forget` hint. Wire `--forget` in
  src/remo_cli/cli/added.py (Click only), with help text that states
  "local registry only; never contacts the provider".
- [X] T011 [US1] Audit EC2 (plugins/ec2/src/remo_provider_ec2/ansible/aws_teardown.yml)
  and Hetzner (plugins/hetzner/src/remo_provider_hetzner/ansible/hetzner_teardown.yml)
  teardown for absent-vs-error handling and `--remove-storage`/`--remove-volume`
  scope (FR-003, FR-005). If either swallows an API or auth error as
  absent, fix it with a test in that plugin's tests/ansible. Otherwise
  record the audit result, with file and line anchors, in evidence.md.
  For FR-005, for each of the four providers, cite or add a test that
  `destroy` without its storage flag passes storage removal = false to the
  teardown playbook (`remove_storage`/`remove_volume` extra-var), and that
  passing the flag sets it to true.
- [X] T012 [US1] Run the US1 tests and make them green:
  `uv run --no-sync pytest tests/unit/core/test_lifecycle.py tests/unit/cli/providers/test_incus_snapshot.py tests/unit/providers/test_added_update_remove.py tests/ansible/test_teardown_existence.py`.
  Also run `tests/unit/test_architecture.py tests/unit/test_architecture_provider_literals.py`.

**Checkpoint**: US1 is complete and independently testable.

---

## Phase 4: User Story 2 — Trust the registry (Priority: P1)

**Goal**: Every registry and reconcile guarantee in FR-006 to FR-011 maps
to a passing test. Gaps are filled.

**Independent Test**: The traceability table in evidence.md has a test id
on every row, and those tests pass.

### Tests for User Story 2

- [X] T013 [US2] Build the traceability table (FR-006..FR-011 → existing
  test ids, plus the spec's Edge Cases: pending-snapshot refusal on
  delete/destroy, the degraded-lock warning, and preserving an uninstalled
  plugin's entries) in specs/036-provider-lifecycle-qualification/evidence.md from
  research.md R5. Mark each row "existing" or "gap".
- [X] T014 [P] [US2] Create tests/unit/core/test_registry_qualification.py
  covering each gap T013 found, at minimum:
  - (FR-007) a corrupt or truncated registry.json, and a newer-version
    one, stay byte-identical after a failed `read_registry()` and a failed
    `mutate_registry()`, and the typed `RegistryError` subclass is raised
  - (FR-008) after a legacy migration, restoring `known_hosts.v1.bak` as
    docs describe re-migrates to the same entries
  - (FR-011) a serialized entry of every registered type contains only
    allowed keys; the forbidden set is
    `token|secret|password|key_material|private`, checked against
    data-model.md "Registry entry" invariant
  - (FR-010) the same short name under two incus hosts and two
    region-scoped regions: `SyncScope` update and removal scopes never
    cross

  Skip any case already covered and cite the existing test in T013's
  table instead.
- [X] T015 [P] [US2] Add generic probe-conformance tests to
  tests/unit/core/test_reconcile.py (FR-009), parametrized over
  `builtin_descriptors()` and a fixture plugin type if available. For each
  type's valid `SyncScope`:
  - `complete=False` → zero removals and `removals_suppressed`
  - a probe raising `ProbeError` → `run_sync` returns 1 and the registry
    file is unchanged
  - a `ReconcileConflictError` race → exit 1 and nothing written

  No provider type literal appears in the assertions.
- [X] T016 [US2] Confirm each provider's own probe distinguishes "could
  not ask" (`ProbeError`) from "partial" (`complete=False`). The existing
  tests are tests/unit/providers/test_incus_sync.py,
  tests/unit/providers/test_proxmox_sync.py,
  plugins/ec2/tests/unit/test_ec2_sync.py and
  plugins/hetzner/tests/unit/test_hetzner_sync.py. Add a missing case to
  that provider's existing test file, and record the test ids in
  evidence.md.
- [X] T017 [US2] Run
  `uv run --no-sync pytest tests/unit/core/test_registry_*.py tests/unit/core/test_reconcile.py tests/integration/test_registry_concurrency.py tests/unit/providers/test_incus_sync.py tests/unit/providers/test_proxmox_sync.py`
  and make it green.

**Checkpoint**: US2 complete.

---

## Phase 5: User Story 4 — Provider fixes (Priority: P2)

**Goal**: The defects behind #288, #12, #10 and #19 are fixed and pinned
by tests.

**Independent Test**: Each new test fails against the pre-fix code and
passes after the fix.

### Tests for User Story 4

- [X] T018 [P] [US4] Extend tests/ansible/test_deacon_role.py (FR-017,
  #288a) to assert:
  - no `ansible.builtin.tempfile` task remains
  - a fixed staging path under a root-owned, reboot-safe directory (never
    `/tmp`/`/var/tmp`; review fix) that includes `deacon_version`
    is defined
  - a `file: state=directory` task precedes both `get_url` and
    `unarchive`, and re-ensures the directory immediately before
    `unarchive`
  - the `always:` cleanup removes that path
  - the `checksum:` pin is kept
- [X] T019 [P] [US4] Create plugins/ec2/tests/unit/test_ec2_root_volume.py
  (FR-018, #288b). A fake ec2 client returns an empty
  `BlockDeviceMappings` N times, then a mapping. With injected `sleep`:
  - the lookup succeeds and the sleep count is asserted
  - an always-empty mapping exhausts the budget and raises `RuntimeError`
    naming the instance and its state
  - `snapshot_list` turns that into `OperationFailedError`
  - a non-live (terminated) state does not retry
- [X] T020 [P] [US4] Create tests/unit/core/test_ssh_wait.py (FR-020).
  `wait_for_tcp_port` with fake `connect`/`sleep`/`clock`:
  - succeeds on the first try
  - succeeds after an `OSError`
  - times out and returns False
  - never sleeps past the deadline
  - closes the socket it opened
- [X] T021 [P] [US4] Create plugins/ec2/tests/unit/test_ec2_auto_start.py
  (#10). `auto_start_aws_if_stopped` with a fake boto3 session:
  - stopped + direct access + IP: calls the wait helper with the new IP
  - wait returns False: warns and returns the host
  - ssm access: no port wait
  - running instance: no start and no wait
  - stopping: `PreconditionError`
- [X] T022 [P] [US4] Create plugins/hetzner/tests/ansible/test_hetzner_server_defaults.py
  (FR-019, #12). Every Jinja expression in
  plugins/hetzner/src/remo_provider_hetzner/ansible/roles/hetzner_server/tasks/main.yml
  that accesses `hetzner_volume_result.` must pass through `| default(`.
  Render the size comparison with a skipped (undefined) result and assert
  that no exception occurs.
- [X] T023 [P] [US4] Create tests/unit/providers/test_incus_create_memory.py
  (#19):
  - `create(..., memory=6144)` calls `_run_resize_playbook` with
    `memory=6144` after the site playbook
  - `memory=0` with no other dimension does not call it
  - a resize failure raises "was created but resizing failed"

### Implementation for User Story 4

- [X] T024 [P] [US4] Rework the download block of
  ansible/roles/deacon/tasks/main.yml (research.md R1):
  - set `deacon_staging_dir: "/var/cache/remo-deacon-{{ deacon_version }}"`
  - add `file: state=directory owner=root mode=0700` before `get_url`
  - re-ensure the directory immediately before `unarchive`
  - in the `always` block, remove `deacon_staging_dir`
  - remove the `tempfile` task, and update `| default()` uses
- [X] T025 [P] [US4] Add a bounded retry to `_get_root_volume_info` in
  plugins/ec2/src/remo_provider_ec2/provider.py. Use keyword-only
  `attempts=6`, `sleep=time.sleep`, and a backoff of 1, 2, 4, 8, 8 s.
  - Retry only while the instance state is in `_LIVE_INSTANCE_STATES` and
    no root mapping is present.
  - The exhaustion message includes the instance id and state.
  - Keep the callers' existing error mapping.
- [X] T026 [P] [US4] Add `wait_for_tcp_port` at the end of
  src/remo_cli/core/ssh.py (research.md R8). It is stdlib only, with no
  provider names. Append it, and do not reflow existing code; spec 037
  may also edit this file.
- [X] T027 [US4] In plugins/ec2/src/remo_provider_ec2/provider.py
  `auto_start_aws_if_stopped`, after the IP refresh, call
  `wait_for_tcp_port(new_ip, 22, timeout=120)` when the access mode is not
  `ssm` and `new_ip` is set. On False, `print_warning("SSH on <ip>:22 did
  not answer within 120s; connecting anyway.")`. Depends on T026.
- [X] T028 [P] [US4] Apply `| default()` to every `hetzner_volume_result`
  access in
  plugins/hetzner/src/remo_provider_hetzner/ansible/roles/hetzner_server/tasks/main.yml
  (lines ~111 and ~134), following #12's suggested expression.
- [X] T029 [US4] Run
  `uv run --no-sync pytest tests/ansible/test_deacon_role.py tests/unit/core/test_ssh_wait.py tests/unit/providers/test_incus_create_memory.py`.
  Then run `uv sync --all-extras` and
  `uv run --no-sync pytest plugins/ec2/tests plugins/hetzner/tests`, and
  make everything green. For SC-006, confirm that each new #288, #12
  and #10 test fails against the pre-fix code (temporarily stash the
  production change, run the test, restore it), and record the
  before/after in evidence.md.

**Checkpoint**: US4 complete.

---

## Phase 6: User Story 3 — Lifecycle evidence and lanes (Priority: P2)

**Goal**: Every advertised verb has an evidence row. The Hetzner paid lane
covers #96, and the free Incus lane covers #19. Paid qualification is
scripted and NOT RUN.

**Independent Test**: `tests/unit/test_smoke_test_scope.py` pins the new
steps and the unchanged trigger split. The evidence matrix passes the
contracts/lifecycle-evidence.md rules.

- [X] T030 [US3] Edit the `hetzner` job of .github/workflows/smoke-test.yml
  (FR-013, research.md R6). After "Test info command", add:
  - "Resize — grow volume": `uv run remo hetzner resize "$INSTANCE_NAME"
    --volume-size 21`, then assert `info` matches `Volume: +21 GB`
  - "Fresh interpreter — no create in this environment":
    `uv venv "$RUNNER_TEMP/remo-fresh"`, then
    `uv pip install --python "$RUNNER_TEMP/remo-fresh/bin/python" . ./plugins/hetzner`,
    then assert `import hcloud`
  - "Resize from the fresh interpreter": `--volume-size 22`, then assert
    `info`
  - "Destroy from the fresh interpreter":
    `"$RUNNER_TEMP/remo-fresh/bin/remo" hetzner destroy --name "$INSTANCE_NAME" --yes --remove-volume`,
    asserting success and that the entry is gone from registry.json

  Place these after the snapshot steps so the snapshot steps still have
  the server. Keep the existing `if: always()` Teardown unchanged (it
  tolerates the already-removed entry). Do not change any job's `if:`, the
  aws job, or the "Diagnose SSM connectivity" step.
- [X] T031 [US3] Edit the `incus` job of .github/workflows/smoke-test.yml
  (FR-014, research.md R7):
  - change "Create container" to `remo incus create --name $CONTAINER_NAME --memory 6144`
  - add "Memory limit — set at create": assert that
    `sg incus-admin -c "incus config get $CONTAINER_NAME limits.memory"`
    equals `6144MiB`
  - add "Memory limit — resize": `remo incus resize $CONTAINER_NAME --memory 8192`,
    then assert `8192MiB`, before "Verify dev tools"

  Use the job's existing `sg incus-admin` pattern.
- [X] T032 [US3] Extend tests/unit/test_smoke_test_scope.py:
  - the hetzner job contains the resize step and the fresh-interpreter
    phase, and its destroy runs from the fresh venv path
  - the incus job's create carries `--memory` and asserts `limits.memory`
  - the paid/free `if:` split tests still pass unchanged
- [X] T033 [US3] (FR-012, FR-015) Write the lifecycle evidence matrix in
  specs/036-provider-lifecycle-qualification/evidence.md per
  contracts/lifecycle-evidence.md and data-model.md "Lifecycle evidence
  row":
  - one row per (provider, verb) from each descriptor's generated commands
    (incus, proxmox, hetzner, ec2)
  - existing lane steps cited by job and step name, with the 035 evidence
    run reference where it applies
  - the new steps marked NOT RUN until `main`
  - the quickstart §3 items as NOT RUN with their approvals
  - Proxmox rows `limited — no CI lane; node SSH must read /etc/pve (#75)`
- [X] T034 [US3] (FR-016) Record the #75 decision (research.md R9) in evidence.md,
  and in docs/proxmox.md as a "Support scope" section: limited scope, the
  node-user requirement, the fail-closed teardown, and #75 as the REST
  follow-up.

**Checkpoint**: US3 complete.

---

## Phase 7: Polish & Cross-Cutting

- [X] T035 [P] Document destroy and data safety in docs/providers.md
  (FR-021, and spec US1 scenario 6). Cover where each provider keeps
  persistent home/project data:
  - destroy keeps the entry on failure
  - `remo remove NAME --forget`
  - storage flags per provider (`--remove-storage`, `--remove-volume`)
  - snapshot consistency per provider (crash-consistent for running
    instances; stop first for application consistency)
  - a short provider × verb support summary linking to the spec's
    evidence matrix
- [X] T036 [P] Document the memory limit in docs/incus.md (#19):
  `remo incus create --memory`, `remo incus resize --memory`, and why a
  limit protects the host (no host-specific details).
- [X] T037 [P] Document the resize semantics in docs/hetzner.md: volume
  grow only, and the fresh-interpreter qualification note.
- [X] T038 Add one 036 line at the top of "Recent Changes" in both
  CLAUDE.md and AGENTS.md. Edit additively only: do not reflow or trim
  the other entries, because spec 037 edits the same section. The parent session trims to three
  entries when it merges both specs. If any new
  source file was added under a diagrammed path, add its diagram line to
  both files and run `uv run --no-sync pytest tests/unit/test_docs_structure.py`.
- [X] T039 File GitHub issues for deferred work, searching first to avoid
  duplicates, with
  `gh api repos/get2knowio/remo/issues -f title=... -f body=...`:
  - (a) apply the readiness wait to the explicit `remo ec2 start` command,
    if left out of scope
  - (b) any gap T011, T014 or T016 found but did not fix

  Record the issue numbers here and in evidence.md. If nothing is
  deferred, write "none".
  - **Result**: (a) not deferred — the explicit `remo ec2 start` takes the
    same wait (`_wait_for_direct_ssh`, tested in `test_ec2_auto_start.py`).
    (b) T011/T014/T016 found no unfixed gap. Filed: #329 (EC2 and Hetzner
    snapshots do not capture the persistent `/home/remo` volume; found while
    writing T035) and #330 (run the paid qualification checklist,
    quickstart §3).
- [X] T040 Run the full gates:
  - the core suite (`uv sync --all-extras --no-extra hetzner --no-extra ec2 && uv run --no-sync pytest`,
    in parallel via `--with pytest-xdist -n auto` if it works, else
    serially)
  - the plugin suites
  - `uv run ruff check src/remo_cli`, ruff check on
    plugins/ec2/src and plugins/hetzner/src, and `uv run mypy src/remo_cli`
    plus mypy on both plugin src
  - `uv run ruff format --check plugins/hetzner plugins/ec2`
  - Tier 2: `uv build --wheel --all-packages -o dist && scripts/check_plugin_wheels.sh dist`

  Record exact commands, counts and baseline failures in evidence.md
  "Local verification".
- [X] T041 Finish specs/036-provider-lifecycle-qualification/evidence.md:
  - the source ref
  - the environment (OS, Python)
  - local results
  - NOT RUN items with their approvals
  - the issue dispositions (closes #288 #12 #10 #19; refs #96 #75)

  Keep it secret-free and product-neutral.

---

## Dependencies & Execution Order

- Setup (T001) → Foundational (T002) → the US1, US2 and US4 phases can
  run in parallel. US3 (T030–T034) depends on US4's T031 inputs (memory
  flag already supported) and on US1/US4 docs for the evidence rows.
  Polish runs last.
- Within US1: T003–T006 (tests) are written first, then T007–T011.
  T007 makes T003/T004 pass; T008/T009 make T006 pass; T010 makes T005
  pass.
- Within US4: T026 comes before T027. The other tasks are independent.
- T038 and T039 come before T040, which comes before T041.

## Parallel Example

```text
US1 tests: T003, T004, T005, T006 in parallel (four files)
US4: T018–T023 tests in parallel; then T024, T025, T026, T028 in parallel
Docs: T035, T036, T037 in parallel
```

## Implementation Strategy

The MVP is US1: destroy retention, fail-closed teardown and the forget
path. It closes the "inaccessible is not gone" gap, which is the highest
data-loss and billing risk. Then:

1. US2: registry traceability and gap tests.
2. US4: provider fixes.
3. US3: lanes and the evidence matrix.
4. Polish: docs, issues and gates.

Nothing here runs a paid workflow or touches real cloud resources.
