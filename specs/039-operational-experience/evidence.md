# Evidence: 039 Operational experience

Branch `039-operational-experience`, based on `origin/main` 7ad6eae. All work
uncommitted at the time of writing; the coordinator commits.

## Requirement → evidence

| Area | Requirements | Evidence |
|---|---|---|
| Output streams, color, hints | FR-001–FR-003 | `tests/unit/core/test_output_streams.py`; `tests/unit/core/test_provider_plugins.py` (warnings on stderr, stdout empty); `tests/unit/core/test_tab_records.py` |
| JSON boundary, exit codes | FR-004, FR-005 | `tests/unit/cli/test_json_boundary.py` |
| Noninteractive confirmations, timeouts | FR-006, FR-007 | `tests/unit/test_confirm_audit.py` (AST audit of every `confirm(` call); `tests/unit/core/test_output_streams.py` (end-of-input note names `--yes`); `tests/unit/cli/test_jobs_cmd.py` (cancel declines on EOF, exit 3) |
| `remo doctor` | FR-010–FR-014 | `tests/unit/core/test_diagnostics.py` (≥8 induced faults, secrets absent, read-only), `tests/unit/cli/test_doctor_cmd.py` |
| `remo list` + completion | FR-020–FR-027, FR-033 | `tests/unit/core/test_inventory.py`, `tests/unit/cli/test_inventory_cmd.py`; uninstalled-provider rows → #350 |
| Cost notices, costs guide | FR-031, FR-032, FR-034 | `tests/unit/cli/test_cost_notice.py`, `plugins/{ec2,hetzner}/tests/unit/test_cost_notice.py`, `docs/costs.md`; idle handling OPEN → #349 |
| Getting started guide | FR-030, FR-035 | `tests/unit/test_docs_getting_started.py` (every command/flag in the guide exists in the Click tree) |
| Upgrade/configure dry run | FR-040–FR-042 | `tests/unit/core/test_upgrade_plan.py` |
| Detached jobs | FR-050–FR-057 | `tests/unit/test_host_jobs.py` (host and dev-container paths, cancel incl. TERM-ignoring and exit-0-on-TERM jobs, prune, bad ids, JSON safety), `tests/unit/models/test_detached_job.py`, `tests/unit/cli/test_jobs_cmd.py`, `tests/unit/test_ansible_templates.py` (capabilities ops, help) |
| Tab identity (#245) | FR-060 | `tests/unit/core/test_tab_identity.py` |
| Slow-connect resume (#246) | FR-061 | Already fixed by spec 037: `tests/integration/test_resume_slow_connect.py`; not reworked |
| PTY smoke (#15) | FR-062 | `tests/smoke/pty_shell.py` + `.github/workflows/smoke-test.yml` Incus steps; `tests/unit/test_smoke_test_scope.py`; picker scenario → #348 |
| Architecture | — | `tests/unit/test_architecture_provider_literals.py` (new core modules gated) |

## Commands run

- Core: `uv sync --all-extras --no-extra hetzner --no-extra ec2 && uv run --no-sync pytest` — see Results.
- Plugins (separate copy with plugin extras): `uv run --no-sync pytest plugins/ec2/tests` → 180 passed; `plugins/hetzner/tests` → 156 passed.
- `uv run --no-sync ruff check src/remo_cli` → pass; `uv run --no-sync mypy src/remo_cli` → pass (104 files).
- `uv run --no-sync ruff format --check plugins/hetzner plugins/ec2` → pass; `ruff format`/`ruff check` on every new test file → pass.
- `bash -n` on rendered `remo-host` and `project-launch` → ok.
- `tests/smoke/pty_shell.py` validated against a fake `remo` (one positive, two negative runs).

## Results

Core suite, full run (`--deselect tests/unit/test_session_shell_container_ownership.py`,
which was run on its own): 150 failed, 4545 passed, 50 skipped. Every one of
the 150 failing ids was then re-run on an untouched `origin/main` copy: 108 fail
there identically (pre-existing, below); the other 42 were existing tests that
pinned the old stream/color contract (warnings on stdout, color without a
terminal) or the provider `upgrade` signature. They were updated to assert the
new contract (warnings on stderr; color forced on through a `terminal`
fixture; `--dry-run/--json` excluded from the CLI↔impl signature check because
the generated command answers them without calling the provider) and all 42
pass. Negative assertions that would have gone vacuous were moved to stderr
too. The ownership file: 32 failed on this branch and the same 32 on
`origin/main`.

Final targeted run (every new and modified test file, plus `tests/unit/providers`
and `tests/unit/cli`): 1573 passed, 1 skipped, 2 failed — both pre-existing
(listed below).

## Independent review (fixes)

A second, independent review of the working tree confirmed and fixed:

- `remo-host jobs cancel` on a container job: escalation to KILL was decided by
  the host worker's liveness, but the host-side exec client exits as soon as it
  is signalled while the container's processes keep running, so a command that
  ignored TERM inside the container survived the cancel. The in-container side
  now waits out the grace period and KILLs on its own; the host side waits on
  the worker's whole process group. Test: `test_host_jobs.py::
  test_a_container_job_ignoring_term_is_killed_inside_the_container` (fails on
  the previous implementation, three runs of three), and the host-side TERM test
  now asserts the stubborn process is gone.
- A dead job whose worker pid was reused by an unrelated process (after a
  reboot) read as running, was never pruned, and `jobs cancel` would have
  signalled that process and its group. Job meta now records the worker's
  kernel start time (`pid_start`); a mismatch reads as interrupted. Test:
  `test_a_reused_pid_is_neither_running_nor_signalled`.
- `DetachedJob.status` reported `succeeded` for a job cancelled while running
  whose command exited 0 on TERM, contradicting the host contract and the
  model's own docstring; the test case that pinned it was corrected.
- `--json` commands printed no document on an untyped failure (an unreadable
  registry: `remo list --json`, `remo jobs list --json`) or on a usage error
  raised by the command itself; `json_command` now emits the error document for
  both (exit 1 / Click's 2).
- `remo list` probed at most 16 hosts at once, so with many slow hosts a
  reachable host queued behind them was reported as "no answer". Up to 64 are
  now asked at once, and a host never asked says so.
- `remo doctor local` aborted the whole report when `remo local setup` had not
  finished (the transport raised before probing); it is now a failed check with
  the setup remedy, and any host's unexpected failure is that host's failed check.
- `remo add` (update) and `remo remove` exited 1 when declined, against the
  documented exit code 3.
- `remo jobs list -p` refused existing project names with spaces.
- Ansible play headers were colored on a non-terminal stdout.
- The detach follow-up hint did not quote the host or project.

## Pre-existing failures (this container only)

108 ids fail identically on `origin/main`: `tests/unit/test_install_script.py`
(74), `tests/unit/test_session_shell_terminals.py` (19),
`tests/unit/test_session_shell.py` (8), `tests/unit/test_remo_term.py` (2),
`tests/unit/web/test_setup_api.py`, `tests/unit/test_ansible_templates.py`,
`tests/unit/core/test_web_adopt_trust.py`, `tests/unit/core/test_registry_migration.py`,
`tests/unit/cli/test_connector_lazy_import.py` (1 each; the last refuses to run
as root). Plus:

The container runs as root with heavy concurrent load. These fail identically
on an untouched `origin/main` copy:

- `tests/unit/test_session_shell_container_ownership.py` — gated viewer /
  detached-launch tests time out (e.g.
  `test_detached_worker_is_protected_before_the_engine_sees_its_exec`,
  `test_container_already_running_is_not_stopped`: both FAILED on the
  `origin/main` copy, 2 failed in 135 s).
- `tests/unit/test_ansible_templates.py::test_remo_host_sessions_list_json_stdout_only`
  — FAILED on the `origin/main` copy.

## NOT RUN

- The Incus smoke lane in `.github/workflows/smoke-test.yml` (doctor/list JSON,
  project + detached job, PTY shell, cancel) — needs the CI runner; runs on the PR.
- Any live cloud step (EC2/Hetzner create with the cost notice, real stop/destroy).
- `remo jobs cancel` against a real dev container (the hermetic test shares the
  host process table).
