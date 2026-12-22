# Research: Local remo home launcher (spec 042)

Verified against `main` at `e4ca9a3` on 2026-12-20. Every anchor below was
opened and read; line numbers are as of that commit.

## Shipped seams this feature builds on

| Seam | Where | What it gives Home |
|---|---|---|
| Bounded, concurrent, read-only inventory | `src/remo_cli/core/inventory.py` `collect_inventory()` (l. 259), `default_probe()` (l. 206), cache `inventory-cache.json` (l. 31, `save_cache` l. 150) | Hosts asked concurrently (`MAX_CONCURRENT_PROBES = 64`), per-host timeout, overall deadline `timeout + DEADLINE_SLACK_S`, states `reachable`/`unreachable`/`needs-upgrade`/`not-probed`, freshness `live`/`stale`/`cached`, observation times, billable flag from `descriptor.cost_notice`. Only `capabilities` and `projects list` are asked; never `sessions list` (stop rule) or a pre-connect hook. |
| Registry | `src/remo_cli/core/registry.py` `read_registry(readonly=True)` (l. 871), `canonical_entry()` (l. 252) | The host list; a canonical JSON form of each entry that is already the one equality form used across remo. |
| Host access | `src/remo_cli/core/host_access.py` `get_host_access()` (l. 192), `SshAccess.command_prefix(batch=True)` / `LocalAccess` | Non-interactive (`BatchMode`) transport for remote hosts; `bash -c` for this machine. |
| IDE host verbs | `ansible/roles/user_setup/templates/remo-ide.sh.j2` `cmd_list` (l. 184), `cmd_status` (l. 207), `cmd_open`; `src/remo_cli/providers/ide.py` `status()`, `open_editor()`, `ide_unavailable_reason()`, `_OPEN_REFUSALS` | The launch path of `remo ide`: one host call that makes the container, editor and door ready, returns `host_id`, `label`, `door_socket`/`door_port` and a single-use `secret`; exit statuses 10–17 map to typed refusals. |
| Workstation IDE client | `src/remo_cli/core/ide.py` `Forward` (l. 196), `forward_argv()` (l. 132), `origin()`, `login_url()`, `choose_port()`, `probe_door()` | The `ssh -N -L 127.0.0.1:PORT:/door.sock` forward with `ExitOnForwardFailure`, `BatchMode`, `ControlPath=none`; readiness probe; per-project origin `http://p….h….localhost:PORT`. |
| `remo ide` person-facing flow | `src/remo_cli/cli/ide.py` `_open` (l. 238), `_prepare` (l. 110), `_local_door_port` (l. 303), `_ensure_capable` (l. 36) | The order of checks Home must reproduce without prompting. The non-interactive parts (`_local_door_port`, the refusal decisions in `_prepare`) currently live in `cli/`. |
| Pre-connect hook | `src/remo_cli/core/ssh.py` `run_pre_connect_hook()` (l. 72), `_connection_hook()` (l. 40); `ConnectionSpec` in `core/provider_registry.py` (l. 130) | The provider's "start a stopped instance" step (`ec2`: `auto_start_aws_if_stopped`, `plugins/ec2/src/remo_provider_ec2/provider.py` l. 112). |
| Diagnostics helpers | `src/remo_cli/core/diagnostics.py` `classify_ssh_error()` (l. 446), `sanitize()` (l. 107) | SSH failure → summary + remedy; secret redaction. |
| Host project listing | `ansible/roles/user_setup/templates/remo-host.sh.j2` `cmd_projects_list` (l. 1209); `remo-lib.sh.j2` `remo_project_terminal_infos` (l. 893), `remo_project_terminal_info` (l. 839), `remo_ide_enabled` (l. 636) | Per project: name, path, status, terminal count. The container state (`running`/`stopped`) is already computed per project by `remo_project_terminal_info` but not emitted. |
| Typed errors and `--json` boundary | `src/remo_cli/core/errors.py`; `src/remo_cli/cli/_json.py` `json_command` | `{"error":{kind,message}}` envelope and exit codes. |

**What Home must not touch.** `src/remo_cli/web/` and `frontend/` (frozen
console; CLAUDE.md manual addition; constitution "Web Service" section).
`remo_cli.web` is never imported.

**Related open issues.** #372 (share `remo shell`'s pre-connect steps with
`remo ide`) is relevant: Home needs the same steps *without* the auto-start.
This plan does not close #372; it adds a non-starting entry point next to the
existing one and leaves the shared-helper refactor to #372 (R9).

