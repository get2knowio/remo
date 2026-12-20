---

description: "Tasks for spec 042: the local remo home launcher"
---

# Tasks: Local remo home launcher for projects across hosts

**Input**: Design documents from `specs/042-remo-home/`

**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md),
[data-model.md](data-model.md), [contracts/](contracts/), [quickstart.md](quickstart.md)

**Tests**: Required. Constitution VI (every refusal, skip and failure path is
tested; no skip/xfail to hide one) and FR-051 demand test-backed verification;
the security requirements (FR-040–FR-044) are proven against a real loopback
server.

**Labels**: `[P]` parallelizable (different files, no dependency on an
unfinished task); `[USn]` user story; **`[OWNER]`** = run by the owner by hand
on real hosts with a real browser. The implementing agent does not run an
`[OWNER]` task, leaves it unchecked and records it as NOT RUN in
`specs/042-remo-home/evidence.md`.

**Gates after every phase**: `uv run ruff check src tests plugins`,
`uv run mypy`, `uv run pytest tests/unit -q`.

## Phase 1: Setup

- [X] T001 Create the empty modules with module docstrings naming spec 042 and their layer: `src/remo_cli/core/home_security.py`, `src/remo_cli/core/home_server.py`, `src/remo_cli/core/home_forwards.py`, `src/remo_cli/providers/home.py`, `src/remo_cli/cli/home.py`, and the package-data folder `src/remo_cli/core/home_assets/` (with placeholder `index.html`, `home.js`, `home.css`) per plan.md Module map.
- [X] T002 [P] Add the three typed errors of data-model.md "Typed errors" (`UnknownTargetError`, `TargetChangedError`, `ConsentRequiredError` with a `cost_notice` attribute, all `PreconditionError` subclasses) to `src/remo_cli/core/errors.py`, with tests of their `exit_code`, message and attribute in `tests/unit/core/test_errors.py`.

## Phase 2: Foundational (blocks every user story)

**Purpose**: the discovery data Home lists (FR-010, FR-010a, FR-010b, FR-013, FR-014) and the shared IDE decisions Home launches with (FR-022, FR-025).

### Host listing fields (contract [remo-host-projects-list.md](contracts/remo-host-projects-list.md))

- [X] T003 Tests first in `tests/unit/test_project_index.py` (executed `remo-host`, temp HOME, PATH shims for `docker`): `projects list --json` reports `container` = `running`, `stopped`, `absent` (state stopped and `docker ps -aq` empty), `none` (no `.devcontainer/` and no `.devcontainer.json`), `unknown` (engine query fails or times out) and `ide` true/false (marker file present; a symlinked marker reads false); rows with `status` other than `ok` carry neither field; the reply still starts nothing (no `docker start`/`up` in the shim log) and does not run the stop rule.
- [X] T004 Emit the host reply fields `projects[].container` and `projects[].ide` (data-model.md "Host reply"; contracts/remo-host-projects-list.md) in `cmd_projects_list` of `ansible/roles/user_setup/templates/remo-host.sh.j2`, using the state already returned by `remo_project_terminal_infos` and `remo_ide_enabled` from `remo-lib.sh.j2`; the `absent` check runs only for a `stopped` devcontainer project under `remo_timeout 10`.

### Inventory (research R4–R6)

