# Contract: `remo-host projects list --json` (additive fields, protocol 1)

Unchanged: `protocol_version`, `projects[].name`, `path`, `source`, `status`,
`terminals`, `shadowed`.

Added for rows with `status: "ok"`:

| Field | Type | Values | Source |
|---|---|---|---|
| `container` | string | `running`, `stopped`, `absent`, `none`, `unknown` | `remo_project_terminal_info`'s state; `none` when the project has no `.devcontainer/` or `.devcontainer.json`; `absent` when the state is `stopped` and no container's `devcontainer.local_folder` label equals DIR, read from ONE `docker ps -a --filter label=devcontainer.local_folder --format '{{.Label "devcontainer.local_folder"}}'` per listing (under `remo_timeout 10`, asked only when a listed project is stopped and configured; amended 2026-12-22, #382: it was one `docker ps -aq --filter label=devcontainer.local_folder=DIR` per stopped project, which could add up past Home's per-host budget; same answers); `unknown` when the engine cannot be queried. |
| `ide` | boolean | `true` / `false` | `remo_ide_enabled DIR` (the `.remo-ide` marker, a regular file, not a symlink). |

Read-only: the verb still starts, stops and configures nothing and never runs
the stop rule. No new operation name is advertised; clients detect the fields
by presence and treat their absence as unknown. `remo list --json` gains the
same two fields per project (`container`, `ide_enabled`).
