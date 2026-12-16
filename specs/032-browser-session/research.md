# Research: The Remo Editor in the Browser

Spec: [spec.md](spec.md). Every decision below is grounded in the code on
`main` at `bc1c32a` (2026-12-15) and, where marked **Tested**, in a run made
on 2026-12-15 in a throwaway x86_64 Linux container (Ubuntu 24.04, glibc
2.39, Docker 29.9.3, OpenSSH 9.6p1, tmux 3.4, Python 3.12, Node 22,
headless Chromium from Playwright 1.63). The runs used:

| Component | Version | How it was obtained (this environment cannot reach github.com) | Digest of what ran |
| --- | --- | --- | --- |
| code-server | 4.150.0 (Code 1.150.0) | `/usr/lib/code-server` copied out of the Docker Hub image `codercom/code-server:4.150.0` | image `sha256:7d9dc40e24bc3629179e3faf6902b3878b2947897e1c0ffa57e4f9b4fe201ceb` |
| Caddy | v2.11.9 (`h1:bhZtcRKQOq0fuLvEgCdPYvUxXyGn9kzjG4lh2332DTE=`) | `/usr/bin/caddy` copied out of the Docker Hub image `caddy:2.11.9` | image `sha256:ba5419d52b77fc3e52d78418342ed27f009d9d36dbae790d12a5dfbbde1b4ab7` |

These are the upstream release builds that the images package, but **not**
the release tarballs FR-060 pins; the committed SHA-256 values are a separate
task (R9). Nothing below ran on a real remo host, through `deacon exec`,
inside a dev container, on arm64, on macOS, with Podman or in Firefox or
Safari: the editor ran on the test machine itself as a project **without** a
dev container (the case the spec's clarification of 2026-12-15 brings into
scope), with remo's `remo-term` and a real tmux behind it.

## R1. Delivery in slices

**Decision**: three pull requests, like spec 033.

| Slice | Covers | Product change | Merge constraint |
| --- | --- | --- | --- |
| 1 (this run) | The door (Caddy configuration + `remo-ide-door` helper), the terminal-panel extension and its offline package, the pinned-artifact role `ansible/roles/ide` (not included by any play yet), `remo-term busy N --print` | Additive only: one `remo-term` option; nothing new is installed on any host | any time |
| 2 | The committed digests (R9), `remo ide` (FR-001 to FR-007), the launcher, `remo-host ide.*` operations, wiring the role into the configure plays and `remo local setup`, the mounts (FR-031) in the shared `up`, idle and stop (FR-050 to FR-052), docs (FR-080) | The feature | the digests, then the owner's real-host checks (quickstart Part B) |
| 3 | Local hosts (OQ-2): loopback door on Linux and macOS, the macOS published port | Local hosts | slice 2 |

**Rationale**: the door and the extension carry all of the security and the
terminal model, and they can be qualified for real without a remo host. The
role cannot be wired before its digests exist (R9), and the command is
useless without the role. Slice 1 ships nothing a host runs, so it is safe to
merge on its own, and it lets review concentrate on the security code.

