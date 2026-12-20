# Contract: Home's HTTP surface

Origin: `http://127.0.0.1:<port>` only. Every response carries the headers of
research R8. Every request passes the validation order of R8 before reaching
a handler. The route table is closed: any other path → 404, any other method
→ 405 (with `Allow`).

## Routes

| Method | Path | Session | Token | Origin check | Purpose |
|---|---|---|---|---|---|
| GET | `/login?c=CODE` | — | — | — | Redeem a sign-in code → `303 /` with `Set-Cookie`; invalid/used/expired → 401 sign-in page. |
| GET | `/` | required (else 401 sign-in page) | — | — | The page; embeds the token in `<meta name="remo-home-token">`. |
| GET | `/assets/home.js`, `/assets/home.css` | required | — | — | Static assets from package data. |
| GET | `/api/inventory` | required | required | — | Current rows. |
| POST | `/api/refresh` | required | required | required | Start a new discovery (a running one is reused). |
| POST | `/api/launch` | required | required | required | Start or join a launch job. |
| GET | `/api/launch/<id>` | required | required | — | Poll a launch job. |

Refusals before the handler: 421 wrong `Host`; 401 no/invalid session; 403
missing/wrong token or foreign/missing `Origin` or `Sec-Fetch-Site` other than
`same-origin`; 400 malformed body; 413 body over 4 KiB; 415 non-JSON body.
`/api/*` refusals use the error envelope; page routes return a minimal HTML
page with no data.

## Error envelope

```json
{"error": {"kind": "target-changed", "message": "...", "next_step": "Refresh the list."}}
```

`kind` ∈ `unauthenticated`, `forbidden`, `bad-request`, `unknown-target`,
`target-changed`, `consent-required`, `blocked`, `failed`, `not-found`,
`method-not-allowed`. `message` and `next_step` are sanitized (R13).
`consent-required` adds `"cost_notice": "..."`.

## `GET /api/inventory` → 200

```json
{
  "generated_at": "2026-12-20T10:00:00Z",
  "discovering": true,
  "hosts": [
    {"name": "box", "context": "remote", "state": "reachable", "billable": false,
     "observed_at": "2026-12-20T10:00:01Z", "error": null, "next_step": null,
     "forward": "up"}
  ],
  "rows": [ { "...": "HomeRow, data-model.md" } ],
  "unlisted_entries": 0,
  "empty_hint": null
}
```

`forward` ∈ `none`, `starting`, `up`, `restarting`, `disconnected`.
`empty_hint` is set when there are no hosts or no projects (FR-016) and names
`remo local setup`, `remo add NAME HOST` and `remo projects add HOST PATH`.

## `POST /api/refresh` → 202

Body: `{}` (no keys allowed). Response: `{"discovering": true}`.

## `POST /api/launch`

Body (only these keys; unknown keys → 400):

```json
{"target": "t_…", "action": "open", "confirm_start": false}
```

- `action` ∈ `open`, `start-and-open`.
- `confirm_start` bool, default false; meaningful only for `start-and-open` on a stopped billable host.

Responses: `202 {"launch": "l_…"}` (new or joined job) · `404 unknown-target` ·
`409 consent-required` (with `cost_notice`; nothing started) · `409
target-changed`.

## `GET /api/launch/<id>` → 200

```json
{"launch": "l_…", "state": "ready", "stage": "forwarding",
 "address": "http://p0123456789ab.h0123456789.localhost:41234",
 "url": "http://p0123456789ab.h0123456789.localhost:41234/_remo/login?s=…",
 "error": null}
```

`url` appears in exactly one response (the first that reports `ready`) and is
`null` afterwards. `state` ∈ `running`, `ready`, `refused`, `failed`; for
`refused`/`failed`, `error` is the envelope's inner object. Unknown id → 404.

## Forbidden by contract

No route accepts a command, path, URL, host address, port, user or SSH option
(FR-042). No CORS header is ever sent. No response is cacheable.
