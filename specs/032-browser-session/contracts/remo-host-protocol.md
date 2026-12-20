# Contract: `remo-host` additions (slice 2, design)

Additive to protocol 1 (spec 033's contract); not built in slice 1.

## `capabilities --json`

`"ide": true` when the `ide` role's `CURRENT` names installed versions of
both artifacts, the door helper and python3 3.8 or later are installed;
`operations` gains `ide.list`, `ide.status`, `ide.enable`, `ide.open`,
`ide.stop`, `ide.logout`. (Slices 2 and 3: `ide.list`, `ide.status` and
`ide.enable` are additive to the first design; `open` ends with a distinct
exit status per refusal: 10 no marker, 11 reference runtime, 12 image
unsupported, 13 uid mismatch, 14 not installed, 15 recreate needed, 16 door in
the other mode, 17 no engine. `--door tcp:PORT` selects the loopback door of a
local host. `forget --project NAME` is internal to `projects delete` and `move retire`
(spec 041) and is never advertised.)

## `ide status --project NAME --json`

Reports what the CLI must know before it changes anything: `enabled`,
`devcontainer`, `runtime`, `runtime_supported`, `container`, `mounted`,
`terminals`, `editor`, `editors`, and `door_port` — the loopback port of the
running door when it runs in `tcp` mode, else `null`. A local-host `open`
reuses that port, because a running door refuses any other (exit 16).

## `ide open --project NAME --json`

Requires the marker. Through `remo_prepare_runtime` (workspace trust,
spec 035): brings the container up with the FR-031 mounts, starts the door
(`remo-ide-door serve`, then Caddy) when `ping` fails, registers the
project, starts the editor through the launcher when no adopted socket
answers, adopts its socket (on a macOS host, whose editor is reached through
the exec bridge: waits until the editor answers HTTP through the bridge, and
fails with status 5, minting nothing, when it crashes or does not answer
within the start limit), mints a login secret, and prints

    {"host_id": "h…", "label": "p…", "door_socket": "/home/…/door.sock",
     "door_port": null, "editors": N, "secret": "…"}

Exactly one of `door_socket` (unix door) and `door_port` (`--door tcp:PORT`)
is non-null. Under `--door tcp:PORT`, a port that something other than this
host's own door already answers on is refused.

The CLI reads it from the pipe; nothing on the host logs or stores the
secret. A second call starts nothing new (SC-008).

## `ide stop`

Stops every editor (by the launcher's process group), the door and the
helper; removes their sockets; runs the stop rule per project (FR-050).
Terminals are untouched. An editor whose launcher was killed with SIGKILL, and
not yet ended by the launcher's watchdog, is ended too, from what the launcher
recorded (#373); the next `open` of its project does the same before it starts
a new editor. `watch --label LABEL --pid PID --start START` is internal (the
launcher's watchdog) and is never advertised.

## `ide logout`

`remo-ide-door logout`: every cookie and pending link of this host is
invalid.
