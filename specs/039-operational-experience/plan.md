# Implementation Plan: Onboarding, Noninteractive CLI and Operational Experience

**Branch**: `039-operational-experience` | **Date**: 2026-12-16 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/039-operational-experience/spec.md`

## Summary

Make remo predictable for scripts and agents, diagnosable, and truthful about
what it knows, without adding services or changing the host protocol
incompatibly:

1. **Output contract** — warnings and post-command hints move to stderr (#220),
   color only on a terminal without `NO_COLOR`, one JSON document on stdout for
   every `--json` command (error document on failure), one documented exit-code
   table, and a confirmation audit.
2. **`remo doctor`** — read-only workstation checks plus bounded per-host checks
   over the existing noninteractive transport, every finding sanitized and paired
   with a remedy.
3. **`remo list`** — a reusable core inventory (`core/inventory.py`) that probes
   every registered host concurrently with a per-host bound, using only read-only
   `remo-host capabilities` and `projects list` (never `sessions list`, which runs
   the stop rule), with an atomic workstation cache that labels stale and cached
   data with its observation time; project-name completion reads that cache.
4. **First run and cost** — `docs/getting-started.md`, `docs/automation.md`,
   `docs/costs.md`; an optional `ProviderDescriptor.cost_notice` printed to stderr
   by the generated `create`, declared by the EC2 and Hetzner plugins.
5. **Upgrade preview** — `--dry-run` (and `--json`) on `remo configure` and every
   provider `upgrade`, built by `core/upgrade_plan.py` from the existing tools probe.
6. **Detached jobs** — detached launches become `remo-host` jobs (id, own log,
   exit code, cancel marker), new additive `jobs list` / `jobs cancel` verbs, a
   prune that never removes a running job, and `remo jobs list|show|cancel`.
7. **Edge fixes** — tab identity discriminators (#245), #246 verified, a
   stdlib-PTY interactive shell smoke step on the per-PR Incus lane (#15).

## Technical Context

**Language/Version**: Python 3.11–3.13 (CLI); Bash >= 4 host scripts (Jinja2
templates rendered by Ansible); POSIX sh for `remo-term`.

**Primary Dependencies**: Click, stdlib (`concurrent.futures`, `subprocess`,
`json`, `pty`); no new runtime or dev dependencies.

**Storage**: `<REMO_HOME>/inventory-cache.json` (new, workstation, atomic JSON,
schema-versioned, never the registry); host job files under
`~/.local/state/remo/jobs/` (existing directory, additive files).

**Testing**: pytest (core suite without plugins; plugin suites separately);
rendered host-script harness (`tests/unit/test_session_shell.py::render`,
`tests/unit/tmux_harness.py`) for job verbs; real-sshd fixture
(`tests/integration/sshd_fixture.py`) for bounded probes where useful.

**Target Platform**: Linux/macOS/WSL2 workstations; Linux and macOS hosts.

**Project Type**: CLI with host-side scripts.

**Performance Goals**: `remo list` finishes within per-host timeout (default 5 s)
+ 2 s with any number of unreachable hosts; `remo list --offline` and project
completion make no network call.

**Constraints**: read-only discovery (no pre-connect hook, no `sessions list`, no
configure); BatchMode SSH; no secrets in output; host protocol stays v1 (additive
operations only); no generated web artifact changes (`JobStatus`/`JobState` are
untouched — the CLI uses its own model).

**Scale/Scope**: tens of hosts, hundreds of projects; job list bounded by the
7-day retention window.

## Constitution Check

| Principle | How this plan complies |
|---|---|
| I Layering | New Click wiring in `cli/{doctor,inventory,jobs}.py`; business logic in `providers/jobs.py`; shared, provider-neutral logic in `core/{diagnostics,inventory,upgrade_plan}.py`; models in `models/detached_job.py`. `test_architecture.py` unchanged and passing. |
| II Providers declared | Cost text is a descriptor field (`cost_notice`) declared by the plugins; core never names a provider. `test_architecture_provider_literals.py` gate extended to the new core modules. |
| III Typed errors | New failures raise `core/errors.py` types; JSON commands render `{"error":{"kind","message"}}` from the `ProviderError` class name at the CLI boundary; exit codes unchanged (0/1/2/3). |
| IV Generated contracts | No FastAPI model or WS frame changes; no regeneration. |
| V Ansible defaults | No new registered-variable access; host-script changes are Jinja templates only. |
| VI Every skip/fail path | Each doctor check's fail/warn/skip, each inventory state, each job state, dry-run unreachable path, cache corruption, plugin-missing type are tested. |
| VII Idempotent | Doctor, list and dry-run make no changes; cache writes are atomic and repeatable; job prune is idempotent; registry untouched. |
| VIII Docs | README, `docs/getting-started.md`, `docs/automation.md`, `docs/costs.md`, `docs/provider-plugins.md`, `docs/transports.md`; CLAUDE.md/AGENTS.md structure diagrams updated; docs test checks every command in the guide. |
| IX Releases | No packaging surface changes (no new entry points, extras, package data beyond existing templates). Templates already ship as package data: Tier 1 suffices; noted in the PR. |

No violations; Complexity Tracking empty.

## Project Structure

### Documentation (this feature)

```text
specs/039-operational-experience/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── evidence.md            # readiness ledger (FR-070), filled at implementation
├── contracts/
│   ├── cli.md             # doctor, list, jobs, --dry-run, exit codes, streams
│   ├── json-output.md     # JSON document shapes
│   └── remo-host-jobs.md  # additive jobs verbs and payloads (protocol v1)
└── tasks.md
```

### Source Code (repository root)

```text
src/remo_cli/
├── cli/
│   ├── main.py            # post-command hints → stderr; register doctor/list/jobs
│   ├── doctor.py          # NEW remo doctor
│   ├── inventory.py       # NEW remo list + host/project completers
│   ├── jobs.py            # NEW remo jobs list|show|cancel
│   ├── shell.py           # NAME + -p completion
│   ├── added.py           # configure --dry-run/--json
│   ├── projects.py        # HOST completion
│   └── providers/factory.py  # create cost notice; upgrade --dry-run/--json
├── core/
│   ├── output.py          # stderr warnings/hints, color gate, emit_json/json_error, confirm EOF note
│   ├── diagnostics.py     # NEW doctor checks + sanitize()
│   ├── inventory.py       # NEW collect_inventory + cache
│   ├── upgrade_plan.py    # NEW UpgradePlan
│   ├── provider_registry.py  # ProviderDescriptor.cost_notice
│   ├── remo_host_client.py   # jobs list / jobs cancel argv + calls
│   ├── ssh.py             # probe_host_tools(timeout=)
│   └── tab_identity.py    # discriminators (#245)
├── providers/jobs.py      # NEW job business logic
└── models/detached_job.py # NEW DetachedJob
ansible/roles/user_setup/templates/
├── remo-lib.sh.j2         # remo_job_* helpers (moved from remo-host)
├── remo-host.sh.j2        # jobs list/cancel, prune keeps running jobs, capabilities ops
└── project-launch.sh.j2   # --detach starts an exec job
plugins/{ec2,hetzner}/src/*/descriptor.py   # cost_notice
tests/smoke/pty_shell.py   # NEW stdlib PTY driver for the Incus lane (#15)
.github/workflows/smoke-test.yml   # incus job: doctor/list + PTY shell steps
docs/{getting-started,automation,costs}.md  # NEW
```

**Structure Decision**: Single CLI project; new modules follow the existing
cli → providers → core split. The inventory lives in `core/` so a later
workstation launcher can call it without the CLI.

## Key design decisions (details in research.md)

- R1 Streams: `print_warning` → stderr; new `print_hint` (stderr) for post-command
  nudges; `print_info`/`print_success` stay on stdout. Color via
  `_use_color(stream)` = `stream.isatty()` and no `NO_COLOR`.
- R2 JSON boundary: `cli/_json.py`-style helper `json_command` wraps a callback,
  catches `ProviderError`, writes the error document to stdout and the message to
  stderr, exits with the error's code.
- R3 Inventory never uses `sessions list` (it runs the stop rule) and never calls
  `run_pre_connect_hook`. Per host: `capabilities` then `projects list` over
  `get_host_access(host).command_prefix(host, batch=True)` with
  `timeout=per_host_timeout`, run in a thread pool; an overall deadline marks
  late hosts unreachable.
- R4 Doctor host checks reuse `probe_host_tools(host, timeout=)` and
  `get_capabilities`; SSH stderr is classified (host key, auth, timeout, DNS,
  refused) into remedies; all text passes `sanitize()`.
- R5 Jobs reuse `remo-host`'s job machinery, moved into `remo-lib.sh` so
  `project-launch` can start an `exec` job; status gains additive fields
  (`kind`, `project`, `cancelled`); `state` keeps its three values so the frozen
  console's parser is unaffected; the CLI derives `cancelled`/`interrupted`.
- R6 Container cancel: the in-container command records its PID in
  `/tmp/remo-job-<id>.pid`; cancel TERMs that PID through the runtime's `exec`,
  then the host worker's process group, escalating to KILL after 10 s.
- R7 Tab identity: zellij (`ZELLIJ_SESSION_NAME`+`ZELLIJ_PANE_ID`) and screen
  (`STY`+`WINDOW`) are innermost after tmux; WezTerm and kitty values gain
  `WEZTERM_UNIX_SOCKET` / `KITTY_PID` when set.
- R8 Upgrade dry-run never runs Ansible or the pre-connect hook; an unreachable
  host yields `current: unknown`, exit 0.

## Complexity Tracking

None.