**Architectural conflicts found:** none. `remo ide` auto-starts a stopped
instance without a prompt (`cli/ide.py` `_open` → `auto_start_host`); Home
does not reuse that step and requires consent instead. That is a stricter
policy for a new surface, not a change to `remo ide`, and needs no owner
decision. Since #379 both surfaces take that decision from one helper,
`core/start_consent.py` (see R9).

## Decisions

### R1 — HTTP server: the standard library, no new dependency

- **Decision**: Home serves HTTP with `http.server.ThreadingHTTPServer`
  bound to `127.0.0.1`, one small static page (HTML, one script, one style
  sheet) shipped as package data under `src/remo_cli/core/home_assets/`.
- **Rationale**: FR-005 (no new installed component) and FR-045 (independent
  of the `web` extra). The constitution's Python section requires every
  runtime dependency to be justified; the stdlib suffices for a loopback,
  single-user, low-rate server. `core/ide.py` and `core/web_adopt.py` already
  use stdlib HTTP.
- **Alternatives**: FastAPI/uvicorn from the `web` extra (rejected: couples
  Home to the frozen console and makes it optional-extra-only); a new
  framework dependency (rejected: unjustified for ~6 routes); serving through
  the host door's Caddy (rejected: Caddy is a host-side, optional component).

### R2 — Constitution IV does not apply to Home's page

- **Decision**: Home's JSON is consumed only by its own static page shipped in
  the same wheel. It is not a FastAPI route nor a `frontend/` consumer, so
  there is no generated artifact; the shape is pinned instead by
  `contracts/home-http.md` and contract tests in `tests/unit/core/test_home_server.py`
  that parse the shipped script for every field it reads.
- **Rationale**: Principle IV scopes generation to "every shape `frontend/`
  consumes" from the FastAPI app. A drift test keeps the page and server in
  step without a generator.
- **Alternatives**: a TypeScript build for the page (rejected: adds a toolchain
  to the CLI wheel).

### R3 — Layering: core mechanics, provider orchestration, CLI wiring

- **Decision**:
  - `core/home_security.py` — sign-in codes, sessions, anti-forgery token,
    `Host`/`Origin`/`Sec-Fetch-Site` checks, log redaction. Pure, stdlib.
  - `core/home_server.py` — the HTTP server, the fixed route table, static
    assets, JSON envelopes; it calls a `HomeBackend` Protocol it is given.
    No provider knowledge, no Click.
  - `core/home_forwards.py` — `ForwardPool`: Home-owned forwards per host,
    restart policy, shutdown summary, built on `core/ide.Forward`.
  - `providers/home.py` — implements `HomeBackend`: inventory rows and target
    table, target re-resolution, launch jobs (through `providers/ide.py` and
    `core/ide.py`), consent-gated start.
  - `cli/home.py` — Click options, port preflight, browser launch, stdin
    "Enter for a new link" loop, signal handling, exit summary.
- **Rationale**: Principle I (`cli → providers → core`, core has no provider
  knowledge). The server lives in core because it is generic mechanics; the
  backend is injected so core never imports providers.
- **Alternatives**: a new top-level `remo_cli/home/` package like `web/`
  (rejected: `web/` is a separately installed service; Home is a CLI command
  with no extra, and the three-layer rule already places each piece).

### R4 — Discovery reuses `collect_inventory`, made incremental

- **Decision**: `collect_inventory()` gains an optional `on_host` callback
  invoked once per host as soon as its result (reachable, unreachable,
  needs-upgrade) is known. Home runs discovery in a background thread and the
  page polls `GET /api/inventory`, which returns the rows known so far and
  `discovering: true` until the run ends. `remo list` is unchanged (no
  callback).
- **Rationale**: FR-013/SC-001 — rows from answering hosts must be actionable
  while slow hosts are being asked. Same bounds, same cache, same states
  (FR-010) and zero new discovery code paths.
- **Alternatives**: one HTTP request per host (rejected: duplicates the
  bounding logic); server-sent events (rejected: polling at 500 ms is enough
  for a single user and keeps the server stateless per request).

### R5 — Container state and IDE opt-in: additive `projects list` fields

