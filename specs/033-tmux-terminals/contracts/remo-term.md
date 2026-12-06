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
| `--dir` | `$PWD` | Absolute project/workspace folder; the terminal's start folder; part of `Session.key`. |
| `--tmux` | `<dirname $0>/tmux` | The tmux binary for a **new** server; an existing server is always attached with the path in its `<key>.tmux` record (FR-063). |
| `--mouse` | `on` | Viewer verbs only. |

## Verbs

| Verb | Effect | stdout | Exit |
| --- | --- | --- | --- |
| `list` | none | one line per terminal: `^[0-9]+( [A-Za-z0-9._-]{0,32})?$` (number, optional name), ascending | 0; 0 with no output when no server |
| `count` | none | one line, digits | 0 |
| `idle` | none | nothing | 0 only when no server or no terminal exists; 1 when any exists; any other status means "keep running" to the caller |
| `new [-- CMD…]` | create a terminal (lowest free number) | its number | 0; 5 at the cap of 32 |
| `attach N [--bare]` | attach a new viewer showing terminal N; `--bare` hides the status row (spec 032) | — | 0 on detach; 4 when N does not exist |
| `end N` | kill terminal N everywhere (no prompt; surfaces confirm first using `busy`) | nothing | 0; 4 when N does not exist |
| `name N NAME` | set the name (characters outside the set removed) | nothing | 0; 4 |
| `busy N` | none | nothing | 0 when the foreground program is not the login shell; 1 when idle; 4 when N does not exist |
| `view` | create terminal 1 when none exists, then attach to the most recently shown terminal (FR-070) | — | 0 |
| `view --new` | create a terminal and attach to it (slice 2 surfaces; implemented in slice 1) | — | 0; 5 |
| `view --terminal N\|NAME` | attach to that terminal (slice 2 surfaces; implemented in slice 1) | on failure, the `list` lines on stderr | 0; 4 |
| `view --exec CMD` | new terminal running CMD through `run`; attach; exit with CMD's status when the terminal ends (FR-072) | — | CMD's status; 5 at the cap |
| `shell` | internal: the program of a terminal (unset `TMUX`/`TMUX_PANE`, export `REMO_INSTANCE`, `REMO_PROJECT`, `REMO_TERMINAL`, `cd`, exec the login shell) | — | — |
| `run -- CMD` | internal: run CMD with `sh -c`, write its status to the per-launch status file named by `REMO_TERM_STATUS`, exit with it | — | CMD's |

Exit statuses: 0 ok, 1 negative answer (`idle`, `busy`), 2 usage, 3 tmux
missing or too old (< 3.4), 4 no such terminal, 5 cap reached, 6 socket
folder unsafe (wrong owner or mode).

## Rules

- Socket and record paths as `Session.socket` / `Session.tmux_record`
  ([data-model.md](../data-model.md)). Folder created 0700; refused (exit 6)
  when it exists with another owner or group/other permissions.
- Every tmux call is `"$tmux" -S "$sock" -f "$tools/tmux.conf" …`; never the
  default socket, never `~/.tmux.conf`.
- Viewers run with `exec`, so a dropped input ends the viewer (FR-026; tmux
  clients exit on EOF/HUP, **Inferred**, validation item 7).
- The host side treats stdout as untrusted: only `list` and `count` output
  are read, each line matched against the patterns above, everything else
  ignored (FR-033). The host never runs, sources or uses as a path anything
  `remo-term` prints.
- `shellcheck -s sh` clean; runs under dash, busybox ash and bash.
