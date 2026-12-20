# Contract: `remo home` command line

```
remo home [--port PORT] [--no-open] [--timeout SECONDS] [--verbose]
```

| Option | Default | Meaning |
|---|---|---|
| `--port PORT` | a free loopback port | Serve Home on `127.0.0.1:PORT`. Refused before anything else starts when it is outside 1–65535 or cannot be bound (FR-002). |
| `--no-open` | off | Do not open a browser; print the sign-in link to stderr. |
| `--timeout SECONDS` | `5.0` (0.5–120) | Per-host discovery budget, as `remo list --timeout`. |
| `--verbose` | off | One stderr line per request (method, path without query, status). |

No `--json`: Home is a foreground server, not a one-shot command.

## Streams

- **stdout**: exactly one line at startup — Home's address `http://127.0.0.1:PORT/` (never the sign-in code).
- **stderr**: startup notes ("Home is running; press Ctrl-C to stop", "Press Enter for a new sign-in link" when stdin is a terminal), the sign-in link only when `--no-open` or no browser opened, consent/start progress lines from provider hooks, and the exit summary.

## Exit codes

| Code | When |
|---|---|
| 0 | Stopped by Ctrl-C, SIGTERM or SIGHUP. |
| 1 | `PreconditionError`/`OperationFailedError` at startup: busy or invalid port, unreadable/newer/busy registry, assets missing from the install. |
| 2 | Click usage error. |

## Exit summary (stderr), examples

```
Home stopped. Its forwards to box and gpu-1 are closed: project tabs for
api (box) and train (gpu-1) lost their connection. Reopen with
`remo home` or `remo ide box -p api`. Editors, terminals and jobs on the
hosts keep running; local projects stay reachable.
```

```
Home stopped. It held no forwards; nothing else was changed.
```

## Invariants

- Nothing Home does changes the behavior of any other command (FR-005).
- `remo home` never prompts on the terminal; every consent is asked in the page.