- **Decision**: `remo-host projects list --json` adds, per project,
  `"container"` (`running`, `stopped`, `absent`, `none`, `unknown`) and `"ide"`
  (`true` when the project carries the IDE marker, else `false`). Both come
  from values the verb already has (`remo_project_terminal_info`'s state line;
  `remo_ide_enabled` on the project path). `none` is reported for a project
  without a dev container configuration (the terminal-info state is
  `unknown` there today); `absent` when it has one but no container exists (a
  `docker ps -aq` check run only when the state line says `stopped`, under the
  same `remo_timeout 10` bound). No new verb, protocol stays `1`; clients
  treat a missing field as `unknown`.
- **Rationale**: FR-010a; spec 040's "changes inside protocol version 1 are
  additive". Per-project `ide status` calls during discovery would multiply
  SSH round trips by the project count and break SC-001.
- **Alternatives**: a new `projects list --detail` or `home list` verb
  (rejected: a second listing that can drift from the first); calling `ide
  list` in addition (rejected: one more round trip per host and no container
  state).

### R6 — Host-level "stopped": an optional read-only provider state hook

- **Decision**: `ConnectionSpec` gains `state_hook: str | None = None`, a
  dotted path to `(KnownHost) -> str` returning `"running"`, `"stopped"` or
  `"unknown"` and never starting anything. `core/ssh.run_state_hook(host)`
  imports and calls it like the other hooks. Discovery calls it inside the
  same per-host budget and uses its answer only for a host that did not
  answer; `"stopped"` turns the host's state into `stopped`. **Amended
  2026-12-22 (#381):** the query now starts alongside the probe for every host
  whose provider declares it, not after the probe fails, because a stopped
  instance reached by direct SSH makes the probe hang to its full timeout and
  left a sequential query only the deadline slack (see
  `contracts/provider-state-hook.md`). The `ec2` plugin declares it
  (`describe_instances` only), guarded like `cost_notice` so the plugin keeps
  loading on an older core. `PROVIDER_API_VERSION` stays `1` (additive field
  with a default). "Start and open" at host level is offered only when the
  provider declares both `state_hook` and `pre_connect_hook`.
- **Rationale**: FR-010b/FR-014 require stopped vs unreachable without a start.
  The pre-connect hook cannot be used for this (it starts the instance).
  Declared, not special-cased (Principle II).
- **Alternatives**: treat every unreachable host of a provider with a
  pre-connect hook as "maybe stopped" (rejected: misleads on network
  failures); provider SDK calls from core (rejected: Principle I/II).

### R7 — Sign-in: single-use link, session cookie, per-run token

- **Decision**: at start Home creates a 256-bit session key and issues
  sign-in codes (`secrets.token_urlsafe(32)`), each single-use and valid five
  minutes. `GET /login?c=CODE` consumes the code, sets
  `remo_home_<port>=<session id>; HttpOnly; SameSite=Strict; Path=/` (no
  `Domain`, no `Max-Age`: a browser-session cookie) and redirects to `/`.
  The anti-forgery token (256-bit, per run) is required in
  `X-Remo-Home-Token` on every `/api/*` request. It is handed to the browser
  only in the fragment of the sign-in redirect (`303` to `/#t=TOKEN`) and the
  page keeps it in that tab's `sessionStorage`; the page itself carries no
  token (#383, which replaced rendering it into a `<meta>` tag).
  Codes and sessions live only in memory. The link goes to
  `webbrowser.open`; with `--no-open` or no browser it is printed to stderr,
  and Enter on an interactive stdin prints a fresh one.
- **Rationale**: FR-004/FR-004a/FR-033/FR-041; the same shape as spec 032's
  door login (single-use secret → `HttpOnly` `SameSite=Strict` cookie).
  Cookies are not port-scoped, so the cookie name carries the port. For the
  same reason any other server on `127.0.0.1` the person visits receives the
  cookie; with the token in the page it could fetch `/`, read the token and
  call the API. Since #383 no response a cookie can fetch contains the token,
  so a cookie alone authorizes nothing. The cost: each sign-in link signs in
  one tab; a new tab or a page reopened from history needs a fresh link
  (Enter in Home's terminal); a reload keeps working. The server handles at
  most 32 requests at once and answers a connection beyond that `503` from
  the accept loop (#383).
- **Threat model note**: other processes of the same OS user are trusted (they
  can already read `~/.ssh`); other OS users on the workstation can reach
  loopback but hold neither a code, a session nor the token.
- **Alternatives**: a static token in the URL for the session (rejected:
  lands in history); OS-user authentication via a unix socket (rejected:
  browsers cannot speak to unix sockets).

### R8 — Request validation order

- **Decision**: every request is checked in this order, and the first failure
  answers with no body detail beyond a fixed reason: (1) `Host` equals
  `127.0.0.1:<port>` exactly (DNS-rebinding defense) → 421; (2) route and
  method are in the fixed table → 404/405 (launch by GET → 405); (3) session
  cookie valid (except `/login`) → 401; (4) for `/api/*`: `X-Remo-Home-Token`
  matches (constant-time) → 403; (5) for non-GET: `Origin` equals
  `http://127.0.0.1:<port>` exactly, and `Sec-Fetch-Site`, when present, is
  `same-origin` → 403; (6) body is JSON (`Content-Type: application/json`), at
  most 4 KiB, with only the allowed keys → 400. Responses carry
  `Cache-Control: no-store`, `X-Frame-Options: DENY`,
  `Content-Security-Policy: default-src 'none'; script-src 'self'; style-src
  'self'; connect-src 'self'; img-src 'self'; frame-ancestors 'none';
  base-uri 'none'; form-action 'none'`, `Referrer-Policy: no-referrer`,
  `X-Content-Type-Options: nosniff`, `Cross-Origin-Opener-Policy: same-origin`,
  `Cross-Origin-Resource-Policy: same-origin`. No CORS headers are ever sent.
- **Rationale**: FR-040–FR-043. Project origins (`*.localhost:<forward
  port>`) fail (1) and (5), which is "deny access from project pages".
- **Alternatives**: accepting `localhost:<port>` as a second Host (rejected:
  one origin keeps the cookie and Origin checks exact).

### R9 — Launch: shared non-interactive decisions, consent-gated start

- **Decision**:
  - Move `_local_door_port` from `cli/ide.py` to `providers/ide.local_door_port`
    and add `providers/ide.open_blocker(host, status) -> OpenBlocker | None`
    that returns, without prompting, why a project cannot be opened right now
    (`not-enabled`, `runtime-unsupported`, `needs-recreate`) with its CLI next
    step. `cli/ide.py` keeps its prompts and calls the same function to decide
    when to ask; behavior of `remo ide` is unchanged (pinned by existing
    `tests/unit/cli/test_ide_cmd.py`).
  - Home's launch job, in a worker thread: re-resolve the target (R10) →
    if the host is stopped: require consent (billable) and run
    `run_pre_connect_hook` → `ide_unavailable_reason` (refuse with
    `upgrade_command_for(host)` or `remo local setup`; never upgrade) →
    `providers/ide.status` → `open_blocker` (refuse with next step) →
    `open_editor(door=…, mint=True, recreate=False)` (exit 15 → refusal
    `needs-recreate`; exit 5 whose stderr carries the host's workspace-trust
    refusal from `remo_prepare_runtime` → `blocked` naming
    `docs/workspace-trust.md`; any other failure → `failed`) → local: origin on the host's door port; remote:
    `ForwardPool.ensure(host, door_socket, host_id)` → origin + `login_url`.
  - Home never calls `enable`, `recreate`, `_run_tools_upgrade` or
    `auto_start_host`.
  - One start decision (#379): `core/start_consent.start_decision(host,
    confirmed=…)` answers billable (the descriptor's `cost_notice`), startable
    (`state_hook` and `pre_connect_hook`) and consent required (billable and
    not confirmed), and carries the cost notice; `gate_start` raises
    `ConsentRequiredError` with `consent_message(name, how_to_confirm)` and the
    notice. Home passes the page's `confirm_start`; `cli/shell.auto_start_host`
    (used by `remo shell`, `remo ide`, `remo resume`) passes `confirmed=True`,
    because the command names the host, so those commands still start a
    stopped host without a prompt. (Amended 2026-12-21, owner decision: they
    print the cost notice on stderr before such a start, decided by
    `start_consent.notice_before_start`; see
    `contracts/provider-state-hook.md`.) `core/inventory` takes `billable` and
    `startable` from the same helper. It reads descriptors only, so it lives
    in core.
- **Rationale**: FR-021–FR-026; one source of truth for the refusal decisions
  so CLI and Home cannot drift.
- **Alternatives**: calling `cli/ide._open` from Home (rejected: Click layer,
  prompts, foreground forward); full #372 extraction now (rejected: broader
  than this feature; tracked there).

### R10 — Target identifiers and re-resolution

- **Decision**: each row gets `t_<22 url-safe chars>` (128 random bits),
  mapped in memory to `TargetRecord(registry key "type/name", entry
  fingerprint = sha256(canonical_entry(host)), project name, issued_at)`. A
  launch looks the id up (unknown → 404 `unknown-target`), re-reads the
  registry read-only, finds the entry by key and compares fingerprints
  (missing/different → 409 `target-changed`), then `ide status --project` on
  the host (project gone → 409 `target-changed`). The door's `host_id` from
  `open` is recorded per forward; a different `host_id` on a later open
  closes Home's forward to that host and refuses with `target-changed`.
  Identifiers are never reused and die with the process.
- **Rationale**: FR-020/FR-021; acceptance 3 ("a removed or reassigned target
  cannot launch from an old page").
- **Alternatives**: host/project names in the request (rejected: FR-042 and a
  renamed entry could be targeted).

### R11 — Forward ownership and lifetime

- **Decision**: `ForwardPool` keeps at most one `Forward` per registry key,
  each on a loopback port chosen on first use and kept for the process's
  life. A watcher thread polls each forward every second; when one exits, the
  pool restarts it on the same port after 1, 3 and 9 seconds; after the third
  failure the host is `disconnected` and the next `ensure()` tries again.
  `ensure()` on a live forward to the same door socket returns it (repeated
  Open/reload create nothing). Local projects never get a forward. At exit
  the pool closes only its own forwards and returns, per host, the project
  tabs opened through it for the exit summary. Home never runs `ide stop` or
  `logout`, and never touches processes it did not spawn.
- **Rationale**: FR-030–FR-032, clarification 5.
- **Alternatives**: one forward per project (rejected: the door multiplexes
  projects by Host name; one per host is what `remo ide` would create per run
  anyway).

### R12 — Editor login delivery to the new tab

- **Decision**: the page opens `about:blank` synchronously on the click (so
  the popup is allowed), clears `opener`, polls the launch, and when it is
  `ready` sets the new tab's location to the login URL from the response.
  The launch record releases the URL once (the first `GET` that sees `ready`)
  and then forgets the secret; responses are `no-store`. If the popup was
  blocked, the page shows a "Open project tab" button that performs the same
  navigation from a fresh click.
- **Rationale**: FR-023; the secret never reaches logs, disk or the inventory,
  and Home does not need to open the browser itself (the developer may be
  using a non-default browser).
- **Alternatives**: `webbrowser.open` from the server (rejected: opens the
  default browser, which may not be the one signed in to Home).

### R13 — Logging and redaction

- **Decision**: `BaseHTTPRequestHandler.log_message` is overridden: one line
  per request on stderr only with `--verbose`, the path without its query
  string, method and status; never headers or bodies. All error text shown or
  logged passes through `diagnostics.sanitize()` plus a Home-specific
  redaction of `c=`, `s=` query values and the token. Home writes no file
  except through `collect_inventory`'s existing cache (which holds no secrets).
- **Rationale**: FR-033, FR-044; spec 032 FR-012 precedent.

### R14 — Process lifetime and exit

- **Decision**: the server runs in a daemon thread; the main thread waits on
  stdin (Enter → new link) when it is a TTY, otherwise on an event. SIGINT,
  SIGTERM and SIGHUP set the stop event. Shutdown: stop accepting requests,
  cancel pending discovery (abandoned, as `collect_inventory` already does),
  let in-flight launch host calls finish on the host (not waited for beyond 5
  seconds), close the forward pool, print the summary (hosts whose tabs lose
  their connection, and `remo ide HOST -p PROJECT` / `remo home` to reopen),
  exit 0. Startup failures (busy port, unreadable registry) exit through
  `json_command` with the typed error's exit code.
- **Rationale**: FR-003, FR-032, edge cases "Home exits while a launch is in
  progress" and "Ctrl-C, terminal closed, or SIGTERM".

### R15 — Qualification and evidence

- **Decision**: automated tests cover every refusal and skip path offline
  (fake backend, fake host prefixes, fake forwards; a real loopback server in
  tests for the security checks). The CI `wheel-install` job gains a check
  that `core/home_assets/*` is present in the installed wheel and that `remo
  home --help` runs from it. Real-host and real-browser demonstrations are
  owner checks recorded in `specs/042-remo-home/evidence.md` with actual
  results and the platforms not tested; the support matrix gets Preview /
  Unverified rows accordingly.
- **Rationale**: Principle VI, VIII, IX; FR-051.
