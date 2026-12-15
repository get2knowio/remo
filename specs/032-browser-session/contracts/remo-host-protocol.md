# Contract: `remo-host` additions (slice 2, design)

Additive to protocol 1 (spec 033's contract); not built in slice 1.

## `capabilities --json`

`"ide": true` when the `ide` role's `CURRENT` names installed versions of
both artifacts; `operations` gains `ide.open`, `ide.stop`, `ide.logout`.

## `ide open --project NAME --json`

Requires the marker. Through `remo_prepare_runtime` (workspace trust,
spec 035): brings the container up with the FR-031 mounts, starts the door
(`remo-ide-door serve`, then Caddy) when `ping` fails, registers the
project, starts the editor through the launcher when no adopted socket
answers, adopts its socket, mints a login secret, and prints

    {"host_id": "h…", "label": "p…", "door_socket": "/home/…/door.sock",
     "editors": N, "secret": "…"}

The CLI reads it from the pipe; nothing on the host logs or stores the
secret. A second call starts nothing new (SC-008).

## `ide stop`

Stops every editor (by the launcher's process group), the door and the
helper; removes their sockets; runs the stop rule per project (FR-050).
Terminals are untouched.

## `ide logout`

`remo-ide-door logout`: every cookie and pending link of this host is
invalid.
