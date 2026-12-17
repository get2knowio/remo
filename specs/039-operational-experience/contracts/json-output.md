# JSON Output Contract (schema 1)

Every document carries `"schema": 1`. Unknown fields may be added later.

## Error document (any `--json` command)

```json
{"schema": 1, "error": {"kind": "PreconditionError", "message": "…"}}
```

## remo doctor --json

```json
{"schema": 1, "remo_version": "…", "summary": {"ok": 9, "warn": 1, "fail": 0, "skip": 2},
 "checks": [{"id": "workstation.ssh", "scope": "workstation", "status": "ok",
             "summary": "OpenSSH 9.6p1", "remedy": null, "details": {}}]}
```

## remo list --json

```json
{"schema": 1, "generated_at": "2026-12-16T12:00:00Z",
 "hosts": [{"name": "box", "type": "ssh", "transport": "ssh", "billable": false,
            "state": "reachable", "observed_at": "…", "error": null, "remedy": null,
            "host_tools_version": "6.0.0", "ide": "unavailable",
            "projects": [{"name": "app", "host": "box", "terminals": 2,
                          "freshness": "live", "observed_at": "…"}]}]}
```

## Upgrade plan (`--dry-run --json`)

```json
{"schema": 1, "plan": {"host": "box", "type": "ssh", "reachable": true,
  "current_version": "5.0.0", "target_version": "6.0.0", "tools_only": [],
  "tools_skip": ["docker"], "command": "remo configure box --skip docker",
  "error": null, "recovery": "…"}}
```

## remo jobs list --json / show --json

```json
{"schema": 1, "host": "box", "jobs": [{"job_id": "exec-20261216120000-1a2b3c4d",
  "kind": "exec", "project": "app", "state": "running", "status": "running",
  "cancelled": false, "exit_code": null, "started_at": "…", "finished_at": null,
  "command": "make test"}]}
```

`state` is the host protocol's value (running / succeeded / failed); `status`
adds the derived `cancelled` (a cancel was recorded) and `interrupted` (failed
with no exit code — the worker died).

`show` returns `{"schema": 1, "host": …, "job": {…, "log_tail": "…"}}`.
