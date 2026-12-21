# Data Model: Local remo home launcher (spec 042)

Everything here lives in the memory of one `remo home` process (FR-033),
except the inventory observation cache, which is the existing
`<REMO_HOME>/inventory-cache.json` of spec 039 (no schema change; it gains two
optional per-project keys that older readers ignore). No registry schema
change.

## HomeSession (`core/home_security.py`)

| Field | Type | Rules |
|---|---|---|
| `port` | int | 1–65535; the bound loopback port. |
| `origin` | str | Exactly `http://127.0.0.1:<port>`. |
| `host_header` | str | Exactly `127.0.0.1:<port>`. |
| `csrf_token` | str | 256-bit `secrets.token_urlsafe`; one per run; compared with `hmac.compare_digest`. Sent only in the sign-in redirect's fragment, never in a page or other response (#383). |
| `cookie_name` | str | `remo_home_<port>`. |
| `codes` | dict[str, float] | Sign-in code → expiry (monotonic). Issued codes valid ≤ 300 s; removed on first use or expiry. At most 8 outstanding (oldest dropped). |
| `sessions` | set[str] | Session ids (256-bit) created by a successful sign-in; valid until exit. |

Transitions: `issue_code()` → code; `redeem(code)` → session id or `None`
(unknown, used, expired); `check_session(cookie_header)` → bool.

## InventoryProject (extended, `core/inventory.py`)

Existing: `name`, `host`, `terminals`, `freshness` (`live`/`stale`/`cached`), `observed_at`.

| New field | Type | Values |
|---|---|---|
| `container` | str | `running`, `stopped`, `absent`, `none`, `unknown` (missing in the host reply → `unknown`). |
| `ide_enabled` | bool \| None | The project carries the IDE marker; `None` when the host did not report it. |

## InventoryHost (extended)

Existing states: `reachable`, `unreachable`, `needs-upgrade`, `not-probed`. New
state `stopped` — only when the host did not answer and its provider's
`state_hook` returned `"stopped"` (R6). New field `startable: bool` — the
provider declares both `state_hook` and `pre_connect_hook`. Existing
`billable` is unchanged.

## HomeRow (`providers/home.py`, serialized to the page)

| Field | Type | Source |
|---|---|---|
| `target` | str | Target identifier (`t_` + 22 url-safe chars). |
| `project` | str | `InventoryProject.name`. |
| `host` | str | Registry name. |
| `context` | `local` \| `remote` | `InventoryHost.transport == "local"`. |
| `host_state` | str | `InventoryHost.state`. |
| `billable` | bool | `InventoryHost.billable`. |
| `ide` | str | `enabled`, `disabled` (marker absent), `unsupported` (host has no IDE capability or project has no dev container), `needs-upgrade`, `unknown`. |
| `container` | str | `InventoryProject.container`. |
| `terminals` | int \| null | `InventoryProject.terminals`. |
| `freshness` | str | `live`, `stale` (Home never runs discovery offline, so `cached` does not occur). |
| `observed_at` | str \| null | ISO-8601 UTC; present whenever `freshness != live`. |
| `action` | str | `open`, `start-and-open`, `blocked`. |
| `reason` | str \| null | Why the action is blocked (plain words). |
| `next_step` | str \| null | The CLI command that unblocks it. |

Action derivation (in order):

1. `host_state == stopped` and `startable` → `start-and-open`.
2. `host_state in (unreachable, not-probed)` → `blocked`, reason from the
   host's error, next step `remo doctor HOST`.
3. `host_state == needs-upgrade` or `ide == needs-upgrade` → `blocked`, next
   step `upgrade_command_for(host)` (local host: `remo local setup`).
4. `ide == unsupported` → `blocked`, reason "no dev container" or "IDE not
   installed", next step accordingly.
5. `ide == disabled` → `blocked`, next step `remo ide HOST -p PROJECT`.
6. `container in (stopped, absent)` → `start-and-open`.
7. otherwise (`running`, `unknown`) → `open`. Unknown fields never block; the
   launch re-check is authoritative.

## TargetRecord (`providers/home.py`)

| Field | Type | Rules |
|---|---|---|
| `target` | str | Key; never reused within the process. |
| `registry_key` | str | `"<type>/<name>"` (`inventory.cache_key`). |
| `fingerprint` | str | `sha256(canonical_entry(host))` hex at issue time. |
| `project` | str | Project name at issue time. |
| `issued_at` | float | Monotonic. |

Validation at launch: unknown target → `unknown-target` (404); registry entry
missing or fingerprint differs → `target-changed` (409); project not listed by
`ide status` on the host → `target-changed` (409).

## LaunchJob (`providers/home.py`)

| Field | Type | Rules |
|---|---|---|
| `id` | str | `l_` + 22 url-safe chars. |
| `target` | str | One running job per target; a second Open returns the same job. |
| `action` | `open` \| `start-and-open` | From the request. |
| `state` | str | `running` → `ready` \| `refused` \| `failed`. |
| `stage` | str | `resolving`, `starting-host`, `checking`, `opening`, `forwarding`. |
| `error` | `{kind, message, next_step}` \| null | Typed refusal/failure (FR-026). |
| `url` | str \| null | Login URL; released once to the first poll that sees `ready`, then cleared. |
| `address` | str \| null | The project origin without the secret (kept for display). |

Jobs older than 10 minutes in a final state are dropped.

## OwnedForward (`core/home_forwards.py`)

| Field | Type | Rules |
|---|---|---|
| `registry_key` | str | One per remote host. |
| `host_name` | str | For the exit summary. |
| `port` | int | Chosen on first use, kept for the process. |
| `door_socket` | str | From `open`; a different socket restarts the forward. |
| `host_id` | str | From `open`; a different id refuses (`target-changed`) and closes the forward. |
| `state` | str | `starting`, `up`, `restarting`, `disconnected`, `closed`. |
| `restarts` | int | Attempts since the last `up`; max 3 (delays 1, 3, 9 s). |
| `projects` | set[str] | Projects opened through it (exit summary). |

Transitions: `starting → up` (door probe answers) · `up → restarting` (ssh
exited) · `restarting → up` | `restarting → disconnected` (3 failures) ·
`disconnected → starting` (next `ensure`) · any → `closed` (shutdown).

## Typed errors (`core/errors.py`)

| Class | Base | `kind` on the wire | When |
|---|---|---|---|
| `UnknownTargetError` | `PreconditionError` | `unknown-target` | Identifier not issued by this process. |
| `TargetChangedError` | `PreconditionError` | `target-changed` | Registry entry gone/changed, project gone, door host id changed. |
| `ConsentRequiredError` | `PreconditionError` | `consent-required` | Start of a stopped billable host without `confirm_start`. Carries `cost_notice`. Raised by `core/start_consent.gate_start`, the decision `remo shell`/`remo ide` auto-start share (#379). |

Existing classes map as: `PreconditionError` → `blocked`; `OperationFailedError`
→ `failed`; `UserAbortedError` → not raised by Home.

## Host reply: `remo-host projects list --json` (additive)

```json
{"protocol_version":1,"projects":[
  {"name":"api","path":"/home/remo/projects/api","source":"index","status":"ok",
   "terminals":2,"container":"running","ide":true}]}
```

`container` and `ide` are omitted for rows whose `status` is not `ok`.
