# CLI Contract

## Streams and exit codes (all commands)

| Stream | Carries |
|---|---|
| stdout | the command's result: human text, or exactly one JSON document with `--json` |
| stderr | errors, warnings, post-command hints, progress, cost notices |

| Exit | Meaning |
|---|---|
| 0 | success (doctor: no failed check) |
| 1 | failure (doctor: at least one failed check) |
| 2 | usage error (Click) |
| 3 | declined or aborted (including end-of-input at a confirmation) |

Color: only when the stream is a terminal and `NO_COLOR` is unset.

## remo doctor [NAME...] [--all] [--json] [--timeout SECONDS]

Workstation checks always; host checks for each NAME, or every registered host
with `--all`. Default timeout 10 s per host. Read-only.

## remo list [--json] [--offline] [--timeout SECONDS]

Every registered host; projects per reachable host; default timeout 5 s per
host; `--offline` makes no connection.

## remo jobs

- `remo jobs list HOST [-p PROJECT] [--json]`
- `remo jobs show HOST JOB_ID [--json]`
- `remo jobs cancel HOST JOB_ID [--yes]` — confirmation; end-of-input declines (exit 3).

A host without job support: exit 1 with the upgrade command.

## Upgrade preview

- `remo configure NAME --dry-run [--json] [--only T] [--skip T]`
- `remo <provider> upgrade NAME --dry-run [--json] [--only T] [--skip T]`

Prints the plan; runs nothing; exit 0 even when the host is unreachable.

## remo shell … --detach --exec CMD

Unchanged flags. On a host with job support prints
`Launched detached in PROJECT (job: ID, log: PATH)` on stdout, and remo adds
`Follow it with: remo jobs list HOST -p PROJECT` on stderr.

## Completion

`remo shell NAME`, `remo projects list|add|remove HOST`, `remo jobs * HOST`,
`remo doctor NAME`: registered host names. `-p/--project` on `remo shell` and
`remo jobs list`: project names from the inventory cache (no network).

## Provider create

When the provider declares `cost_notice`, `remo <provider> create` writes it to
stderr before provisioning. No prompt is added.
