# Contract: JSON documents

`remo projects move … --json`:

```json
{"schema": 1, "move": {"project": "app", "from": "local", "to": "box",
  "move_id": "20261217T101500Z-1a2b3c4d", "outcome": "moved",
  "path": "/home/dev/projects/app",
  "backup": {"host": "local", "path": "/Users/me/code/.remo-backup.app.20261217T101500Z-1a2b3c4d"},
  "source_deleted": false,
  "verified": {"files": 1204, "bytes": 19188301, "digest": "…"},
  "tab_records_repointed": 1, "trust_revoked": false,
  "next": "remo shell box -p app"}}
```

`outcome` is `moved` or `already-moved` (then `verified` and `backup` may be null).

`remo projects backups list HOST --json`:

```json
{"schema": 1, "host": "local", "backups": [{"id": "…", "project": "app", "path": "…",
  "moved_to": "box", "created_at": "2026-12-17T10:15:00Z", "status": "ok"}]}
```

Failure: the spec 039 error document `{"schema": 1, "error": {"kind", "message"}}`
with the error's exit code. Kinds introduced here: `MoveInterruptedError`,
`MoveVerificationError` (both exit 1).