- [X] T005 [P] Add `state_hook: str | None = None` to `ConnectionSpec` in `src/remo_cli/core/provider_registry.py` and `run_state_hook(host) -> str` in `src/remo_cli/core/ssh.py` (returns `running`/`stopped`/`unknown`; any other value, an exception, a missing hook or the `ssh` pseudo-type → `unknown`) per [provider-state-hook.md](contracts/provider-state-hook.md); tests in `tests/unit/core/test_ssh.py` for each of those outcomes and in `tests/unit/core/test_provider_registry.py` for the default.
- [X] T006 Tests first in `tests/unit/core/test_inventory.py`: parsing `container` and `ide` into `InventoryProject.container` / `InventoryProject.ide_enabled` (data-model.md), missing fields → `unknown` / `None`, unknown values → `unknown`; cache round trip of both keys and an old cache without them; `on_host` called exactly once per host in completion order with reachable, unreachable, needs-upgrade and not-asked results, and never for `remo list` callers that pass none; for a host that did not answer: state hook `stopped` → `InventoryHost.state == "stopped"`, hook `running`/`unknown`/raising/absent → stays `unreachable`, hook still running at the deadline → abandoned and `unreachable` within `timeout + DEADLINE_SLACK_S`; `InventoryHost.startable` true only when both `state_hook` and `pre_connect_hook` are declared; the probe still asks only `capabilities` and `projects list` and never calls `run_pre_connect_hook` (spy).
- [X] T007 Implement T006 in `src/remo_cli/core/inventory.py`: data-model.md InventoryProject.container, InventoryProject.ide_enabled, InventoryHost.state (new value `stopped`), InventoryHost.startable, the `on_host` parameter of `collect_inventory`, the bounded state-hook call for non-answering hosts, cache keys; `render_text` shows `stopped` and, per project, the container state when not `unknown`.
- [X] T008 [P] Update `tests/unit/cli/test_inventory_cmd.py` for the additive `remo list --json` fields (`container`, `ide_enabled`, `startable`, state `stopped`) and the text rendering.

### Shared IDE decisions (research R9)

- [X] T009 Tests first in `tests/unit/providers/test_ide.py`: `local_door_port(host, requested, running)` for running/none × requested/none/mismatch (the mismatch raises `PreconditionError` naming `--port` and `--stop`); `open_blocker(host, status)` returns `not-enabled` (next step `remo ide HOST -p PROJECT`), `runtime-unsupported` (next step names `--devcontainer-runtime deacon`), `needs-recreate` (container running/stopped and `mounted is False`; next step `remo ide HOST -p PROJECT`), `no-devcontainer`, and `None` for an openable project.
- [X] T010 Implement `OpenBlocker`, `open_blocker()` and `local_door_port()` in `src/remo_cli/providers/ide.py`, and switch `src/remo_cli/cli/ide.py` (`_prepare`, `_local_door_port`) to call them without changing any prompt, message or exit code; `tests/unit/cli/test_ide_cmd.py` must pass unchanged.

**Checkpoint**: `remo list` behaves as before plus the additive fields; `remo ide` behaves exactly as before.

## Phase 3: User Story 1 — Find a project without remembering its host (P1) 🎯 MVP

**Goal**: `remo home` starts on loopback, signs the browser in, and lists every project across hosts with search, refresh and incremental, read-only discovery.

**Independent test**: spec.md User Story 1 "Independent Test" (offline: fake backend and fake probes; owner: T047).

### Tests for User Story 1

- [X] T011 [P] [US1] Tests in `tests/unit/core/test_home_security.py` for `HomeSession` (data-model.md HomeSession.port, HomeSession.codes, HomeSession.sessions, HomeSession.csrf_token, HomeSession.cookie_name, HomeSession.host_header, HomeSession.origin): a code redeems once; a second redeem, an unknown code and a code older than 300 s (injected clock) fail; at most 8 outstanding codes (oldest dropped); session cookie parsing with other cookies present, a cookie for another port's name, and a tampered id; token comparison is constant-time (`hmac.compare_digest` is used — spy) and rejects empty/missing; codes and tokens are at least 128 bits of `secrets` output.
- [X] T012 [P] [US1] Tests in `tests/unit/providers/test_home.py` for rows (data-model.md HomeRow): one row per (host, project), same-named projects on two hosts give two rows with different `target`s; `context` local/remote; `ide`, `container`, `terminals`, `freshness`, `observed_at` mapped from the inventory; every branch of the action derivation table in data-model.md (stopped+startable, unreachable, not-probed, needs-upgrade on host, IDE needs-upgrade, unsupported, no dev container, disabled, container stopped, absent, running, unknown) with its `reason` and `next_step`; `empty_hint` for no hosts and for hosts with no projects naming `remo local setup`, `remo add NAME HOST`, `remo projects add HOST PATH`; rows from a host that answered are present while another host's probe is still blocked (fake probe with an `Event`), and `discovering` is true until the run ends.
- [X] T013 [P] [US1] Tests in `tests/unit/providers/test_home.py` that Refresh is read-only: a refresh while one runs joins it; ten refreshes call only the inventory probe and never `run_pre_connect_hook`, `providers.ide.open_editor`, `enable`, `stop`, `logout`, `_run_tools_upgrade` or any registry writer (spies) — SC-002.
- [X] T014 [P] [US1] Tests in `tests/unit/cli/test_home_cmd.py`: `--port 0`/`70000` → usage-level `PreconditionError` before any server or discovery starts; a busy `--port` (socket held by the test) → exit 1 naming the port and "omit --port"; no `--port` → OS-chosen free port; stdout's only line is `http://127.0.0.1:PORT/`; the sign-in link goes to the browser opener and not to stdout/stderr by default; `--no-open` and an opener returning False print the link on stderr only; Enter on a TTY stdin prints a fresh link, EOF on a non-TTY stdin does not stop Home; SIGTERM, SIGHUP and KeyboardInterrupt each stop the server and exit 0; an unreadable registry exits 1 with the registry's message; `--timeout` bounds are `remo list`'s; two Home processes started together get distinct ports, cookie names and tokens, create no lock or state file, and a session or token of one is refused by the other (FR-004a).

