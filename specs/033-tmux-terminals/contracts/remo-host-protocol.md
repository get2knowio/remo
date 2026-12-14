# Contract: `remo-host` protocol 1, additive changes, and `host-info`

`ansible/roles/user_setup/templates/remo-host.sh.j2`. `PROTOCOL_VERSION`
stays `1`; every change is additive. Older CLIs and the frozen web console
keep working.

## `remo-host capabilities --json`

    {
      "protocol_version": 1,
      "host_tools_version": "...",
      "projects_root": "...",
      "operations": ["...", "terminals.count", "terminals.list"],
      "zellij": false,
      "tmux": true,
      "docker": true,
      "host_kind": "remote"
    }

`tmux` is true when the host-side tmux (configured hosts: remo's build; local
hosts: the detected one) is ≥ 3.4 and the container tools for the host's
release exist.

## `remo-host sessions list --json`

Each project entry gains `"terminals": N` (integer ≥ 0, or `null` when the
count did not answer within 2 seconds). `zellij_state` is `"active"` when
`terminals` ≥ 1 or `null`, else `"absent"`. For a dev-container project whose
container is not running, `terminals` is `0` and nothing is started. After
counting, the stop rule check (`remo_stop_rule_check`) runs for projects with
`terminals == 0`, an `owner` record and a running container (FR-043).

## `remo-host projects list --json`

Slice 2 adds the same `terminals` field to the project index response. Missing
and shadowed rows carry `null`. Listing the index does not run the stop rule.

## `remo-host sessions lookup`

Shape unchanged; `zellij_state` follows the same mapping (`null` when no
record exists, as today).

## `remo-host sessions attach --project NAME`

Unchanged contract: execs `project-launch --project NAME`, which now attaches
a tmux viewer.

## `remo-host projects delete` / `projects rebuild`

After their existing confirmations, end the project's terminals:
`remo-term`'s server is killed (`kill-server` on the session socket, in the
container through the runtime's `exec`, or on the host). The confirmation
names the open terminal count in slice 2 (FR-092).

## `host-info` (spec 030 record)

    host_kind=remote|local
    menu_command=1
    installed_by=...
    multiplexer=tmux
    terminal_selection=1

Written only when the host is switched. A host whose switch is deferred keeps
its previous file (no `multiplexer` key), which `models/host_info.py` reads
as `zellij`.
`terminal_selection=1` first appears in slice 2. A slice 1 host also reports
`multiplexer=tmux` but does not accept the selection flags.

## CLI reading (`core/ssh.probe_host_tools`)

No new round trip. When the probe finds a configured host with a version
marker and no `multiplexer=tmux`, `remo shell` prints one line, "This host still uses
Zellij: its switch to tmux is pending (live sessions: run `<upgrade
command>` after ending them)", and connects as before (FR-082). Slice 2's
`--new`/`--terminal` require both `multiplexer=tmux` and
`terminal_selection=1`, even with `--no-update-check`. A host missing either
field raises `PreconditionError` with the host's upgrade command. A failed
probe surfaces its transport error.
