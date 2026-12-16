# Contract: the remo terminals extension

Implements FR-040 to FR-047. Source: `ansible/roles/ide/files/remo-terminals/`
(`package.json`, `extension.js`, `sync.js`, `viewer.sh`), packed by
`ansible/roles/ide/files/pack_vsix.py` into `remo-terminals.vsix`
and installed offline with `code-server --install-extension FILE` (FR-047).
Identity: publisher `remo`, name `remo-terminals`.

## Input from the launcher

`REMO_IDE_TERM`: a JSON array of non-empty strings, the argv prefix that
reaches the project's `remo-term`, for example
`["sh", "/opt/remo/3.8-r1/remo-term", "--project", "app", "--dir", "/workspaces/app"]`.
Absent or malformed: the extension does nothing (an editor remo did not
start).

## remo-term calls (spec 033 contract)

| Call | When | Read |
| --- | --- | --- |
| `list` | every second | lines matching `^([0-9]{1,3})( [A-Za-z0-9._-]{0,32})?$`; anything else is ignored |
| `new` | "+", split | one number |
| `attach N --bare` | each tab's viewer, through `viewer.sh` | — |
| `busy N --print` | trash icon | exit status; at most one program name `^[A-Za-z0-9._-]{1,32}$` |
| `busy N` | the same, when `--print` answered 2 (an older remo-term) | exit status |
| `end N` | trash icon, after the answer | exit status |

Every call has a 10 s timeout. Nothing remo-term prints is run or used as a
path.

### `remo-term busy N --print` (amendment to spec 033's remo-term contract)

Additive option. When terminal N's foreground program is not the login
shell: exit 0 and write the program's name, filtered like a terminal name
(`A-Za-z0-9._-`, at most 32), on one line (nothing when the filtered name is
empty). At the shell: exit 1, nothing written. Any other second argument:
exit 2. No such terminal: exit 4.

## Behaviour

| Event | Effect |
| --- | --- |
| open | one transient terminal per live session terminal, ascending, titled `N` or `N NAME`; the panel is shown with the lowest when there is any |
| a terminal appears or ends elsewhere | the panel follows within 2 s (polling 1 s) |
| a name changes elsewhere | that tab is replaced by one with the new title (same session terminal) |
| "+" (default profile `remo terminal`) | `new`, then a tab on that number |
| split | the copied viewer is closed; `new`; the new tab is placed beside the parent (a tab a poll showed for that number meanwhile is closed, so there is one) |
| trash / Kill Terminal | `busy N --print`; idle → `end N`; busy → modal "End terminal N (PROGRAM) everywhere?" with **End terminal**; anything else shows the tab again (once); status 4 → nothing. Until this is decided the panel sync does not show that number again |
| a viewer exits on its own | its number is not shown again for 5 s |
| the window closes or reloads | `viewer.sh` hangs up each of this window's viewers when the window's extension host is gone; no terminal ends |

## `viewer.sh OWNER_PID COMMAND…`

POSIX `sh`. Starts a watcher, then `exec`s COMMAND, so the viewer keeps its
pid. The watcher records OWNER_PID's start time (`/proc/<pid>/stat` field
22, else `ps -o lstart=`), checks every 2 s, and sends SIGHUP to the viewer
when the owner's start time changes or the owner is gone, only while the
viewer is still its parent. It exits when the viewer exits. Exit 2 on a
usage error.

## Settings it expects (written by the launcher, research R8)

`terminal.integrated.defaultProfile.linux: "remo terminal"`, the built-in
profiles set to `null`, `hideOnStartup: "whenEmpty"`, `showExitAlert:
false`, `enablePersistentSessions: false`.