### Implementation for User Story 1

- [X] T015 [US1] Implement `HomeSession` in `src/remo_cli/core/home_security.py` per research R7 and data-model.md HomeSession.port, HomeSession.origin, HomeSession.host_header, HomeSession.csrf_token, HomeSession.cookie_name, HomeSession.codes, HomeSession.sessions, plus `redact(text)` for `c=`, `s=` query values and the token (on top of `core/diagnostics.sanitize`).
- [X] T016 [US1] Implement the server in `src/remo_cli/core/home_server.py`: `HomeBackend` Protocol (`inventory()`, `refresh()`, `launch(target, action, confirm_start)`, `launch_status(id)`), `ThreadingHTTPServer` bound to `127.0.0.1` only, the closed route table and validation order of research R8 and [home-http.md](contracts/home-http.md), the response headers of R8, the error envelope, `/login` redemption and redirect, static assets read with `importlib.resources` from `core/home_assets`, token injection into `index.html`, `log_message` override per R13, `ProviderError` → envelope mapping (`PreconditionError`→`blocked`, `OperationFailedError`→`failed`, the three new errors → their kinds).
- [X] T017 [US1] Implement discovery and rows in `src/remo_cli/providers/home.py`: a background discovery thread over `collect_inventory(read_registry(readonly=True).hosts, on_host=…)`, the row builder and action derivation of data-model.md HomeRow.target, HomeRow.project, HomeRow.host, HomeRow.context, HomeRow.host_state, HomeRow.billable, HomeRow.ide, HomeRow.container, HomeRow.terminals, HomeRow.freshness, HomeRow.observed_at, HomeRow.action, HomeRow.reason, HomeRow.next_step, the target table of data-model.md TargetRecord (`target`, `registry_key`, `fingerprint` = sha256 of `registry.canonical_entry`, `project`, `issued_at`), `empty_hint`, refresh join semantics.
- [X] T018 [US1] Implement the page in `src/remo_cli/core/home_assets/{index.html,home.js,home.css}`: search over project and host, search matching both project name and host name (FR-012), rows grouped visibly by host with local/remote, IDE, container, terminals, freshness and observation time, host status lines (asking / unreachable with reason / stopped), a Refresh button, the empty state, 500 ms polling while `discovering`; no inline script or style (CSP `script-src 'self'`), no third-party resources, the token read from the `<meta>` and sent as `X-Remo-Home-Token`.
- [X] T019 [US1] Implement `remo home` in `src/remo_cli/cli/home.py` and register it in `src/remo_cli/cli/main.py` per [cli.md](contracts/cli.md) and research R14: port preflight with `core/ide.choose_port` semantics, server thread, `core/ide.open_in_browser`, the stdin loop, signal handling, `json_command` boundary; lazy imports so `remo --help` does not import the server.
- [X] T020 [P] [US1] Contract test in `tests/unit/core/test_home_server.py` that every JSON field `home.js` reads (parsed from the shipped file) exists in the shapes of home-http.md produced by a fake backend, and that `index.html`/`home.js`/`home.css` contain no inline handlers, no `<script>` body and no absolute external URL (research R2).

