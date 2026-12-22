# Contract: the door (Caddy + `remo-ide-door`)

Implements FR-010 to FR-019 for remote hosts. Files:
`ansible/roles/ide/templates/Caddyfile.j2`,
`ansible/roles/ide/files/remo_ide_door.py`. State folder and records:
[data-model.md](../data-model.md).

## Caddy

- Global: `admin off`, `auto_https off`, `persist_config off`, HTTP/1.1 only.
- One site, `http://`, bound to `{{ ide_door_bind }}`: on a remote host
  `unix/<state>/door.sock|0600` (no TCP listener); on a local host (slice 3)
  `127.0.0.1` with the chosen port.
- Every response: `X-Frame-Options: SAMEORIGIN`,
  `Content-Security-Policy: frame-ancestors 'self'`, `Referrer-Policy:
  no-referrer`, `X-Content-Type-Options: nosniff`; no `Server` header. The
  headers are one snippet imported by the site and by `handle_errors`, so an
  answer Caddy makes itself (502 when the helper or the editor cannot be
  reached) carries them too.
- The client's `X-Remo-Label` header is deleted before anything else.
- `/_remo/auth` → 404 (only Caddy's own `forward_auth` calls it, directly
  on `auth.sock`); `/_remo` and `/_remo/*` → `reverse_proxy
  unix/<state>/auth.sock`.
- Everything else → `forward_auth unix/<state>/auth.sock` with `uri
  /_remo/auth` and `copy_headers X-Remo-Label`; a non-2xx answer is returned
  to the browser as is; a 2xx answer continues to
  `reverse_proxy unix/<state>/upstream/{http.request.header.X-Remo-Label}.sock`.
- No access log (a query string can hold a login secret).

## Helper: HTTP on `auth.sock`

Input: the original method and URI (`X-Forwarded-Method`,
`X-Forwarded-Uri` on `/_remo/auth`; the request's own otherwise) and the
original headers. A URI that starts with `/` is a path and a query, even
when it starts with `//` (never a host). The decision, in order:

| # | Check | Refusal |
| --- | --- | --- |
| 1 | Host is `<label>.<host id>.localhost[:port]` with this door's host id | 403 unknown host |
| 2 | label is registered | 403 unknown project |
| 3 | `Origin`, when present, equals `http://` + Host | 403 foreign origin |
| 4 | a websocket upgrade or a method other than GET/HEAD/OPTIONS carries that exact `Origin` | 403 origin required |
| 5 | `Sec-Fetch-Site` is not `same-site`/`cross-site`, unless the request is a GET/HEAD top-level navigation | 403 cross-origin request |
| 6 | `/_remo/login?s=SECRET` (GET/HEAD): the secret is pending, for this label, within 120 s; it is consumed either way; the marker exists | 403 login link refused / project not enabled; 405 for other methods |
| 7 | a valid cookie for this label | 401 login required |
| 8 | the marker `<dir>/.remo-ide` is a regular file | 403 project not enabled |
| 9 | `/_remo/` or `/_remo`: the index of enabled projects (HTML, names escaped) | — |
| 10 | any other `/_remo/…` except `/_remo/auth` | 404 |
| 11 | `upstream/<label>.sock` is a socket of this uid and not a link | 502 with the reason |
| — | otherwise | 200 with `X-Remo-Label: <label>` |

A good login answers 302 `Location: /`, `Set-Cookie: <cookie>`,
`Cache-Control: no-store`. *(Amended 2026-12-22.)* A secret minted with a
target answers `Location: /?workspace=<path>` or `/?folder=<path>` instead
(code-server's own parameters), the path the host gave at mint time,
percent-encoded whole; nothing in the login request can change it. Every response at 400 or above is logged to
`refused.log` (time, status, method, path without query, reason).

## Helper: `ctl.sock`

One JSON object per line in, one per line out.

| Request | Reply |
| --- | --- |
| `{"op": "ping"}` | `{"ok": true, "host_id": "h…"}` |
| `{"op": "mint", "label": "p…"}`, optionally with `"open": {"kind": "workspace" \| "folder", "path": "/abs"}` | `{"ok": true, "label", "host_id", "secret", "location"}`; `{"ok": false, "error"}` when the label is not registered or the target is not an absolute path without control characters (at most 4096 characters; a workspace ends `.code-workspace`) |
| `{"op": "logout"}` | `{"ok": true}`; every cookie and pending secret is invalid from now on |
| anything else | `{"ok": false, "error": "unknown operation" \| "bad request"}` |

## Helper: command line

    remo-ide-door --state DIR serve
    remo-ide-door --state DIR register --project NAME --dir ABS_PATH   # prints the label
    remo-ide-door --state DIR unregister --project NAME
    remo-ide-door --state DIR adopt --project NAME --socket PATH
    remo-ide-door --state DIR mint --project NAME [--workspace PATH | --folder PATH]
                                                      # prints the ctl reply (with the secret)
    remo-ide-door --state DIR logout | ping | host-id

`auth.sock` answers 404 to `/_remo/auth` without `X-Forwarded-Uri`.
`logout` with no helper running (`door.lock` is free) writes a new cookie
key, which ends every cookie just the same; when a helper runs and does not
answer, `logout` fails (exit 1) and changes nothing, since a key written
behind a running helper would not end the cookies it accepts.

Exit 0 on success, 1 with one `remo-ide-door: …` line on stderr otherwise,
2 for a usage error. `serve` holds an exclusive lock on `door.lock` for its
life and exits 0 at once, without binding, when another helper holds it
(idempotent start). A stale socket file is
replaced only when it is a socket. SIGTERM and SIGINT end `serve` and remove
its two sockets. `mint` writes the secret to stdout only; callers read it
from the pipe and never print or store it (FR-012).

## Guarantees

- No TCP listener on a remote host (FR-010); every socket 0600 in a 0700
  folder of the remo user (FR-011).
- The helper never follows a link: private files are opened with
  `O_NOFOLLOW`, folders and sockets are checked with `lstat`.
- Nothing the helper logs contains a secret, a cookie or a query string.
