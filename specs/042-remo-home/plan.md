# Implementation Plan: Local remo home launcher for projects across hosts

**Branch**: `042-remo-home` | **Date**: 2026-12-20 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/042-remo-home/spec.md`

## Summary

`remo home` is a foreground, loopback-only, account-free browser launcher. It
lists every project on every registered host by reusing `remo list`'s bounded,
read-only inventory (made incremental), and opens a chosen project's existing
browser IDE (spec 032) through the same host-side `ide open` call and the same
workstation forward as `remo ide`, one Home-owned forward per remote host. It
adds two additive protocol-1 fields to `remo-host projects list` (container
state, IDE opt-in), one optional read-only provider hook (`state_hook`, so a
stopped instance can be told from an unreachable host), and moves the
non-interactive refusal decisions of `remo ide` from `cli/` into
`providers/ide.py` so the CLI and Home share them. The HTTP server is the
Python standard library; the page is three static files shipped in the wheel.
No new runtime dependency, no registry change, no change to `remo web`.

## Technical Context

**Language/Version**: Python 3.11–3.13 (CLI, core, providers); Bash ≥ 4 host scripts (Jinja2 templates); vanilla JavaScript/HTML/CSS for the page (no build step).

**Primary Dependencies**: existing only — `click`; stdlib `http.server`, `secrets`, `hmac`, `threading`, `webbrowser`, `importlib.resources`. No new runtime dependency (research R1).

**Storage**: none new. In-memory session state; the existing `<REMO_HOME>/inventory-cache.json` (two optional per-project keys, no schema bump).

**Testing**: pytest (unit; executed host scripts with temp HOME and PATH shims as in `tests/unit/test_project_index.py`; a real loopback server in `tests/integration/test_home_loopback.py`), ruff, mypy; CI `wheel-install` job extended.

**Target Platform**: workstation Linux and macOS (WSL2 on Windows, Unverified); hosts as today.

**Project Type**: CLI with a local, single-user HTTP surface.

**Performance Goals**: reachable rows actionable within one host budget (5 s default) + 2 s with any number of unreachable hosts (SC-001); page polling at 500 ms while discovering.

**Constraints**: loopback only; no secret on disk or in logs; no prompts on the terminal; discovery read-only; Home holds at most one forward per remote host.

**Scale/Scope**: one user; tens of hosts (inventory already caps concurrency at 64); hundreds of rows.

## Constitution Check

*GATE: passes before Phase 0; re-checked after Phase 1 (no change).*

| Principle | Status | How |
|---|---|---|
| I Layered architecture | PASS | `cli/home.py` (Click only) → `providers/home.py` (orchestration) → `core/home_{security,server,forwards}.py` (mechanics; backend injected through a Protocol, so core never imports providers). `_local_door_port` moves out of `cli/` into `providers/ide.py` (less business logic in `cli/`). |
| II Providers declared | PASS | Host-level stop detection is a new optional `ConnectionSpec.state_hook` field; core names no provider; the declined-start next step comes from the descriptor's `start` `CommandSpec` when present, else `remo shell HOST` when the descriptor has a `pre_connect_hook`, else no step (a provider that reports state but cannot start, #378). `test_architecture_provider_literals.py` stays green. |
| III Typed errors | PASS | `UnknownTargetError`, `TargetChangedError`, `ConsentRequiredError` in `core/errors.py`; Home's HTTP layer catches `ProviderError` (a non-CLI consumer, like the web service); `remo home` exits through `json_command`. Every message: what, why, next step. |
| IV Generated contracts | N/A (justified) | Applies to FastAPI shapes consumed by `frontend/`. Home's page is shipped in the same wheel and pinned by a contract test that reads the shipped script (research R2). |
| V Ansible defaults | PASS | Template change only in `remo-host.sh.j2` (Bash); no new registered variables. Any role change uses `\| default()`. |
| VI Test every path | PASS | Tasks give each refusal/skip path its own test: every validation step of R8, each blocked action, consent declined/missing, forward restart exhaustion, target changed/unknown, older host fields missing, state hook absent/raising/timeout. |
| VII Idempotent | PASS | Repeated Open/reload create nothing (job dedupe + `ForwardPool.ensure`); Refresh re-runs a read-only probe; no registry writes; `ide open` is already idempotent on the host. |
| VIII Docs reflect reality | PASS | New `docs/home.md`; README, `docs/support-matrix.md` rows, `docs/provider-plugins.md` (`state_hook`), CLAUDE.md/AGENTS.md Project Structure and Recent Changes (oldest entry moved to `docs/feature-history.md`) in the same change. |
| IX Releases | PASS | No packaging change beyond package data under `src/remo_cli/`, which hatch already includes; the CI `wheel-install` job asserts the assets are in the installed wheel (Tier 1/2 evidence). |
| Web service section ("every non-web command MUST work without it") | PASS | Home never imports `remo_cli.web` (asserted by a test like `test_connector_lazy_import.py`). |

## Module map

```text
src/remo_cli/
├── cli/
│   ├── home.py              # NEW  remo home [--port] [--no-open] [--timeout] [--verbose]: port preflight, server start, browser, stdin Enter loop, signals, exit summary
│   ├── ide.py               # EDIT uses providers/ide.local_door_port + open_blocker (behavior unchanged)
│   └── main.py              # EDIT register `home`
├── providers/
│   ├── home.py              # NEW  HomeBackend impl: rows + target table, discovery thread, launch jobs, consent-gated start, refusal → next step
│   └── ide.py               # EDIT + local_door_port(), open_blocker(), OpenBlocker
├── core/
│   ├── home_security.py     # NEW  HomeSession: codes, sessions, token, Host/Origin/Sec-Fetch-Site checks, redaction
│   ├── home_server.py       # NEW  ThreadingHTTPServer on 127.0.0.1, closed route table, headers, envelopes, HomeBackend Protocol
│   ├── home_forwards.py     # NEW  ForwardPool / OwnedForward on top of core/ide.Forward; restart 1/3/9 s; summary
│   ├── home_assets/         # NEW  index.html, home.js, home.css (package data)
│   ├── inventory.py         # EDIT on_host callback; container/ide_enabled per project; host state `stopped` via state hook; `startable`
│   ├── start_consent.py     # NEW (#379) one start decision: billable, startable, consent required, cost notice; shared with `remo shell`/`remo ide` auto-start
│   ├── provider_registry.py # EDIT ConnectionSpec.state_hook
│   ├── ssh.py               # EDIT run_state_hook()
│   └── errors.py            # EDIT UnknownTargetError, TargetChangedError, ConsentRequiredError
ansible/roles/user_setup/templates/
└── remo-host.sh.j2          # EDIT cmd_projects_list emits `container`, `ide`
plugins/ec2/src/remo_provider_ec2/
├── descriptor.py            # EDIT state_hook (guarded by ConnectionSpec field presence)
└── provider.py              # EDIT instance_state() — describe_instances only
docs/home.md                 # NEW
```

Request flow (Open on a remote project):

```text
page click ─POST /api/launch {target, action}─▶ core/home_server (R8 checks)
  └▶ providers/home.launch(): target → registry re-read + fingerprint
       → [stopped host: ConsentRequired | run_pre_connect_hook]
       → providers/ide.ide_unavailable_reason → status → open_blocker
       → providers/ide.open_editor(door="unix", mint=True, recreate=False)
       → core/home_forwards.ensure(host, door_socket, host_id) → port
       → core/ide.origin + login_url  ─▶ job ready