**Checkpoint**: Home lists, searches and refreshes; nothing can be launched yet.

## Phase 4: User Story 2 — Open the project's IDE with the same terminals (P1)

**Goal**: Open/Start and open a project's existing IDE in its own tab through the `remo ide` launch path, one Home-owned forward per remote host, no duplicates on repeat or reload.

**Independent test**: spec.md User Story 2 "Independent Test" (offline: fake host prefixes and fake forwards; owner: T048).

### Tests for User Story 2

- [X] T021 [P] [US2] Tests in `tests/unit/core/test_home_forwards.py` for `ForwardPool` (data-model.md OwnedForward.registry_key, OwnedForward.port, OwnedForward.door_socket, OwnedForward.host_id, OwnedForward.state, OwnedForward.restarts, OwnedForward.projects) with a fake `Forward` factory and injected clock/sleep: first `ensure` starts one forward on a free loopback port; a second `ensure` for the same host and socket returns it without starting another; a different door socket restarts it on the same port; a different `host_id` closes it and raises `TargetChangedError`; a forward that exits is restarted on the same port after 1, 3 and 9 s; three failures → `disconnected`, and the next `ensure` starts again; `wait_ready` failure surfaces the `forwarding_refusal_hint` message; `close_all()` closes only pool-owned forwards and returns per-host project sets; no method ever spawns anything but `core/ide.forward_argv` argv.
- [X] T022 [P] [US2] Tests in `tests/unit/providers/test_home.py` for launch jobs (data-model.md LaunchJob.id, LaunchJob.target, LaunchJob.action, LaunchJob.state, LaunchJob.stage, LaunchJob.error, LaunchJob.url, LaunchJob.address): remote Open calls `ide_unavailable_reason`, `status`, `open_blocker`, `open_editor(door="unix", mint=True, recreate=False)` in that order, then `ForwardPool.ensure`, and produces `address` = `core/ide.origin(label, host_id, pool port)` and `url` = `login_url`; local Open uses `door="tcp:PORT"` from `local_door_port` and creates no forward; a second Open of the same target while running returns the same job; `url` is returned once and `null` afterwards; final jobs older than 10 minutes are dropped; `open_editor` exit 15 (`NeedsRecreate`) becomes a `refused` job with the `needs-recreate` next step and is never retried with `recreate=True`; container stopped + `start-and-open` proceeds through `open_editor` (which starts it) without any host-level start.
- [X] T023 [P] [US2] Tests in `tests/unit/core/test_home_server.py` (fake backend): `POST /api/launch` → 202 and job id; `GET /api/launch/<id>` running → ready with `url` once; unknown id → 404 envelope; `Cache-Control: no-store` on every launch response.

### Implementation for User Story 2

- [X] T024 [US2] Implement `ForwardPool` in `src/remo_cli/core/home_forwards.py` per research R11 and data-model.md OwnedForward.registry_key, OwnedForward.host_name, OwnedForward.port, OwnedForward.door_socket, OwnedForward.host_id, OwnedForward.state, OwnedForward.restarts, OwnedForward.projects, reusing `core/ide.Forward`, `forward_argv`, `choose_port`, `probe_door`; a watcher thread with the 1/3/9 s restart policy; `snapshot()` for `/api/inventory`'s `forward` field; `close_all()` summary.
- [X] T025 [US2] Implement launch jobs in `src/remo_cli/providers/home.py` per research R9/R12 and data-model.md LaunchJob.id, LaunchJob.target, LaunchJob.action, LaunchJob.state, LaunchJob.stage, LaunchJob.error, LaunchJob.url, LaunchJob.address: a bounded worker pool (4), per-target dedupe, stages, the remote/local paths of T022, typed errors into `error`, the once-only `url` release.
- [X] T026 [US2] Extend `src/remo_cli/core/home_assets/home.js`: Open/Start and open buttons per row `action`; on click open `about:blank` synchronously, null its `opener`, post the launch, poll, then navigate the tab to `url`; a blocked popup shows an "Open project tab" button doing the same from a fresh click; show the job stage and the `address` (never the `url`); repeated clicks while running join the job.

