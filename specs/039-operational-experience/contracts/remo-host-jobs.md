# remo-host jobs verbs (protocol v1, additive)

Capabilities gain operations `jobs.list`, `jobs.cancel`, `exec.jobs`.

## jobs list --json [--project NAME]

`{"protocol_version":1,"jobs":[{"job_id","kind","project","started_at","state","exit_code","finished_at","cancelled","command"}]}`
— newest first; `state` ∈ running/succeeded/failed (unchanged vocabulary).

## jobs status --job ID --json

Existing payload plus additive `kind`, `project`, `cancelled`, `command`.

## jobs cancel --job ID --json

Exit 3 unknown job; exit 0 with
`{"protocol_version":1,"job_id":…,"cancelled":true,"was_running":bool}`.
Writes `<id>.cancelled`, TERMs the in-container process tree (container jobs)
and the worker's process group, and KILLs whatever of either is still alive
after 10 s. The in-container side waits and escalates on its own, because the
host-side exec client exits as soon as it is signalled while the container's
processes keep running. Cancelling a finished job is a no-op
(`was_running:false`, no marker). A job reports `cancelled: true` when the
marker exists and no exit file predates it, whatever the exit code.

## Liveness

A job is running while it has no exit file and its worker pid is alive. The
meta records the worker's kernel start time (`pid_start`, `/proc/PID/stat`
field 22, empty where `/proc` is missing); where it is known, a live pid with a
different start time is an unrelated process that reused the pid (after a
reboot, say): the job reads as interrupted, is prunable, and is never
signalled.

## Retention

Prune at each job start: finished jobs (exit file present, or worker PID gone)
whose files are older than 7 days. A running job is never pruned.

## project-launch --detach

Starts an `exec` job; prints `Launched detached in P (job: ID, log: PATH)`;
appends one pointer line to `~/.local/state/remo/<P>.log`. The worker PID stays
registered with the stop rule.