page polls GET /api/launch/<id> ─▶ url (once) ─▶ pre-opened tab navigates
```

## Project Structure

### Documentation (this feature)

```text
specs/042-remo-home/
├── spec.md
├── plan.md              # this file
├── research.md          # R1–R15
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── cli.md
│   ├── home-http.md
│   ├── remo-host-projects-list.md
│   └── provider-state-hook.md
├── checklists/requirements.md
├── evidence.md          # created by the owner-check tasks
└── tasks.md             # /speckit-tasks
```

### Source Code (repository root)

```text
src/remo_cli/{cli,providers,core}/   # see Module map
ansible/roles/user_setup/templates/remo-host.sh.j2
plugins/ec2/src/remo_provider_ec2/{descriptor,provider}.py
tests/unit/core/test_home_security.py
tests/unit/core/test_home_server.py
tests/unit/core/test_home_forwards.py
tests/unit/core/test_inventory.py          # extended
tests/unit/core/test_ssh.py                # extended (state hook)
tests/unit/providers/test_home.py
tests/unit/providers/test_ide.py           # extended
tests/unit/cli/test_home_cmd.py
tests/unit/cli/test_ide_cmd.py             # unchanged behavior pinned
tests/unit/test_project_index.py           # extended (new fields, executed script)
tests/integration/test_home_loopback.py
plugins/ec2/tests/unit/test_state_hook.py
docs/home.md, docs/support-matrix.md, docs/provider-plugins.md, README.md, CLAUDE.md, AGENTS.md, docs/feature-history.md
```

**Structure Decision**: the existing three-layer `src/remo_cli` package; no
new top-level package (research R3).

## Delivery

One slice. Suggested order: P1 discovery (host fields, inventory callback,
rows, server security, CLI start) → P1 open (shared IDE decisions, forward
pool, launch jobs, page) → P2 refusals and consent → P2 security hardening
tests → P3 docs, matrix and owner evidence.

## Risks

| Risk | Mitigation |
|---|---|
| Popup blockers stop the project tab | Pre-open `about:blank` on the click; fallback button (R12). |
| `*.localhost` not resolving in a browser | Same requirement as spec 032; the error page names it; documented. |
| Cookie shared across loopback ports | Port in the cookie name; token required on every API call (R7). |
| A slow `ide open` (container build, up to 30 min) blocks a worker | Launch jobs in a bounded pool (4); dedupe per target; the page shows the stage. |
| `ec2` state query needs credentials | Failure or missing credentials → `unknown` → host shown unreachable; never a prompt. |

## Complexity Tracking

No constitution violations. Principle IV is not applicable (see Constitution Check).
