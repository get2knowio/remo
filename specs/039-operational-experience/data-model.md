# Data Model

## DoctorCheck (core/diagnostics.py)

| Field | Type | Notes |
|---|---|---|
| id | str | stable, dotted: `workstation.ssh`, `host.<name>.reachable` |
| scope | str | `workstation` or host display name |
| status | enum ok/warn/fail/skip | |
| summary | str | one line, sanitized |
| remedy | str \| None | exact command or doc path; required unless ok |
| details | dict[str,str] | optional, sanitized (versions, paths with `~`) |

Report: `{schema: 1, remo_version, checks: [...], summary: {ok, warn, fail, skip}}`.
Exit 1 iff any `fail`.

## InventoryHost / InventoryProject (core/inventory.py)

InventoryHost: `name, type, transport (local|ssh|proxy|unknown), billable: bool,
state (reachable|unreachable|needs-upgrade|unknown-type|not-probed),
observed_at: ISO-8601 | None, error: str | None, remedy: str | None,
host_tools_version: str | None, ide: available|unavailable|unknown,
projects: list[InventoryProject]`.

InventoryProject: `name, host, terminals: int | None,
freshness (live|stale|cached), observed_at`.

State transitions per run: probe ok → reachable (cache updated); remo-host
missing/too old → needs-upgrade; transport failure or deadline → unreachable
(projects from cache, `stale`); `--offline` → not-probed (projects from cache,
`cached`); type with no installed provider → unknown-type (not probed, not
cached; only name and type, from `RegistryView.unknown`; transport `unknown`;
remedy `install the provider plugin, see remo providers`; #350).

## InventoryCache (`<REMO_HOME>/inventory-cache.json`)

`{"schema": 1, "hosts": {"<type>/<name>": {"observed_at": ISO, "host_tools_version": str|null,
"ide": str, "projects": [{"name": str, "terminals": int|null}]}}}` — atomic write, 0600;
unreadable/unknown schema → ignored with one stderr warning.

## UpgradePlan (core/upgrade_plan.py)

`host, type, current_version: str|None ("unknown"), target_version, tools_only,
tools_skip, command, reachable: bool, error: str|None, recovery: str`.

## DetachedJob (models/detached_job.py)

`job_id, kind, project, state (running|succeeded|failed|cancelled|interrupted),
exit_code: int|None, started_at, finished_at, log_tail, command: str (≤200 chars)`.
Derived from the host payload: `cancelled: true` → cancelled; `state=failed` and
`exit_code=null` and not cancelled → interrupted.

Host files per job (`~/.local/state/remo/jobs/`): `<id>.json` (kind, project,
started_at, pid, container, project_dir, command), `<id>.log`, `<id>.exit`,
`<id>.cancelled`. Id regex `^[A-Za-z0-9][A-Za-z0-9._-]*$`.

## ProviderDescriptor.cost_notice

`str | None = None`. Non-empty when the provider bills for resources it creates.
