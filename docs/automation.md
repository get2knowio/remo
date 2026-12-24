# Scripting and automation

remo is safe to call from scripts, CI and other tools. This page is the
contract: which stream carries what, what JSON looks like, what exit codes
mean, and how remo behaves when nobody is there to answer.

## Streams

| Stream | Carries |
|---|---|
| stdout | the command's result: human text, or exactly one JSON document with `--json` |
| stderr | errors, warnings, progress, post-command hints (update available, stale completion), cost notices |

So `remo list --json > hosts.json` always yields valid JSON, and
`remo jobs list box 2>/dev/null` shows only the table.

> **Changed in this release (#220):** warnings and the update/completion hints
> used to go to stdout. They now go to stderr. A script that captured a warning
> from stdout should read stderr instead.

### Color

remo colors a stream only when it is a terminal and `NO_COLOR` is not set
([no-color.org](https://no-color.org)). Piped or redirected output never
contains escape sequences.

## JSON output

Commands with `--json`: `remo list`, `remo doctor`, `remo jobs list`,
`remo jobs show`, `remo projects move`, `remo projects backups list`,
`remo local check`, `remo local setup`, `remo connector expose`,
`remo connector unexpose`, and `--dry-run` on `remo configure`
and every provider's `upgrade`.

Every document is one object with `"schema": 1` at the top. Fields are only
ever added within a schema version; a removal or change of meaning raises it.

On failure — any failure, including an unreadable host registry or a usage
error the command detects itself (`--json` without `--dry-run`, exit 2) — the
document is an error, the human message is also written to stderr, and the
exit code is nonzero. Errors Click raises while parsing the command line (an
unknown option) happen before the command runs and print no document.

```json
{"schema": 1, "error": {"kind": "PreconditionError", "message": "No host named 'nope' is registered. List them with: remo shell"}}
```

| Command | Document |
|---|---|
| `remo list --json` | `{"schema", "generated_at", "unlisted_entries", "hosts": [{"name", "type", "transport", "state", "billable", "observed_at", "host_tools_version", "ide", "error", "remedy", "projects": [{"host", "name", "terminals", "freshness", "observed_at"}]}]}` |
| `remo doctor --json` | `{"schema", "remo_version", "summary": {"ok", "warn", "fail", "skip"}, "checks": [{"id", "scope", "status", "summary", "remedy", "details"}]}` |
| `remo jobs list HOST --json` | `{"schema", "host", "jobs": [{"job_id", "kind", "project", "state", "status", "cancelled", "exit_code", "started_at", "finished_at", "command"}]}` |
| `remo jobs show HOST ID --json` | `{"schema", "host", "job": {… as above, plus "log_tail"}}` |
| `remo projects move NAME --to HOST --json` | `{"schema", "move": {"project", "from", "to", "move_id", "outcome", "path", "backup": {"host", "path"} \| null, "source_deleted", "verified": {"files", "bytes", "digest"} \| null, "tab_records_repointed", "trust_revoked", "next"}}` — `outcome` is `moved` or `already-moved` |
| `remo projects backups list HOST --json` | `{"schema", "host", "backups": [{"id", "project", "path", "moved_to", "created_at", "status"}]}` |
| `remo local check --json` | `{"schema", "package_manager", "install": {"command", "asked", "outcome", "exit_status"}, "prerequisites": [{"name", "required", "status", "detail", "action", "install_command", "advice"}], "local_host": {"name", "set_up", "scripts_version"}}` |
| `remo local setup --json` | as `check` without `local_host`, plus `"setup": {"name", "changed"}`; a failure keeps the report beside `error` |
| `remo connector expose NAME HOST/PROJECT --json` | `{"schema", "exposure": {"connector", "host", "project", "outcome", "changed", "exposures": [{"host", "projects"}]}}` — `outcome` is `exposed` or `already-exposed`; `unexpose` is the same with `unexposed` or `not-exposed` |
| `… --dry-run --json` | `{"schema", "plan": {"host", "type", "reachable", "current_version", "target_version", "tools_only", "tools_skip", "command", "error", "recovery"}}` |

`remo local` `install.outcome` is `none` (nothing to offer), `installed`,
`declined`, `not_asked` (no terminal, or `--json` without `--yes`) or `failed`;
each prerequisite's `action` is `none`, `installed`, `offered`, `declined`,
`failed`, `still_missing` (installed, but still missing or too old when checked
again) or `advice` (remo does not install it). The package manager's own
output goes to stderr.

`remo list` host `state` is one of `reachable`, `unreachable`,
`needs-upgrade`, `stopped`, `not-probed` (`--offline`) or `unknown-type`. A
registered host whose provider type is not installed is an `unknown-type` row
showing only its name and type (`transport` is `unknown`), never asked, with the
remedy `install the provider plugin, see remo providers`; `unlisted_entries`
still counts them for older consumers. Each project's
`freshness` is `live` (just observed), `stale` (the host did not answer; last
observation shown) or `cached` (`--offline`).

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success (`remo doctor`: no check failed) |
| 1 | failure (`remo doctor`: at least one check failed) |
| 2 | usage error: unknown option, missing argument |
| 3 | declined or aborted, including no answer at a confirmation |
| 130 | interrupted (Ctrl-C, or SIGTERM during an Ansible play); with `--json` the error document's kind is `OperationInterruptedError` |

`remo shell -p P --exec CMD` exits with the command's own status.

## No one at the keyboard

- **Confirmations decline on end of input.** A command that would ask
  (`destroy`, `remove`, `configure`, `jobs cancel`, `projects move`,
  `projects backups remove`, …) treats a closed stdin as "no", says so on
  stderr (naming `--yes` where the command has it) and exits 3.
  Pass `--yes` to proceed without asking. `remo projects move --json` never
  prompts: a move that needs a confirmation declines unless `--yes` is given.
- **Nothing is installed without a yes.** `remo local check` and
  `remo local setup` offer to install missing prerequisites only on a terminal;
  without one, or with `--json`, they print the command and install nothing
  unless `--yes` is given (setup then fails, exit 1, if a required tool is
  still missing). A declined offer of a required tool ends setup with exit 3.
- **No password or host-key prompts on background checks.** `remo list`,
  `remo doctor` and `--dry-run` use non-interactive SSH: a host that would need
  a password or an unknown-host-key answer is reported, not prompted for.
- **Nothing is started behind your back.** `remo list`, `remo doctor` and
  `--dry-run` never start a stopped cloud instance, never configure or upgrade
  a host, and never write the host registry.

## Timeouts

| Command | Bound | Flag |
|---|---|---|
| `remo list` | 5 s per host, up to 64 hosts in parallel (a host still waiting for a slot at the end is reported as not asked) | `--timeout` |
| `remo doctor NAME…` | 10 s per host check | `--timeout` |
| `--dry-run` | 10 s | — |
| `remo jobs …` | 10 s (cancel: 60 s, covering the grace period) | — |

## Detached jobs

`remo shell HOST -p PROJECT --detach --exec CMD` starts a job on the host and
prints its id:

```text
Launched detached in app (job: exec-20261216120000-1a2b3c4d, log: /home/dev/.local/state/remo/jobs/exec-20261216120000-1a2b3c4d.log)
```

| Command | Does |
|---|---|
| `remo jobs list HOST [-p PROJECT] [--json]` | newest first |
| `remo jobs show HOST ID [--json]` | status, exit code, command, end of the log |
| `remo jobs cancel HOST ID [--yes]` | TERM to the job (inside the dev container for container jobs), KILL after 10 s |

A job's `status` is `running`, `succeeded`, `failed`, `cancelled` (cancelled
while running, whatever exit code the command then returned), or
`interrupted` (its process is gone with no exit code — a reboot, say). Finished
jobs are pruned after seven days; a running job never is. A running job keeps
its project's dev container up, exactly as an open terminal does.

A host whose tools predate jobs still runs `--detach` as before (output in
`~/.local/state/remo/<project>.log`); `remo jobs` on it names the upgrade
command.