**Checkpoint**: MVP — find and open local and remote projects from one page.

## Phase 5: User Story 3 — Every blocked case gives a safe next step (P2)

**Goal**: target re-resolution, consent-gated start of stopped billable hosts, and refusals that name the CLI step without changing anything.

**Independent test**: spec.md User Story 3 "Independent Test" (offline; owner: T049).

### Tests for User Story 3

- [X] T027 [P] [US3] Tests in `tests/unit/providers/test_home.py` for re-resolution (data-model.md TargetRecord.target, TargetRecord.registry_key, TargetRecord.fingerprint, TargetRecord.project): an identifier never issued → `UnknownTargetError`; registry entry removed → `TargetChangedError`; same name with a changed address/instance id (different fingerprint) → `TargetChangedError`; project no longer reported by `ide status` (moved or removed) → `TargetChangedError`; an identifier from a previous `HomeBackend` instance (simulated restart) → `UnknownTargetError`; none of these reach `open_editor`.
- [X] T028 [P] [US3] Tests in `tests/unit/providers/test_home.py` for refusals with next steps and no side effects (spies on `enable`, `open_editor(recreate=True)`, `_run_tools_upgrade`, `run_pre_connect_hook`, registry writers): IDE not enabled → `remo ide HOST -p PROJECT`; host tools too old (`ide_unavailable_reason`) → `upgrade_command_for(host)`; local host without the IDE → `remo local setup`; runtime unsupported; needs recreate; no dev container; host unreachable with an SSH failure classified by `diagnostics.classify_ssh_error` (unknown host key → `remo shell HOST`, auth failure, timeout) → its remedy; host-side workspace not approved (`ide open` exit 5 whose stderr carries the host's "workspace is untrusted … docs/workspace-trust.md" line) → `blocked` with the workspace-trust step, while any other exit 5 stays `failed`; every message passes `sanitize`.
- [X] T029 [P] [US3] Tests in `tests/unit/providers/test_home.py` for host start: stopped billable host + `start-and-open` without `confirm_start` → `ConsentRequiredError` carrying the descriptor's `cost_notice` and no hook call; with `confirm_start` → `run_pre_connect_hook` once, then the open path with the refreshed host; a non-billable startable host starts on `start-and-open` without `confirm_start`; `open` (not start-and-open) on a stopped host → refused with the start next step; a host whose provider has no `state_hook`/`pre_connect_hook` is never offered start; the declined/refused next step is `remo <type> start <name>` when the descriptor has a `start` `CommandSpec`, else `remo shell <name>` (fixture descriptors, no provider literal in the assertion helpers); the hook raising `PreconditionError` (e.g. instance stopping) → `refused` job.
- [X] T030 [P] [US3] Tests in `tests/unit/core/test_home_server.py`: 409 `consent-required` body carries `cost_notice`; 409 `target-changed`; 404 `unknown-target`; refused/failed job envelopes carry `next_step`; no traceback text in any body when the backend raises an unexpected exception (500 with a fixed message, details only to stderr under `--verbose`, sanitized).

### Implementation for User Story 3

- [X] T031 [US3] Implement re-resolution, the refusal mapping and the consent-gated start in `src/remo_cli/providers/home.py` per research R9/R10 and data-model.md (TargetRecord, the action derivation's next steps), recognizing the host's workspace-trust refusal (exit 5 + untrusted marker) as `blocked` without changing `providers/ide._run` for `remo ide`, using `core/ssh.run_pre_connect_hook`, `core/known_hosts.upgrade_command_for`, `core/diagnostics.classify_ssh_error`; Home never calls `auto_start_host`, `enable`, `_run_tools_upgrade` or `open_editor(recreate=True)`.
- [X] T032 [US3] Extend `src/remo_cli/core/home_assets/home.js`: blocked rows show reason and next-step command (copyable text, never executed); `consent-required` opens an in-page confirmation showing the cost notice with Start/Cancel; Cancel sends nothing and shows the later-start next step; `target-changed`/`unknown-target` prompt a refresh; stale rows show "seen at <time>".
- [X] T033 [P] [US3] Implement `instance_state(host)` (`describe_instances` only; mapping per provider-state-hook.md) in `plugins/ec2/src/remo_provider_ec2/provider.py` and declare `state_hook` in `plugins/ec2/src/remo_provider_ec2/descriptor.py` guarded by `"state_hook" in ConnectionSpec.__dataclass_fields__`; tests in `plugins/ec2/tests/unit/test_state_hook.py` with a stubbed boto3 client for running, pending, stopped, stopping, terminated, missing instance, missing credentials (→ `unknown`), and that `start_instances` is never called; and that the descriptor loads on a `ConnectionSpec` without the field.

## Phase 6: User Story 4 — Home stays local, private and disposable (P2)

**Goal**: prove the security boundary against a real server and the shutdown guarantees.

**Independent test**: spec.md User Story 4 "Independent Test" (offline; owner: T050, T051).

### Tests for User Story 4

- [X] T034 [P] [US4] Integration tests in `tests/integration/test_home_loopback.py` against a real `remo home` server on `127.0.0.1` with a fake backend: the listening socket's address is `127.0.0.1` (never `0.0.0.0`/`::`); each refusal of research R8 in order — wrong `Host` (`localhost:PORT`, `evil.test`, a project origin host) → 421; unknown path → 404; `GET /api/launch` and `PUT` → 405 with `Allow`; no cookie / bad cookie / another port's cookie name → 401; `/api/*` without or with a wrong token → 403; `POST` with no `Origin`, `Origin: http://evil.test`, `Origin: http://p0123456789ab.h0123456789.localhost:41234`, `Origin: null`, or `Sec-Fetch-Site: cross-site` → 403; non-JSON → 415; > 4 KiB → 413; extra keys such as `command`, `path`, `url`, `host`, `port`, `ssh_options` → 400; a forged `t_…` → 404 — and for each, the fake backend records no call (SC-005).
- [X] T035 [P] [US4] Tests in `tests/integration/test_home_loopback.py` for headers on every response class (page, asset, API, error, login redirect): `Content-Security-Policy` exact value, `X-Frame-Options: DENY`, `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Opener-Policy` and `Cross-Origin-Resource-Policy: same-origin`, no `Access-Control-*`; the session cookie is `HttpOnly; SameSite=Strict; Path=/` with no `Domain`/`Max-Age`.
- [X] T036 [P] [US4] Secret-hygiene tests in `tests/unit/cli/test_home_cmd.py` and `tests/unit/providers/test_home.py`: run Home with `--verbose`, sign in, launch (fake host returning a known editor secret), then assert that neither the sign-in code, the session id, the token nor the editor secret appears in captured stdout/stderr, in `inventory-cache.json`, or in any file created under a temp `REMO_HOME`/`HOME`; `/login?c=…` is logged without its query.
- [X] T037 [P] [US4] Shutdown tests in `tests/unit/cli/test_home_cmd.py`: on stop Home calls `ForwardPool.close_all()` once, never `providers.ide.stop`/`logout`, never signals a process it did not spawn (a sibling `ssh` started by the test survives), lets an in-flight launch finish for at most 5 s, and prints the exit summary of cli.md naming each host whose tabs lose their connection with the reopen commands, or the "held no forwards" line; after exit no process spawned by Home is still running (FR-046).
- [X] T038 [P] [US4] Independence tests: `tests/unit/cli/test_home_lazy_import.py` imports `remo_cli.cli.home`, `remo_cli.providers.home` and `remo_cli.core.home_*` with `remo_cli.web`, `fastapi` and `uvicorn` blocked (pattern of `tests/unit/cli/test_connector_lazy_import.py`) and runs `remo home --help`; `tests/unit/cli/test_startup_imports.py` keeps `remo --help` from importing `core.home_server`.

### Implementation for User Story 4

- [X] T039 [US4] Close any gap T034–T038 reveal in `src/remo_cli/core/home_server.py`, `src/remo_cli/core/home_security.py`, `src/remo_cli/core/home_forwards.py` and `src/remo_cli/cli/home.py`; no test may be weakened or skipped to pass.

## Phase 7: User Story 5 — A documented, demonstrated workflow (P3)

**Goal**: docs ship with the code; the wheel carries the assets; real-host and browser runs are recorded.

- [X] T040 [P] [US5] Write `docs/home.md`: what Home is and is not (no editing, terminals, accounts, sync, relays, public listener, background agent); starting (`--port`, `--no-open`, `--timeout`), manual sign-in and fresh links; the list, states and observation times; Refresh is read-only; Open vs Start and open, consent and cost notices; forwards, reload and connection loss; shutdown and what survives it; limitations (`*.localhost`, popup blockers, one forward per host, second Home independent); recovery for each refusal kind of home-http.md with its CLI command; security model (loopback, sign-in, token, Origin/Host, no secrets on disk); every command in it must be real.
- [X] T041 [P] [US5] Update `README.md` (command list and a short Home section linking `docs/home.md`), `docs/provider-plugins.md` (Connection hooks: `state_hook` per provider-state-hook.md, the guarded-assignment pattern), `docs/workspace-trust.md` and `docs/costs.md` (Home asks before starting a billable host; refresh never starts one), and the "IDE network boundary" section of `docs/operator-handbook.md` (Home listens on loopback only and owns at most one forward per host).
- [X] T042 [P] [US5] Add rows to `docs/support-matrix.md` "Optional components": "Home launcher (`remo home`), Linux workstation" **Preview** with evidence `lane:ci#test` + links to `tests/integration/test_home_loopback.py` and `specs/042-remo-home/evidence.md`; "Home launcher, macOS workstation" **Unverified** (NOT RUN — owner check); note in "Versions and compatibility" that `projects list` gained additive fields under protocol 1; `tests/unit/test_docs_support_matrix.py` must pass.
- [X] T043 [P] [US5] Extend the `wheel-install` job in `.github/workflows/ci.yml` to assert `remo_cli/core/home_assets/{index.html,home.js,home.css}` exist in the installed wheel and that `remo home --help` exits 0 from it; keep every existing step.
- [X] T044 [US5] Update the `## Project Structure` tree in `CLAUDE.md` and `AGENTS.md` identically with the new modules and the `home_assets/` folder (one line each, per plan.md Module map) so `tests/unit/test_docs_structure.py` and `tests/unit/test_docs_agents_parity.py` pass.
- [X] T045 [US5] Add the 042 entry at the top of `## Recent Changes` in `CLAUDE.md` and `AGENTS.md` (identical text), keeping only the newest three (042, 032 slices 2–3, 041); the displaced `040-docs-governance` entry is already in `docs/feature-history.md` — confirm it is there verbatim and do not duplicate it; add the 042 entry to `docs/feature-history.md` too.
- [X] T046 [US5] Create `specs/042-remo-home/evidence.md` with the automated results (commands and pass counts from quickstart.md §1–§2) and a table for T047–T052 with Result = NOT RUN, platform, date and who, to be filled by the owner.

## Phase 8: Owner checks (real hosts, real browser)

All `[OWNER]`: not run by the implementing agent; left unchecked and recorded as NOT RUN in `specs/042-remo-home/evidence.md`. Procedures: quickstart.md §4.

- [ ] T047 [OWNER] [US1] O1 — local project, same-named project on an SSH host, unreachable host: search by project and by host name; find and open both reachable projects before the third times out; Refresh ×10 with no lifecycle change or charge (acceptance criterion 1, SC-001, SC-002).
- [ ] T048 [OWNER] [US2] O2 — SSH terminal running a process in a known directory; open the project from Home; same process and directory; Open ×5 and reload ×5 give no duplicate terminals or forwards (acceptance criterion 2, SC-003).
- [ ] T049 [OWNER] [US3] O3 — IDE disabled, outdated host, stale inventory, stopped billable `ec2` host, declined start; a removed and a reassigned target refused from an old page (acceptance criterion 3, SC-004).
- [ ] T050 [OWNER] [US4] O4 — loopback binding (`ss`/`lsof`), unauthenticated, foreign-origin, cross-project, forged-target and GET-launch requests refused with a real browser and `curl`; sanitized output inspected (acceptance criterion 4, SC-005).
- [ ] T051 [OWNER] [US4] O5 — close Home with an SSH terminal, a detached job and a CLI `remo ide` forward running; all survive; exit summary names the disconnected tabs (acceptance criterion 4, SC-006).
- [ ] T052 [OWNER] [US5] O6 — clean installed wheel on a Linux workstation and on a macOS workstation with a local host and an SSH host, following `docs/home.md` alone; record actual results and every untested platform, and move the support-matrix rows' status only on recorded evidence (acceptance criterion 5, SC-007).

## Phase 9: Polish & cross-cutting

- [X] T053 Run `uv run ruff check src tests plugins`, `uv run mypy`, `uv run pytest tests -q` (with the repository's usual markers) and confirm `git diff --stat` shows no change under `frontend/` or `src/remo_cli/web/`; fix failures, including pre-existing ones met on the way.
- [X] T054 Run `tests/unit/test_architecture.py`, `tests/unit/test_architecture_provider_literals.py`, `tests/unit/test_confirm_audit.py` (Home adds no `confirm(` site) and `tests/unit/test_docs_public_hygiene.py`; confirm no provider literal in core, no model identifier and no private planning text in any new file.
- [X] T055 File deferred work as GitHub issues (REST `gh api repos/get2knowio/remo/issues`), never inline TODOs, for anything this slice leaves out (candidates: a `state_hook` for other providers that can start instances; sharing Home's consent gate with `remo ide`'s auto-start, cross-referencing #372), and list them in `specs/042-remo-home/evidence.md`. Filed: #377 (macOS run), #378 (state_hook for other providers), #379 (shared consent gate; see #372). From the review: #381 (direct-SSH stopped EC2 budget), #382 (projects list docker ps budget), #383 (loopback cookie scope; security, owner decision).

- [X] T056 [US4] Deliver the anti-forgery token only at sign-in (#383, owner's choice: tighten and document): `/login` redirects to `/#t=TOKEN`, `/` serves `index.html` with no token, `home.js` keeps the token in the tab's `sessionStorage`, strips it with `history.replaceState` and shows the sign-in guidance when a tab has none; `redact` also hides `t=`; `_Server` caps concurrent handler threads at `MAX_CONCURRENT_REQUESTS` (32) and answers a connection beyond that `503` from the accept loop. Tests in `tests/unit/core/test_home_server.py` (no cookie-only response carries the token, the redirect is never logged, the cap, slots released on refusals and failures, a full server still stops) and `tests/unit/core/test_home_security.py` (a sibling loopback port is same-site but refused; `t=` redaction); `docs/home.md` sign-in and security sections, research R7, contracts/home-http.md, spec FR-041 and edge cases.

## Dependencies & execution order

- Phase 1 → Phase 2 → US1 (Phase 3) → US2 (Phase 4) → US3 (Phase 5) → US4 (Phase 6) → US5 (Phase 7) → Phase 9; Phase 8 is the owner's, after Phase 7.
- Within Phase 2: T003 → T004; T005 → T006 → T007 → T008; T009 → T010. T003/T005/T009 can start together.
- US2 needs US1's server and rows; US3 needs US2's launch jobs; US4's tests can be written alongside US1–US3 but T039 runs after them; US5 docs can be drafted from Phase 3 onward but are finished last.
- Constraint citations: HomeSession fields (T011, T015), HomeRow fields (T012, T017), TargetRecord fields (T017, T027), LaunchJob fields (T022, T025), OwnedForward fields (T021, T024), InventoryProject/InventoryHost fields (T006, T007), host reply fields (T003, T004).

## Parallel examples

- Phase 2: T003 (host script tests), T005 (state hook), T009 (IDE decisions) in parallel.
- US1: T011, T012, T013, T014 in parallel; then T015–T019; T020 after T018.
- US2: T021, T022, T023 in parallel; then T024 → T025 → T026.
- US3: T027–T030 and T033 in parallel; then T031 → T032.
- US4: T034–T038 in parallel; then T039.
- US5: T040–T043 in parallel; then T044 → T045 → T046.

## Implementation strategy

- **MVP**: Phases 1–4 (find and open). Ship nothing before Phase 6 passes: Home is a security boundary.
- **Incremental**: each phase ends green on the gates above; `remo list` and `remo ide` keep their behavior at every checkpoint.
