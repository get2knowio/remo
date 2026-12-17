# Quickstart / Validation

## Local (no host needed)

```bash
uv sync --all-extras --no-extra hetzner --no-extra ec2
uv run --no-sync remo doctor                    # workstation checks
uv run --no-sync remo doctor --json | python3 -m json.tool
uv run --no-sync remo list --offline --json
NO_COLOR=1 uv run --no-sync remo providers      # no ANSI
uv run --no-sync remo list --json 2>/dev/null | python3 -c 'import json,sys; json.load(sys.stdin)'
uv run --no-sync pytest tests/unit/core/test_diagnostics.py tests/unit/core/test_inventory.py \
  tests/unit/cli/test_doctor.py tests/unit/cli/test_inventory.py tests/unit/cli/test_jobs.py \
  tests/unit/test_host_jobs.py tests/unit/core/test_output_streams.py
```

## Real hosts (NOT RUN in this change — needs hosts)

1. On a workstation with a local host (`remo local setup`), an SSH host and one
   unreachable registered host: `remo list` returns within ~7 s, shows the first
   two hosts' projects and marks the third unreachable.
2. `remo doctor NAME` against an outdated host shows both versions and the
   upgrade command; `remo configure NAME --dry-run` prints the plan and runs no
   play.
3. `remo shell NAME -p app --detach --exec 'sleep 300; echo done'` twice; `remo
   jobs list NAME`; cancel one; confirm the other finishes with its own log.
4. On the per-PR Incus lane the `Interactive shell (PTY)` step runs
   `tests/smoke/pty_shell.py`.
5. Paid providers: `remo ec2 create` / `remo hetzner create` show the cost
   notice on stderr — requires an account; NOT RUN.
