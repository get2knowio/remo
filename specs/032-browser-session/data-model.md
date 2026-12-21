# Data Model: The Remo Editor in the Browser

Everything lives on the remo host, in the remo user's home. The workstation
stores nothing new (no secret, no cookie: the browser keeps the cookie). The
registry (v2) is unchanged.

## Door state folder

`~/.local/state/remo/ide/door/`, mode 0700, owned by the remo user; the
helper refuses it otherwise (FR-011).

| Entry | Kind | Mode | Written by | Meaning |
| --- | --- | --- | --- | --- |
| `door.sock` | socket | 0600 | Caddy | the door; the only thing the ssh forward reaches |
| `auth.sock` | socket | 0600 | helper | HTTP for Caddy: `forward_auth` and `/_remo/*` |
| `ctl.sock` | socket | 0600 | helper | host scripts: `ping`, `mint`, `logout` |
| `host-id` | file | 0600 | helper, once (created without replacing: of two creators, the first wins) | `h<10 hex>`; the host's part of every origin and of the cookie name |
| `cookie-key` | file | 0600 | helper; replaced by `logout` | 32 random bytes, the HMAC key of every cookie |
| `projects.json` | file | 0600 | `remo-ide-door register` | `{"version": 1, "projects": {LABEL: {"name", "dir"}}}` |
| `upstream/` | folder | 0700 | helper | adopted editor sockets, `LABEL.sock` (R3) |
| `door.lock` | file | 0600 | helper | held (`flock`) while a helper serves, so a second `serve` starts nothing |
| `projects.lock` | file | 0600 | `register`, `unregister` | held (`flock`) around the read-modify-write of `projects.json`, so concurrent registrations are all kept |
| `cookie-key.lock` | file | 0600 | `logout`, helper | held by a `logout` that finds no helper while it writes the new key; a helper starting meanwhile waits on it for that key |
| `refused.log` (`.1`) | file | 0600 | helper | one line per refusal; never a secret, cookie or query |
| `Caddyfile` | file | 0600 | launcher (slice 2) | rendered from `roles/ide/templates/Caddyfile.j2` |

## Project label

`p` + the first 12 lowercase hex digits of SHA-256 of the project name (UTF-8).
Deterministic, so every workstation and every run computes the same one; the
name itself is never a host name or a path component (FR-016).

Validation: `^p[0-9a-f]{12}$`; a `projects.json` entry is ignored unless its
label is the label of its own name and its `dir` is absolute.

## Origin

`http://<label>.<host id>.localhost:<port>`. The port is the workstation's
forwarded port of this `remo ide` run; it is part of the origin, not of the
cookie scope (browsers scope cookies by host name).

## Login secret

| Field | Rule |
| --- | --- |
| secret | `secrets.token_urlsafe(32)`: 256 bits, URL-safe; returned once, on `ctl.sock` only |
| stored | SHA-256 of the secret, in the helper's memory only |
| label | the project it was minted for; refused for any other |
| deadline | mint time + 120 s |

States: *pending* → *used* (removed on its first presentation, accepted or
not) or *expired* (removed after the deadline). At most 64 pending; the
oldest is dropped first. A helper restart forgets every pending secret.

## Door cookie

`remo_ide_<host id>=v1.<label>.<expiry>.<sig>`; `sig` is unpadded base64url
of HMAC-SHA256(cookie key, `v1|<host id>|<label>|<expiry>`). Attributes:
`Path=/; Max-Age=2592000; HttpOnly; SameSite=Strict`, no `Domain` (host only).
Valid while `expiry` is in the future and the key is unchanged; `logout`
changes the key.

## Socket folder and editor-data folder (slice 2)

| Folder | Mode | Mounted at (dev container) | Holds |
| --- | --- | --- | --- |
| `~/.local/state/remo/ide/run/<label>/` | 0700 | `/opt/remo-ide/run` (read-write) | the editor's socket while it starts, before adoption |
| `~/.local/state/remo/ide/data/<label>/` | 0700 | `/opt/remo-ide/data` (read-write) | `user-data/` (with `Machine/settings.json`), `extensions/`, `config/` (`XDG_CONFIG_HOME`) |
| `~/.local/share/remo/ide/code-server/<version>-<arch>/` | 0755 | `/opt/remo-ide/code-server` (read-only) | the pinned code-server |

A project without a dev container uses the same host folders directly.

## Installed artifacts (`ansible/roles/ide`)

| Path | Content |
| --- | --- |
| `~/.local/share/remo/ide/code-server/<version>-<arch>/` | unpacked release; `VERSION` written last |
| `~/.local/share/remo/ide/caddy/<version>-<arch>/caddy` | the binary; `VERSION` written last |
| `~/.local/share/remo/ide/door/remo_ide_door.py` | the helper |
| `~/.local/share/remo/ide/extension/src/`, `pack_vsix.py` | the extension's sources and its packer |
| `~/.local/share/remo/ide/extension/remo-terminals.vsix` | packed on the host by `pack_vsix.py` |
| `~/.local/share/remo/ide/CURRENT` | `<code-server version> <caddy version>`, the versions in use |

## Editor process (slice 2)

One per enabled project with the editor open; inside the container as the
container user (uid = remo user's), or on the host for a plain project. It is
an exec session of the container, so the stop rule keeps the container up
while it runs (FR-050). States: *starting* (socket in the socket folder) →
*serving* (socket adopted) → *stopped* (idle timeout, `--stop`, or exit; the
launcher removes the adopted socket and runs the stop rule). A launcher killed
with SIGKILL is noticed within a second by its watchdog, which does the same
(#373).
