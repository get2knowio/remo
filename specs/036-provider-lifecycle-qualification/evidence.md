# Evidence: provider lifecycle, persistence and registry safety (036)

- **Source ref**: branched from `main` at `bc1c32a`.
- **Environment**: Linux container, Python 3.13.18, ansible-core 2.19.15,
  running as **root** (uid 0). No Docker, Incus, Proxmox, AWS or Hetzner
  access was used. Nothing in this change created, modified or deleted a
  cloud resource or dispatched a workflow.
- **Authority**: the remote CI matrix and the Incus pull-request smoke job
  are the authority for this branch. Local runs below are supporting
  evidence.

## Local verification

Exact commands, counts and baseline failures are recorded in
"Gate results" at the end of this file.

## Registry traceability (US2, FR-006 to FR-011)

| Requirement | Covered by |
|---|---|
| FR-006 atomic, serialized writes; no lost updates | `tests/integration/test_registry_concurrency.py::test_concurrent_upserts_never_lose_entries`; `tests/unit/core/test_registry_locking.py` (lock timeout, atomic-write failure leaves prior state) |
| FR-007 corrupt, unparsable or newer-version file → typed error, file unchanged | `tests/unit/core/test_registry_qualification.py::test_unreadable_registry_survives_a_failed_mutation_byte_for_byte` (truncated, garbage, wrong shape, newer version; mutator never called; no stray files) |
| FR-008 non-clobbering migration backup; documented restore round-trips | `tests/unit/core/test_registry_migration.py` (backup kept); `test_registry_qualification.py::test_restoring_the_migration_backup_remigrates_the_same_entries`, `::test_restoring_a_copied_registry_round_trips`; procedure in `docs/providers.md` "Registry backup and recovery" |
| FR-009 no removals without a complete probe; generic conformance | `tests/unit/core/test_reconcile.py::TestProbeConformanceEveryProvider` (loops over every registered descriptor, asserts the built-ins are included, no type literal: incomplete probe → zero removals, `ProbeError` → exit 1 and byte-identical registry, concurrent change → exit 1 and the other writer's file kept). Per provider: `tests/unit/providers/test_incus_sync.py::test_listing_failure_raises_probe_error`; `tests/unit/providers/test_proxmox_sync.py::test_tag_dump_failure_raises_probe_error_not_zero_marked`, `::test_pct_list_failure_also_raises_probe_error`; `plugins/ec2/tests/unit/test_ec2_sync.py::test_first_call_failure_raises_probe_error`, `::test_second_page_failure_yields_complete_false_without_probe_error`; `plugins/hetzner/tests/unit/test_hetzner_sync.py::test_first_page_failure_raises_probe_error`, `::test_second_page_failure_yields_complete_false_without_probe_error`. Core literal guard: `tests/unit/test_architecture_provider_literals.py` |
| FR-010 same name in another scope never matches | `test_registry_qualification.py::TestSameNameAcrossScopes` (two hosts, `nuc` vs `nuc2` prefix, another provider type, two regions) |
| FR-011 no secrets in the registry | `test_registry_qualification.py::test_no_registered_type_serializes_a_secret_shaped_key` (every registered type); this file and the spec quote no credential |

No gap found that needed a separate issue (T014/T016).

## Destroy safety (US1, FR-001 to FR-005)

| Requirement | Change | Covered by |
|---|---|---|
| FR-001 confirmation; EOF/decline abort with exit 3 before anything changes | unchanged behaviour, now pinned | `tests/unit/core/test_lifecycle.py::test_eof_at_the_prompt_aborts_before_teardown` and the existing decline tests |
| FR-002 entry kept on teardown failure or interrupt; removal only after success | `core/lifecycle.run_destroy` no longer removes in `finally` (supersedes Spec 018's "always remove") | `test_lifecycle.py::test_registry_entry_kept_when_teardown_fails`, `::test_registry_entry_kept_when_teardown_is_interrupted`, `::test_rerun_after_failed_teardown_removes_the_entry`; `tests/unit/cli/providers/test_incus_snapshot.py::test_playbook_failure_keeps_the_registry_entry`, `::test_playbook_success_removes_the_registry_entry` |
| FR-003 idempotent teardown; "could not ask" is never "not found" | Incus teardown fails unless `incus info` succeeds or says "not found"; Proxmox teardown fails closed when `/etc/pve/lxc` is unreadable or `grep` errors | `tests/ansible/test_teardown_existence.py` (10 real `ansible-playbook` runs against fake `incus`/`pct`, including a shell "command not found", which is not absence). Audit (T011): `aws_teardown.yml` and `hetzner_teardown.yml` use API modules that are idempotent on absent resources and fail on authorization errors; EC2 is scoped by `tag:Name` plus `tag:remo`, Hetzner by server name. No change needed. |
| FR-004 `remo remove NAME --forget` | new flag; local registry only, confirmation default No, refuses an ambiguous name | `tests/unit/providers/test_added_update_remove.py::TestRemoveForget` (7), `tests/unit/cli/test_remove_cmd.py` |
| FR-005 storage kept unless the removal flag is given | unchanged, cited | `plugins/ec2/tests/unit/test_ec2_snapshot.py` (storage-flag tests), `plugins/hetzner/tests/unit/test_hetzner_snapshot.py` (`remove_volume`), `test_incus_snapshot.py` (`--remove-storage`), `tests/unit/cli/providers/test_proxmox_snapshot.py` (`--purge`) |

## Provider fixes (US4) and SC-006 fail-before-fix

Each new test was run with the production change stashed, then restored.

| Issue | Fix | Test | Before fix | After fix |
|---|---|---|---|---|
| #288a deacon staging dir vanished | fixed root-owned `/var/cache/remo-deacon-<version>` (0700; never a world-writable dir), re-ensured and checksum re-verified before `unarchive`, removed in `always` | `tests/ansible/test_deacon_role.py` (5 new) | 5 failed | 10 passed |
| #288b "Could not locate root volume" | bounded retry for live instances (6 describes, backoff 1, 2, 4, 8, 8 s, injectable `sleep`); dead instances fail at once; message names id and state. The re-run cause (terminated twin) was already fixed by #325 | `plugins/ec2/tests/unit/test_ec2_root_volume.py` | failed (no `sleep`/`attempts` parameters; message lacked state) | 10 passed |
| #12 `hetzner_volume_result` deep access | `| default()` on every registered-result access in `hetzner_server`, plus asserts with a clear message for a missing IP or volume id | `plugins/hetzner/tests/ansible/test_hetzner_server_defaults.py` (real `ansible-playbook` render with skipped results) | failed (undefined attribute) | 5 passed |
| #10 SSH readiness after auto-start | provider-neutral `core/ssh.wait_for_tcp_port`; EC2 waits up to 120 s for port 22 on the new IP after auto-start **and** after explicit `remo ec2 start`, for direct access only; warns and continues on timeout | `tests/unit/core/test_ssh_wait.py` (7), `plugins/ec2/tests/unit/test_ec2_auto_start.py` (9) | errors (no `wait_for_tcp_port` to patch) | passed |
| #19 Incus memory limit | already supported; now pinned | `tests/unit/providers/test_incus_create_memory.py` (create wiring + real `incus_resize.yml` run setting `limits.memory 6144MiB`) | n/a (no defect) | 4 passed |

Combined pre-fix run of the three plugin test files: 13 failed, 7 errors,
2 passed (the 2 are the "already mapped on first describe" and "role
registers the results" baselines, which hold before and after).

Note on #10: `remo ec2 create` provisions SSM access. Direct access is
reachable only through the playbook's `aws_access_mode=direct` variable, so
the port wait guards such entries; SSM entries keep the agent-online wait.

## Lifecycle evidence matrix (US3, FR-012)

Lane references are to `.github/workflows/smoke-test.yml`. The last fully
green scheduled-path run before this change is
[run 49541303366](https://github.com/get2knowio/remo/actions/runs/49541303366)
(`25bf057`: aws, hetzner and incus all passed). In the later
[run 49547403662](https://github.com/get2knowio/remo/actions/runs/49547403662)
(`fce1fe8`) hetzner and incus passed and aws failed at `Provision`, the
SSM drop tracked outside this spec (#328). Steps marked **new** run for
the first time on the first `main` push after merge (Incus: on this PR).

### Incus (free PR lane)

| Verb | Evidence | Local tests |
|---|---|---|
| host bootstrap | `lane:smoke-test#incus/Bootstrap Incus`; run 49541303366 | — |
| create | `lane:smoke-test#incus/Create container` (now with `--memory 6144`, **new**); run 49541303366 | `test_incus_create_memory.py`, `test_incus_marker.py` |
| info | `lane:smoke-test#incus/Test info command`; run 49541303366 | — |
| resize | `lane:smoke-test#incus/Memory limit — set at create`, `/Memory limit — resize` (**new**, NOT RUN until this PR's lane) | `test_incus_create_memory.py` |
| upgrade | `lane:smoke-test#incus/Test upgrade (idempotent)`; run 49541303366 | — |
| snapshot create/list/restore/delete | `lane:smoke-test#incus/Snapshot — create`, `— list shows the new snapshot`, `— restore round-trip`, `— delete`; run 49541303366 | `test_incus_snapshot.py` |
| destroy | `lane:smoke-test#incus/Snapshot — destroy-time cleanup prompt`, `/Teardown`; run 49541303366 | `test_lifecycle.py`, `test_incus_snapshot.py`, `test_teardown_existence.py` |
| list | no lane step | covered through the shared list command tests |
| sync | no lane step | `test_incus_sync.py`, `test_reconcile.py` |
| tag | no lane step (create applies the marker) | `test_incus_marker.py` |

### Proxmox

Every row: `limited — no CI lane; node SSH must read /etc/pve (#75)`.
Real-node checklist: quickstart §3.5, NOT RUN — needs access to a
disposable Proxmox VE node.

| Verb | Local tests |
|---|---|
| host bootstrap, create, info, list, upgrade, resize, tag | `tests/unit/providers/test_proxmox*.py` |
| sync | `test_proxmox_sync.py`, `test_reconcile.py` |
| snapshot create/list/restore/delete | `test_proxmox_snapshot.py` |
| destroy | `test_teardown_existence.py` (fail closed on unreadable `/etc/pve`), `test_lifecycle.py` |

### Hetzner (paid lane: push to `main`, weekly, manual; never PRs)

| Verb | Evidence | Local tests |
|---|---|---|
| create | `lane:smoke-test#hetzner/Provision`; run 49541303366 | `plugins/hetzner/tests` |
| info | `lane:smoke-test#hetzner/Test info command`; run 49541303366 | — |
| snapshot create/list/delete | `lane:smoke-test#hetzner/Snapshot — create (async kickoff)`, `— list shows pending then available`, `— delete`; run 49541303366 | `test_hetzner_snapshot.py` |
| snapshot restore | NOT RUN — needs Hetzner test project spend (quickstart §3.2) | `test_hetzner_snapshot.py` |
| resize | `lane:smoke-test#hetzner/Resize — grow volume`, `/Resize from the fresh interpreter`. Both passed on `main` in [run 50187374363](https://github.com/get2knowio/remo/actions/runs/50187374363/job/154775515463). | `test_hetzner_server_defaults.py` |
| destroy | `lane:smoke-test#hetzner/Destroy from the fresh interpreter`. Passed on `main` in [run 50187374363](https://github.com/get2knowio/remo/actions/runs/50187374363/job/154775515463). | `test_lifecycle.py` |
| upgrade, list, tag | no lane step | `plugins/hetzner/tests` |
| sync | no lane step | `test_hetzner_sync.py` |

### AWS EC2 (paid lane: push to `main`, weekly, manual; never PRs)

| Verb | Evidence | Local tests |
|---|---|---|
| create | `lane:smoke-test#aws/Provision`; run 49541303366 (failed at this step in run 49547403662, #328) | `plugins/ec2/tests` |
| info | `lane:smoke-test#aws/Test info command`; run 49541303366 | — |
| snapshot create/list/delete | `lane:smoke-test#aws/Snapshot — create (async kickoff)`, `— list shows pending then available`, `— delete`; run 49541303366 | `test_ec2_snapshot.py`, `test_ec2_root_volume.py` |
| snapshot restore | NOT RUN — needs AWS test account spend (quickstart §3.3) | `test_ec2_snapshot.py` |
| destroy | `lane:smoke-test#aws/Teardown`; run 49541303366 | `test_lifecycle.py`, `test_ec2_snapshot.py` |
| stop, start, reboot, auto-start | NOT RUN — needs AWS test account spend (quickstart §3.3) | `test_ec2_auto_start.py` |
| resize | NOT RUN — needs AWS test account spend (quickstart §3.3) | `test_ec2_upgrade_resize.py` |
| upgrade, list | no lane step | `plugins/ec2/tests` |
| sync | no lane step | `test_ec2_sync.py` |

Destroy failure retention against a real provider (quickstart §3.4) and
the billable-resource audit (§3.6) are NOT RUN — they need the same
account approvals. All NOT RUN paid items are tracked in #330.

## Proxmox #75 decision (FR-016)

Node SSH as a user that can run `pct` and read `/etc/pve`, with the node's
host key verified as for any SSH host, is sufficient for secure support.
The REST migration in #75 is a least-privilege and robustness improvement,
not a security blocker. Proxmox is documented as limited scope
(`docs/proxmox.md` "Support scope", `docs/providers.md`): no CI lane. The
fail-closed teardown (FR-003) stops the root-SSH model from reporting an
unreadable node as "already destroyed". #75 stays open.

## Issue dispositions

| Issue | Disposition |
|---|---|
| #288 | Closed by this change: #288a (staging dir) fixed here; #288b's re-run cause fixed by #325, plus the bounded retry here |
| #12 | Closed by this change |
| #10 | Closed by this change (auto-start and explicit `start`) |
| #19 | Closed by this change (already supported; now tested on the PR lane and documented) |
| #96 | Verified on `main` in run 50187374363. See [Spec 019 T059](../019-hygiene-deps-docs/tasks.md). |
| #75 | Stays open (REST follow-up; not required for secure support) |

## Deferred work (filed)

- #329 — EC2 and Hetzner snapshots do not capture the persistent
  `/home/remo` volume (documented here; behaviour decision deferred).
- #330 — run the paid qualification checklist (quickstart §3).

## Gate results

All runs below are local, in the root container described above. Remote CI
is the authority.

| Gate | Command | Result |
|---|---|---|
| Core suite (no plugins) | `uv sync --all-extras --no-extra hetzner --no-extra ec2 && uv run --no-sync --with pytest-xdist --with pytest-timeout pytest -n 6 -rf --timeout 600` | 4023 passed, 141 failed, 50 skipped (44 min) |
| Baseline for those 141 | the same 141 node ids on `bc1c32a` (detached worktree) | 140 failed, 1 passed |
| Branch-only failure | `tests/unit/test_ansible_templates.py::test_remo_host_sessions_list_json_stdout_only` | passed 3 of 3 times in isolation; a timing flake under parallel load (state read as `unknown`), in a file this change does not touch |
| Hetzner plugin suite | `uv sync --all-extras && uv run --no-sync pytest plugins/hetzner/tests` | 152 passed |
| EC2 plugin suite | `uv run --no-sync pytest plugins/ec2/tests` | 174 passed |
| Lint | `uv run ruff check src/remo_cli`; `ruff check plugins/ec2/src plugins/hetzner/src` | clean |
| Types | `uv run mypy src/remo_cli` (95 files); `mypy plugins/ec2/src`; `mypy plugins/hetzner/src` | clean |
| Format | `uv run ruff format --check plugins/hetzner plugins/ec2` | 53 files already formatted |
| Tier 2 wheels | `uv build --wheel --all-packages -o dist && scripts/check_plugin_wheels.sh dist` | OK; the changed roles are in the wheels |
| Docs/architecture | `pytest tests/unit/test_docs_structure.py tests/unit/test_architecture.py tests/unit/test_architecture_provider_literals.py` | 14 passed |

The 140 baseline failures are environmental and identical on `bc1c32a`:
`test_install_script.py` (74), `test_session_shell_container_ownership.py`
(32), `test_session_shell_terminals.py` (19), `test_session_shell.py` (8),
`test_remo_term.py` (3) and one each in `web/test_setup_api.py`,
`core/test_web_adopt_trust.py`, `cli/test_connector_lazy_import.py` and
`core/test_registry_migration.py` (root ignores `chmod 000`). The
session-shell ownership tests also run until the per-test timeout in this
container.
