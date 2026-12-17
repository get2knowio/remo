# Contract: `remo projects move` and `remo projects backups`

## `remo projects move NAME --to HOST [options]`

| Option | Meaning |
|---|---|
| `--to HOST` | destination (required); resolves like `remo shell HOST`, `local` included |
| `--from HOST` | source; default: the one other registered host that lists NAME |
| `--path PATH` | destination folder on HOST (default: its projects folder, else `~/projects`) |
| `--include-ignored` | also copy files Git ignores |
| `--delete-source` | delete the source checkout after verification instead of keeping a backup (asks unless `--yes`) |
| `--yes`, `-y` | confirm stopping a live project and `--delete-source` |
| `--json` | one JSON document on stdout (json-output.md) |

Streams: progress on stderr; the result (text summary or JSON) on stdout.

Exit codes: 0 moved or already moved; 1 failure (preflight refusal, verification
failure, interrupted move — the message names the stage and the next step);
2 usage; 3 declined (including end of input and JSON mode without `--yes`).

Text result (stdout):

```text
Moved app from local to box (1 204 files, 18.3 MB, verified).
Backup on local: /Users/me/code/.remo-backup.app.20261217T101500Z-1a2b3c4d
  (list: remo projects backups list local · remove: remo projects backups remove local 20261217T101500Z-1a2b3c4d)
Open it: remo shell box -p app   (the first start builds its dev container)
```

## `remo projects backups list HOST [--json]`

Table `ID  PROJECT  MOVED TO  CREATED  STATUS  PATH`; "No backups on HOST." when empty.

## `remo projects backups remove HOST ID [--yes]`

Asks `Delete backup ID (PATH) on HOST?`; end of input declines (exit 3, naming
`--yes`).
