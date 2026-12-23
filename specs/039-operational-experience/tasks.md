# Tasks: Onboarding, Noninteractive CLI and Operational Experience

**Input**: `specs/039-operational-experience/` (spec, plan, research, data-model, contracts)

**Tests**: required by the spec (FR-006, FR-014, FR-035, SC-001..SC-006) and
Constitution VI; written with or before each implementation task.

Format: `- [ ] Tnnn [P?] [USn?] description (path)`.

## Phase 1: Setup

- [X] T001 Record the core baseline (`uv sync --all-extras --no-extra hetzner --no-extra ec2 && uv run --no-sync pytest -q`) on origin/main for later pre-existing-failure comparison (specs/039-operational-experience/evidence.md)

## Phase 2: Foundational (blocks every story)

- [X] T002 Output streams: `print_warning` → stderr, new `print_hint` (stderr), color gate `_use_color(stream)` honoring TTY and `NO_COLOR`, `emit_json(doc)`, `json_error_document(exc)` (src/remo_cli/core/output.py)
- [X] T003 `confirm()` on end-of-input writes "No answer received (end of input) — treated as no." to stderr, with optional `yes_flag` naming the flag (src/remo_cli/core/output.py)
- [X] T004 [P] Tests: warnings/hints on stderr only, no ANSI when not a TTY or `NO_COLOR`, ANSI on a TTY, confirm EOF note (tests/unit/core/test_output_streams.py)
- [X] T005 Update existing tests that asserted warnings on stdout or color codes to the new streams (tests/**)
- [X] T006 Post-command update/completion hints via `print_hint` (src/remo_cli/cli/main.py) + test (tests/unit/cli/test_post_command_hints.py)
- [X] T007 Shared JSON command wrapper `json_command` (error document on `ProviderError`, message on stderr, exit code preserved) (src/remo_cli/cli/_json.py) + tests (tests/unit/cli/test_json_boundary.py)
- [X] T008 `probe_host_tools(host, timeout=15)` keyword (src/remo_cli/core/ssh.py) + test

## Phase 3: US1 — predictable automation output (P1)

- [X] T010 [US1] Confirmation audit: AST scan of every `confirm(` call in src/remo_cli and plugins/*/src against a reviewed table; fails on a new site (tests/unit/test_confirm_audit.py)
- [X] T011 [US1] Pass `yes_flag="--yes"` at confirmation sites whose command offers `--yes` (src/remo_cli/providers/{self_update,connector,local,added}.py, src/remo_cli/core/lifecycle.py, src/remo_cli/cli/providers/factory.py)
- [X] T012 [US1] Plugin discovery warning goes to stderr (test) (tests/unit/core/test_provider_plugins_stderr.py)
- [X] T013 [US1] docs/automation.md: streams, JSON, exit codes, noninteractive behavior, timeouts, `NO_COLOR`, release-note line for #220 (docs/automation.md)

## Phase 4: US2 — remo doctor (P1)

- [X] T020 [US2] `core/diagnostics.py`: `CheckStatus`, `DoctorCheck`, `DoctorReport`, `sanitize()`, workstation checks (platform, python, remo version/origin, ssh/rsync/git/ansible-playbook, collections, plugins, registry, state-dir permissions, completion) with injectable `which`/`run` seams
- [X] T021 [US2] Host checks: reachability with SSH-error classification (host key, auth, DNS, refused, timeout), host tools present/version drift + upgrade command, protocol supported, tmux, container runtime, IDE advertised, free disk; never pre-connect hook; bounded (src/remo_cli/core/diagnostics.py)
- [X] T022 [P] [US2] Tests: each induced fault (≥8) reported with remedy; planted secrets absent; read-only (spies on configure/run_playbook/save_known_host/pre-connect hook) (tests/unit/core/test_diagnostics.py)
- [X] T023 [US2] `cli/doctor.py`: `remo doctor [NAME...] [--all] [--json] [--timeout]`, text and JSON, exit 1 on any fail; register in main (src/remo_cli/cli/doctor.py, src/remo_cli/cli/main.py)
- [X] T024 [P] [US2] CLI tests: JSON parses, stdout only JSON, exit codes, unknown host name → error document (tests/unit/cli/test_doctor.py)

## Phase 5: US3 — remo list (P1)

- [X] T030 [US3] `core/inventory.py`: models, cache load/save (atomic, 0600, schema check), `collect_inventory(hosts, *, timeout, offline, now, probe)`: thread pool, overall deadline, states, freshness, billable from descriptor, unknown-type hosts; uses only `capabilities` + `projects list`
- [X] T031 [P] [US3] Tests: reachable/unreachable/needs-upgrade/unknown-type/offline, stale from cache with observed_at, slow host bounded (SC-004), corrupt cache warning, billable marker from `cost_notice` (US7), same-named projects on two hosts stay distinct, never calls `sessions list` or pre-connect hook (tests/unit/core/test_inventory.py)
- [X] T032 [US3] `cli/inventory.py`: `remo list [--json] [--offline] [--timeout]`; host and project completers (src/remo_cli/cli/inventory.py, src/remo_cli/cli/main.py)
- [X] T033 [US3] Wire completers: `remo shell NAME`, `-p`; `remo projects * HOST`; `remo doctor NAME`; `remo jobs * HOST` (src/remo_cli/cli/{shell,projects,doctor,jobs}.py)
- [X] T034 [P] [US3] CLI + completion tests (tests/unit/cli/test_inventory.py)
- [X] T035 [US3] Architecture: add new core modules to the provider-literal gate (tests/unit/test_architecture_provider_literals.py)

## Phase 6: US4 + US7 — first run and cost (P2/P3)

- [X] T040 [US4] `ProviderDescriptor.cost_notice` (src/remo_cli/core/provider_registry.py); generated `create` prints it to stderr before provisioning (src/remo_cli/cli/providers/factory.py)
- [X] T041 [P] [US4] Declare notices in the EC2 and Hetzner descriptors (plugins/ec2/src/remo_provider_ec2/descriptor.py, plugins/hetzner/src/remo_provider_hetzner/descriptor.py) + plugin tests (plugins/*/tests/unit/test_cost_notice.py)
- [X] T042 [P] [US4] Core tests: notice shown on stderr for a declaring descriptor, absent otherwise, no prompt added; built-ins declare none (tests/unit/cli/test_cost_notice.py)
- [X] T043 [US4] docs/getting-started.md (install → doctor → local/SSH/provider → project → shell → detach → resume → IDE status → upgrade/recovery)
- [X] T044 [US7] docs/costs.md (stop vs destroy, storage, snapshots, no autonomous teardown, stop rule, OPEN-1 noted neutrally as not offered)
- [X] T045 [US4] Docs test: every `remo …` command and long flag in getting-started.md exists in the Click tree (tests/unit/test_docs_getting_started.py)
- [X] T046 [US4] docs/provider-plugins.md documents `cost_notice`; README links the three new guides (README.md, docs/provider-plugins.md)

## Phase 7: US5 — upgrade preview (P2)

- [X] T050 [US5] `core/upgrade_plan.py`: `UpgradePlan`, `build_upgrade_plan(host, command, only, skip, timeout, probe)`, `render_plan()`
- [X] T051 [US5] `remo configure NAME --dry-run [--json]` (src/remo_cli/cli/added.py)
- [X] T052 [US5] Provider `upgrade --dry-run [--json]` in the factory, never calling the provider module (src/remo_cli/cli/providers/factory.py)
- [X] T053 [P] [US5] Tests: reachable/outdated/unreachable plans, JSON, no ansible/provider call (tests/unit/core/test_upgrade_plan.py, tests/unit/cli/test_upgrade_dry_run.py)

## Phase 8: US6 — detached jobs (P2)

- [X] T060 [US6] Move job engine into remo-lib (`remo_jobs_dir`, `remo_new_job_id`, `remo_prune_jobs` (7 days, finished only), `remo_start_job`), remo-host's `start_job` delegates (ansible/roles/user_setup/templates/remo-lib.sh.j2, remo-host.sh.j2)
- [X] T061 [US6] `remo-host jobs list --json [--project]`, `jobs cancel --job ID --json`, additive status fields, capabilities ops `jobs.list`/`jobs.cancel`/`exec.jobs` (ansible/roles/user_setup/templates/remo-host.sh.j2)
- [X] T062 [US6] `project-launch --detach` starts an `exec` job (host and container paths; in-container PID file; stop-rule registration kept; pointer line in old log) (ansible/roles/user_setup/templates/project-launch.sh.j2)
- [X] T063 [P] [US6] Host-script tests on the rendered templates: two jobs, separate logs/exit codes, list, status, cancel (host job), running job survives prune, finished old job pruned, bad id rejected, TERM-ignoring job escalated to KILL (grace overridable by `REMO_JOB_CANCEL_GRACE` for tests), detached worker still registered with the stop rule (FR-055), capabilities advertise ops (tests/unit/test_host_jobs.py)
- [X] T064 [US6] Client: `build_remo_host_argv` for `jobs list`/`jobs cancel`; `list_jobs`, `cancel_job`, `get_job_detail` (src/remo_cli/core/remo_host_client.py); `models/detached_job.py`
- [X] T065 [US6] `providers/jobs.py` (capability check → upgrade advice, typed errors) and `cli/jobs.py` (`list|show|cancel`, `--json`, confirm with `--yes`) (src/remo_cli/providers/jobs.py, src/remo_cli/cli/jobs.py, src/remo_cli/cli/main.py)
- [X] T066 [P] [US6] Python tests: model derivation (cancelled/interrupted), client argv, CLI JSON, cancel EOF declines exit 3, old host advice (tests/unit/cli/test_jobs.py, tests/unit/models/test_detached_job.py)
- [X] T067 [US6] Update existing tests pinning the remo-host capabilities operations list and project-launch detach output (tests/**)

## Phase 9: US8 — edge fixes (P3)

- [X] T070 [US8] Tab identity discriminators (#245) (src/remo_cli/core/tab_identity.py) + tests (tests/unit/core/test_tab_identity.py)
- [X] T071 [US8] Verify #246 coverage exists (tests/integration/test_resume_slow_connect.py); record in evidence.md
- [X] T072 [US8] `tests/smoke/pty_shell.py` stdlib PTY driver; smoke-test.yml Incus job steps: `remo doctor NAME --json`, `remo list --json`, add a project, run the PTY driver (#15); keep `test_smoke_test_scope.py` passing (.github/workflows/smoke-test.yml)
- [X] T073 [US8] File a follow-up issue for the #15 picker scenario (needs two instances) (gh issue create)

## Phase 10: Polish

- [X] T080 CLAUDE.md + AGENTS.md structure diagrams and Recent Changes; move the displaced entry to docs/feature-history.md
- [X] T081 evidence.md: refs, commands, results, NOT RUN list (FR-070)
- [X] T082 Full gates: core suite, plugin suites, ruff, mypy, ruff format on plugins and new tests
- [X] T083 File issues for any deferred item found during implementation (gh issue create)

## Implementation Notes

- T012: the stderr assertion lives in the existing `tests/unit/test_provider_plugins.py` (`_warnings_from` now asserts stdout is empty) rather than a new file.
- T031/T034: hosts of an uninstalled provider type were first only counted (`unlisted_entries`), because the registry's read-only view exposed only a count. #350 added their name and type to the view (`RegistryView.unknown`); `remo list` now shows each as an `unknown-type` row with the install remedy, and `unlisted_entries` stays (additive). CLI tests are in `tests/unit/cli/test_inventory_cmd.py`.
- T060: the shared helpers (`remo_jobs_dir`, `remo_new_job_id`, `remo_job_running`, `remo_jobs_prune`, `remo_json_escape`) moved to remo-lib; each script keeps its own job start (remo-host `start_job`, project-launch's detach block) because the two start different worker shapes.
- T063: the FR-055 registration test is the existing ownership test (it fails in this root container on origin/main too — see evidence.md); a container-path job test (`ContainerJobHost`) was added during review.
- T064: the detail call is `get_job`.
- T066: CLI tests are in `tests/unit/cli/test_jobs_cmd.py`.
- T071: #246 verified fixed by spec 037 (`tests/integration/test_resume_slow_connect.py`).
- T073: #348. T083: #349 (OPEN-1), #350, #351.