**Alternatives**: one pull request (cannot merge: the digests are not
available here, and the owner's real-host trial gates the command); a
remote-only command first (the local and remote paths share the launcher, so
it would be built twice).

## R2. The door: Caddy routes, a remo helper decides

**Decision** (owner decision OQ-3): Caddy listens on the door socket
(`bind unix/<state>/door.sock|0600`, Caddy's own mode suffix), with `admin
off`, `auto_https off`, `persist_config off` and HTTP/1.1 only. Two routes:

- `/_remo/*` is proxied to the helper's `auth.sock` (login link and project
  index, FR-012, FR-017);
- everything else goes through `forward_auth` to `auth.sock` (`/_remo/auth`),
  then to the project's adopted editor socket (R3, R5).

The helper, `remo-ide-door`, is one Python 3.8+ standard-library file
(`ansible/roles/ide/files/remo_ide_door.py`). Remote hosts already need
python3 for Ansible; local hosts run remo itself. It listens on `auth.sock`
(HTTP for Caddy) and `ctl.sock` (one JSON line per request, for the host
scripts: `ping`, `mint`, `logout`), both 0600 in the 0700 state folder it
refuses to use if it is a link, someone else's or open to others (FR-011).

- **Login secret**: `secrets.token_urlsafe(32)` (256 bits), kept only in the
  helper's memory as its SHA-256 with the project label and a deadline of 120
  seconds, removed on first use, refused for another project; at most 64
  pending (FR-012). Returned only on `ctl.sock`.
- **Cookie**: `remo_ide_<host id>=v1.<label>.<expiry>.<HMAC-SHA256>`, host
  only (no `Domain`), `Path=/`, `Max-Age` 30 days, `HttpOnly`,
  `SameSite=Strict` (FR-013). The key is 32 random bytes in `cookie-key`
  (0600); `logout` replaces it, which invalidates every cookie at once.
  Stateless, so nothing per browser is stored.
- **Refusal log**: `refused.log` (0600, `O_NOFOLLOW`), one line per refusal
  with time, status, method, the path without its query and a reason, rotated
  at 1 MiB; the helper never logs requests otherwise, because a query string
  can hold a login secret (FR-019).

**Tested** through real Caddy 2.11.9 and the helper, over the socket and
over a real OpenSSH `-L` forward: 401 without a cookie; 403 for an unknown
Host, a wrong secret and a reused secret; 302 with the cookie for a fresh
secret; 200 through to code-server with the cookie; 403 for a foreign
`Origin`, a POST without `Origin`, a websocket upgrade from another origin and
a `Sec-Fetch-Site: same-site` subresource request; 403 after the marker was
removed; 401 after `logout`. `door.sock`, `auth.sock`, `ctl.sock`,
`cookie-key`, `host-id` and `refused.log` were all 0600 in a 0700 folder.
After review the Caddyfile answers 404 to a browser asking `/_remo/auth`
(even with forged `X-Forwarded-*` headers) and sends `/_remo` to the helper;
both were re-run through the real forward (404, then 401/200 for `/_remo`
without and with the cookie). A second `serve` exits 0 at once (a `flock` on
`door.lock`). The helper and `pack_vsix.py` also ran under CPython 3.8.20.

**Alternatives**: everything in Caddy (it cannot make a link single-use or
`lstat` a socket, the owner's reason for the helper); a purpose-built door
(remo would own the HTTP proxying and the websocket handling too); nginx
(a different configuration per distribution, a separate install on macOS).

## R3. Adopting the editor's socket (FR-019)

**Decision**: the editor listens in its project's socket folder, which the
container can write. Once the socket exists, the launcher runs
`remo-ide-door adopt`, which `lstat`s it (a socket, owned by the remo user,
not a link), **renames** it into the door's host-only `upstream/` folder
(`rename` never follows a link), checks it again there, and only then puts it
at `upstream/<label>.sock`. Caddy connects only to `upstream/<label>.sock`,
and the helper repeats the `lstat` check on every request.

**Rationale**: a check made before Caddy connects to a path inside a folder
the container can write is a race: a hostile container swaps the socket for
a link (to the door's own `ctl.sock`, or the engine's socket) between the
check and the connect, and a page it serves can make the browser send the
request. After adoption the path Caddy uses is in a folder the container
cannot see, so there is nothing left to swap.

**Tested**: code-server kept answering (HTTP 200) through its socket after the
file was renamed into another folder, before and after an editor restart; a
link put in `upstream/` in place of the socket got 502 with "the editor's
socket is a link" in the refusal log; `adopt` refused a link and a regular
file in the socket folder (status 1, nothing moved).

**Consequence**: the container's user must be the remo user's uid (the
helper refuses a socket of another uid, and Caddy could not open a 0600 socket
of another account anyway). Both devcontainer runtimes map the container
user to the host user's uid by default on Linux (`updateRemoteUserUID`);
`remo ide` checks it and refuses otherwise (slice 2). A stale adopted socket
(the editor stopped) gives Caddy's 502; the launcher removes it when the
editor exits (slice 2).

## R4. Per-project origins

**Decision**: `http://p<12 hex of SHA-256(project name)>.<host id>.localhost:<port>/`.
The host id is `h<10 hex>`, drawn by the helper on its first start and kept
in `host-id` (0600), so every workstation sees the same one. The helper
accepts a Host header only of that form, for its own host id and a
registered project, and treats the port as part of the origin: a state
changing request or a websocket upgrade must carry `Origin` equal to
`http://` + Host; any request whose `Origin` differs is refused, and so is a
`Sec-Fetch-Site: same-site|cross-site` request that is not a top-level GET
navigation (projects on one host share a *site*, so `SameSite=Strict` alone
does not keep project A's page from sending project B's cookie on a
subresource request; the cookie is host-only, so it never reaches another
host name).

**Tested** in headless Chromium: `*.localhost` names resolved to the
forwarded loopback port; the cookie was stored for exactly
`p….h….localhost`, `HttpOnly`, `SameSite=Strict`, 30 days. **Not run**:
Firefox and Safari (validation item 6; quickstart B5).

## R5. Choosing the upstream

**Decision**: the helper answers a good `forward_auth` request with
`X-Remo-Label: <label>`; Caddy copies it (`copy_headers`) and proxies to
`unix/<state>/upstream/{http.request.header.X-Remo-Label}.sock`. A client's
own `X-Remo-Label` is deleted first (`request_header -X-Remo-Label`), and the
helper only ever emits a label matching `^p[0-9a-f]{12}$`.

**Tested**: a request carrying `X-Remo-Label: ../ctl` without a cookie got
401 and never reached an upstream.

## R6. The terminal-panel extension

**Decision**: plain JavaScript (no build step, no dependency), three files
(`extension.js`, `sync.js`, `viewer.sh`) plus `package.json`, packed by
`pack_vsix.py` into a deterministic `.vsix` and installed with
`code-server --install-extension <file>` (FR-047). It reads the `remo-term`
argv prefix from `REMO_IDE_TERM` (a JSON array the launcher sets) and:

- polls `remo-term list` every second and keeps one transient terminal per
  live session terminal, in number order, titled `N` or `N NAME` (FR-041,
  FR-043); only lines matching the remo-term contract are read;
- contributes the terminal profile `remo terminal`, set as the default
  profile, whose provider runs `remo-term new` and attaches to the new number
  ("+", FR-042);
- treats a split (which copies its parent's launch options) as a request for
  a new session terminal beside the parent;
- on the trash icon (`TerminalExitReason.User`) asks `remo-term busy N
  --print` and, when busy, asks "End terminal N (PROGRAM) everywhere?" before
  `remo-term end N`; "Cancel" shows the terminal again (FR-044);
- holds a terminal whose viewer just exited for 5 seconds before showing it
  again, so a viewer that cannot attach never becomes a loop of new tabs (the
  runaway the explorations saw with non-transient terminals);
- shows the panel on open when the session has terminals; with none the panel
  stays hidden (`hideOnStartup: "whenEmpty"`).

`remo-term busy N --print` is a new, additive option (contract amendment in
[contracts/editor-extension.md](contracts/editor-extension.md)): the
foreground program's name, filtered like a terminal name, only when busy. An
older `remo-term` answers it with status 2, and the extension then asks
without the name.

**Tested** end to end (browser → OpenSSH forward → Caddy → helper → code-server
→ extension → `remo-term` → tmux 3.4), User Story 2:

| Scenario | Result |
| --- | --- |
| 1: terminals 1 and "2 build" exist; editor opens | tabs `1`, `2 build`; one viewer each |
| 2: "+" | session terminal 3 created in 1.7–1.9 s from the command; tab shown |
| 3: typing | the typed line appeared in that session terminal's tmux pane |
| 6: trash on an idle terminal | ended at once everywhere |
| 7: trash on a busy terminal | "End terminal 5 (sleep) everywhere?"; Cancel kept it (tab back); End terminal ended it |
| 8: ended elsewhere (`remo-term end`) | tab closed in 0.6 s |
| 9: split | a new session terminal, shown split beside its parent |
| 5: ten reloads; three fresh browser profiles | exactly the live terminals each time; viewers equal to terminals after the reloads |
| 10: all windows closed | viewers fell to 0 within 75 s (grace 60 s); terminals unchanged |
| 11: status row | `status off` on every editor viewer |

Not run: the trash *icon* clicked (the command behind it was used), the real
`Ctrl ]` key path in a browser tab, keys in an installed web-app window
(validation item 7), the Claude Code extension (item 10).

## R7. Viewers left by closed windows

**Decision**: every viewer is started through `viewer.sh OWNER_PID …`, which
runs `remo-term attach N --bare` and hangs up its tmux client when the
window's extension host (OWNER_PID, compared with its start time so a reused
pid does not count) is gone. The extension's `deactivate` also disposes its
terminals, but nothing relies on it.

**Tested**: without the watcher, ten reloads left 47 viewers and closing
every window left 50, still present 120 s later: code-server 4.150's pty host
keeps a closed window's terminal processes, and the extension host disappears
without its `deactivate` reaching them (this contradicts the 2026-12-05
exploration's result on 4.146 and zmx). With the watcher: 5 viewers for 5
terminals after ten reloads, and 0 viewers 75 s after the last window
closed, terminals untouched.

## R8. Injected settings

**Decision**: the launcher writes remo's settings into the editor's
`Machine/settings.json` in the per-project editor-data folder on every start
(slice 2), so a person's own `User/settings.json` persists and the project's
files are not read for them (FR-023):

    terminal.integrated.defaultProfile.linux   "remo terminal"
    terminal.integrated.profiles.linux         the built-in profiles set to null
    terminal.integrated.hideOnStartup          "whenEmpty"
    terminal.integrated.showExitAlert          false
    terminal.integrated.enablePersistentSessions false
    chat.disableAIFeatures                     true
    telemetry.telemetryLevel                   "off"
    extensions.autoCheckUpdates / autoUpdate   false
    workbench.enableExperiments                false

code-server also runs with `--auth none --socket … --socket-mode 600
--disable-telemetry --disable-update-check --disable-proxy
--disable-workspace-trust --idle-timeout-seconds 1800
--reconnection-grace-time 60` and `XDG_CONFIG_HOME` pointing into the
editor-data folder (code-server otherwise writes `~/.config/code-server`).

**Tested**: the profile, hidden built-ins and `hideOnStartup` behaved as
intended. **Observed**: with these settings the workbench still tried to
reach a telemetry host and the Open VSX gallery (both refused by this
environment's network); neither is needed by the feature. A project's own
`.vscode/settings.json` can still override workspace-scoped settings; that is
the project's choice and is documented (slice 2).

## R9. Pinned artifacts

**Decision**: `ansible/roles/ide` installs, per host architecture (x86_64,
aarch64), code-server `4.150.0` from
`https://github.com/coder/code-server/releases/download/v<v>/code-server-<v>-linux-<amd64|arm64>.tar.gz`
and Caddy `2.11.9` from
`https://github.com/caddyserver/caddy/releases/download/v<v>/caddy_<v>_linux_<amd64|arm64>.tar.gz`,
each checked with `get_url` `checksum: sha256:<committed>` before it is
unpacked into its own folder
`~/.local/share/remo/ide/{code-server,caddy}/<version>-<arch>/` (FR-060,
FR-061). A missing or placeholder pin fails the play before any download,
naming what is missing; a mismatch fails with both digests (`get_url`'s own
message). Already-installed versions are skipped (idempotent). The role also
installs the helper and the packed extension.

**Status**: the SHA-256 values cannot be computed here: this environment's
network refuses github.com. The pins ship as a fixed placeholder that the
role refuses, and a unit test fails the build if any play includes the role
while a placeholder remains, so slice 2 cannot be merged without real
digests. Filling them is task T040 (issue filed). Upstream publishes its own
checksum files (`caddy_<v>_checksums.txt`, GitHub's per-asset digest); the
value committed must be computed from the downloaded asset and compared with
upstream's, never copied from beside the download.

## R10. Runtime support

**Decision**: the editor folder reaches the container through `up --mount
type=bind,source=…,target=/opt/remo-ide/code-server,readonly`, the way spec
033 adds its tools, which only Deacon accepts. With the reference CLI 0.92.0
`remo ide` refuses with a typed error naming the reason and `--devcontainer-runtime
deacon` (spec reconciliation ruling 3). A per-container copy for the
reference CLI is follow-up work (issue filed).

## R11. Getting the login link to the browser

**Decision** (slice 2): `remo ide` runs one host call, `remo-host ide open
--project NAME --json`, over the same ssh path as every other `remo-host`
call. It makes sure the container, the editor and the door run, registers
and adopts, mints, and prints one JSON object with `host_id`, `label`, the
running editor count and the secret. The CLI reads it from the pipe, builds
`http://<label>.<host id>.localhost:<port>/_remo/login?s=<secret>`, opens the
browser on it and prints the address without `/_remo/login` and the secret.
With `--no-open` it does not mint (spec clarification 2026-12-15).

## R12. The forward

**Decision** (slice 2): `ssh … -N -o ExitOnForwardFailure=yes -L
127.0.0.1:<port>:<door socket>` built by `build_ssh_base_cmd`, so host keys,
identity, `ProxyCommand` (EC2 through SSM) and multiplexing behave as for
`remo shell`. A refused forward (`AllowStreamLocalForwarding no` and
friends) makes ssh exit at once with "remote port forwarding failed"; remo
names the settings. **Tested** locally: OpenSSH 9.6 forwarded a loopback port
to the door socket (401 from the door through it, and the whole browser run
of R6). Not run: a real remote host, EC2 through SSM.

## R13. Idle stop

**Decision**: `--idle-timeout-seconds 1800` (FR-052). **Tested**: code-server
4.150 refuses a value of 60 or less ("must be greater than 60 seconds"); with
61 seconds and no browser connected it logged "Idle timeout of 61 seconds
exceeded" 61 seconds after start and exited within the minute SC-007 allows. The
launcher's own process-group clean-up and the stop rule are slice 2.

## R14. Testing the extension

**Decision**: the pure logic (`sync.js`) has `node --test` tests under
`ansible/roles/ide/files/remo-terminals/test/`, run by a pytest module that
fails, never skips, when `node` is missing (GitHub's Ubuntu and macOS
runners ship Node). The editor-facing part is qualified in a real browser
(quickstart Part A) because jsdom cannot run an editor.
