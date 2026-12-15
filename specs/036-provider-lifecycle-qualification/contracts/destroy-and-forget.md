# Contract: destroy retention and `remo remove --forget`

## `remo <type> destroy` (all providers; `core/lifecycle.run_destroy`)

The order is normative:

1. The guards (`ssh`/`local` pseudo-types) raise `PreconditionError`.
2. Snapshot pre-cleanup runs (unchanged).
3. Confirmation runs unless `--yes`. Decline or EOF raises
   `UserAbortedError` (exit 3). Nothing is torn down and the registry is
   unchanged.
4. `teardown()` runs.
5. **Only if step 4 returned**: the entry is removed from the registry. A
   removal failure warns and the exit code stays 0 (unchanged).
6. If step 4 raised (any `BaseException`), the entry is kept and stderr
   carries:
   `'<name>' is still registered. Re-run 'remo <type> destroy' once <Provider> is reachable, or run 'remo remove <name> --forget' if it no longer exists.`
   The original exception propagates unchanged.

Required tests:

- decline: no teardown, entry kept, exit 3
- EOF: same as decline
- teardown raises `OperationFailedError`: entry kept, hint printed, exit 1
- teardown raises `KeyboardInterrupt`: entry kept
- teardown returns: entry removed
- re-run after a failure: entry removed
- removal itself fails: warning, exit 0

## `remo remove NAME [--forget] [--yes]`

| Entry type | Without `--forget` | With `--forget` |
|---|---|---|
| `ssh` (added) | unchanged: confirm, deregister | identical to without |
| `local` | unchanged | identical to without |
| provider-managed | refused, exit 1 (unchanged message, plus a hint naming `--forget`) | confirm (`default=False`) with the warning below, then deregister, exit 0. Decline: exit 1, nothing written. |
| not found | exit 1 (unchanged) | exit 1 |
| name registered under more than one type (any mix of `ssh`, `local`, providers) | unchanged | refused, exit 1, nothing written: which entry is dropped must never depend on registry order (FR-010) |

Warning text (it must contain these elements): the name and type, "local
registry only", "will not contact", "keeps running (and billing)", and
`remo <type> sync --all` as the re-adopt path.

The command makes no network call and no provider import (a test asserts
that no provider module loads). It writes only through
`core/known_hosts.remove_known_host` (that is, `core/registry.py`).
