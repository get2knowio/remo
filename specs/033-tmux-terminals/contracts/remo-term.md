# Contract: `remo-term` (FR-020)

POSIX `sh` script, `container-tools/<release>/remo-term`, rendered from
`ansible/roles/tmux/templates/remo-term.sh.j2`. The only interface to
terminals for every surface. Runs where the tmux server runs: inside the dev
container (invoked by the host as `<runtime> exec --workspace-folder DIR sh
<tools>/remo-term VERB …` with fixed arguments), or on the host for a project
without one. Never sources or evaluates anything from its environment beyond
the variables below.

## Invocation

    remo-term [--project NAME] [--dir DIR] [--tmux PATH] [--mouse on|off] VERB [ARGS]

| Option | Default | Rule |
| --- | --- | --- |
| `--project` | `$REMO_PROJECT` | Required for every verb; `[A-Za-z0-9._-]{1,64}`, else exit 2. |
| `--socket-dir` | `$REMO_TERM_SOCKET_DIR`, else `/tmp/remo-tmux-<uid>` | *(Amended 2026-12-06, slice 1 review.)* The socket folder. The host passes `~/.local/state/remo/tmux` for a project without a dev container (FR-025); inside a container the default applies. Checked like the default (0700, owned, not a link), and replaced by the short `/tmp` folder when a socket path would be too long. |
| `--dir` | `$PWD` | Absolute project/workspace folder; the terminal's start folder; part of `Session.key`. |
| `--tmux` | `<dirname $0>/tmux` | The tmux binary for a **new** server; an existing server is always attached with the path in its `<key>.tmux` record (FR-063). |
| `--mouse` | `on` | Viewer verbs only. |
| `--status` | `off` | *(Added 2026-12-23, T070(c), issue #312.)* Viewer verbs only: `on` sets `@remo_status 1` on the viewer's session, which shows the project status segment of the status row (tmux-config.md). Any other value than `on`/`off` is exit 2. The host passes `--status on` when `~/.config/remo/tmux-status-on` exists. |

*Amendment (2026-12-06, slice 1 review):* `--project` accepts any name remo's
project index accepts (not empty, no control character, no `/`, no leading
`.`, at most 255 characters); the `[A-Za-z0-9._-]{1,64}` rule above would have
locked out projects whose names hold spaces, which the index has always
allowed. Only the session key keeps the safe characters (data-model
`Session.key`); the name itself is only ever an argument or single-quoted,
and the host passes it into a container as the `REMO_PROJECT` variable, never
as script text. tmux expands a start directory (`-c`) as a format, so every
`#` of `--dir` is doubled before it reaches tmux.

*Amendment (2026-12-06, slice 1 review; R6):* viewer sessions keep
`destroy-unattached on` for ordinary detaches and dropped connections, but the
`view --exec` hook turns it off before it detaches its viewer from outside, and
`remo-term` removes that session itself. On tmux 3.4 and 3.5a, a grouped
session that option destroys when its client is detached from outside just
after a window of the group was killed crashes the whole server (every
terminal of the project); reproduced on private sockets, not on tmux 3.8.

## Verbs

| Verb | Effect | stdout | Exit |
| --- | --- | --- | --- |
| `list` | none | one line per terminal: `^[0-9]+( [A-Za-z0-9._-]{0,32})?$` (number, optional name), ascending | 0; 0 with no output when no server |
| `count` | none | one line, digits | 0 |
| `idle` | none | nothing | 0 only when no server or no terminal exists; 1 when any exists; any other status means "keep running" to the caller. *(Amended 2026-12-06:* "no server" is only tmux's "no server running" or a socket that no longer exists; a socket that cannot be reached for any other reason is status 7, and windows held by any session count.) |
| `new [-- CMD…]` | create a terminal (lowest free number) | its number | 0; 5 at the cap of 32 |
| `attach N [--bare]` | attach a new viewer showing terminal N; `--bare` hides the status row (spec 032) | — | 0 on detach; 4 when N does not exist |
| `end N` | kill terminal N everywhere (no prompt; surfaces confirm first using `busy`) | nothing | 0; 4 when N does not exist |
| `name N NAME` | set the name (characters outside the set removed) | nothing | 0; 4 |
| `busy N` | none | nothing | 0 when the foreground program is not the login shell (by the name tmux showed for it when the terminal started, recorded as the pane's `@remo_shell`; else `$SHELL`'s basename); 1 when idle; 4 when N does not exist |
| `busy N --print` (added by spec 032) | none | the foreground program's name, filtered like a terminal name, on one line, only when busy | as `busy N`; 2 for any other second argument |
| `view` | create terminal 1 when none exists, then attach to the most recently shown terminal (FR-070) | — | 0 |
| `view --new` | create a terminal and attach to it (slice 2 surfaces; implemented in slice 1) | — | 0; 5 |
| `view --terminal N\|NAME` | attach to that terminal (slice 2 surfaces; implemented in slice 1) | on failure, the `list` lines on stderr | 0; 4 |
| `view --exec CMD` | new terminal running CMD through `run`; attach; exit with CMD's status when the terminal ends (FR-072) | — | CMD's status; 5 at the cap |
| `status-line` | *(Added 2026-12-23, T070(c).)* none (writes only its cache) | the project status on one line, or nothing: see below | always 0 (2 for an argument) |
| `shell` | internal: the program of a terminal (unset `TMUX`/`TMUX_PANE`, export `REMO_INSTANCE`, `REMO_PROJECT`, `REMO_TERMINAL`, `cd`, exec the login shell) | — | — |
| `run -- CMD` | internal: run CMD with `sh -c`, write its status to the per-launch status file named by `REMO_TERM_STATUS`, exit with it | — | CMD's |

Exit statuses: 0 ok, 1 negative answer (`idle`, `busy`), 2 usage, 3 tmux
missing or too old (< 3.4), 4 no such terminal, 5 cap reached, 6 socket
folder unsafe (wrong owner or mode).

## Rules

- Socket and record paths as `Session.socket` / `Session.tmux_record`
  ([data-model.md](../data-model.md)). Folder created 0700; refused (exit 6)
  when it exists with another owner or group/other permissions.
- Every tmux call is `"$tmux" -u -S "$sock" -f "$tools/tmux.conf" …`; never the
  default socket, never `~/.tmux.conf`. *(Amended 2026-12-22: `-u` added. A
  runtime's exec into a Dev Container passes no locale, and without `-u` tmux
  then draws every non-ASCII character as `_`; found on a Mac with 5.0.0rc7.)*
- Viewers run with `exec`, so a dropped input ends the viewer (FR-026; tmux
  clients exit on EOF/HUP, **Inferred**, validation item 7).
- The host side treats stdout as untrusted: only `list` and `count` output
  are read, each line matched against the patterns above, everything else
  ignored (FR-033). The host never runs, sources or uses as a path anything
  `remo-term` prints.
- `shellcheck -s sh` clean; runs under dash, busybox ash and bash.


### `status-line` (added 2026-12-23, T070(c), issue #312)

Called by tmux, through `#(#{@remo_term_cmd} status-line)` in the status
format, for every viewer whose session has `@remo_status` set, on every status
refresh (`status-interval 1`). tmux shows the last output of such a command and
replaces it with `<'COMMAND' not ready>` when a run has printed nothing for a
second, so the verb never waits:

- It prints the cached text (`<socket folder>/<key>.status-line`: line 1 the
  refresh time in epoch seconds, line 2 the text) and exits. When the cache is
  5 seconds old or more (or missing), it starts a background refresh with its
  standard streams on `/dev/null` and does not wait for it.
- A refresh takes a lock first (`<key>.status-line.lock`, created with a hard
  link so it is atomic; one older than 10 seconds is a refresh that died), so a
  project runs at most one `git` at a time however many viewers ask. It runs
  `git -C DIR -c core.fsmonitor=false --no-optional-locks status
  --porcelain=v2 --branch` with `GIT_OPTIONAL_LOCKS=0`, and kills it after 1
  second (a `sleep` watchdog: there is no `timeout` on macOS or in many
  images). It reports on the project folder (`--dir`), never on a terminal's
  current folder.
- Text: the branch, or `@` and a 7-character commit when detached; `*` when
  anything changed (tracked or untracked); then ` ↑N` and `↓N` against the
  upstream when not zero (`main* ↑2↓1`). The branch is reduced to printable
  ASCII (no control character, so no escape sequence), shortened to 24
  characters (the last one `~`), and every `#` is doubled, so tmux draws it as
  text and a name like `#[range=user|detach]` or `#(cmd)` styles, ranges and
  runs nothing.
- Nothing when `git` is missing, the folder is not a repository or `git`
  fails; when `git` is too slow, the last text marked `?` (or nothing when there
  was none). Nothing, and no cache written, when the socket folder is not
  private (rule above). Never anything on stderr.

### Terminal-selection attachment receipt

For a tab with resume enabled, `view --terminal N_OR_NAME --receipt NONCE`
uses a fresh 32-character lowercase hexadecimal nonce. The selected viewer
queues a one-time receipt scoped to its tmux server after attachment and
successful window selection. Another tab cannot expire it while that server
is alive; if the server itself ends before lookup, confirmation is unavailable.
A separate noninteractive `check-receipt NONCE` consumes it; the
CLI uses the authenticated host control path (or the local host adapter),
not terminal output or the interactive process's exit code, to update the
host and local project's resume route.

One workstation tab key has one interactive connection at a time, including
its receipt check; distinct tabs do not share a lock. A missing selector or
a failed receipt check leaves the former route intact. A complete network
outage can prevent confirmation even when the viewer did attach: the client
makes one bounded, five-second check, then preserves the previous route
rather than guessing. The route records host and project, not a terminal
number. If the local resume lock cannot be created, the connection proceeds
with neither resume write; genuine contention for the same tab is refused.
No keys, endpoints or behavior are added to the web console.
