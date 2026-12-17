# Implementation Plan: Move a Project Between Hosts

**Branch**: `041-project-move` | **Date**: 2026-12-17 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/041-project-move/spec.md`

## Summary

Add `remo projects move NAME --to HOST` and `remo projects backups {list,remove}`.
The machine running the command orchestrates; each host does its own part through
new, additive `remo-host move …` and `remo-host backups …` verbs (protocol v1):

1. **Preflight** — `move state` on both hosts (one read-only call each): where the
   project is, whether it is live, running jobs, size estimate, destination
   collision, free space, container engine and runtime, leftover staging and the
   incoming-move record. Refusals are typed errors naming the fix; nothing changes.
2. **Stop** — `move stop` on the source ends the project's terminals and stops its
   dev container(s). Without a confirmation it runs with `--if-idle` and refuses a
   project that became live after the check.
3. **Copy** — `move pack` (tar of the file list on stdout) piped by the initiating
   machine into `move receive` (extracts into a hidden staging folder beside the
   destination). Every direction is the same two subprocesses joined by a pipe;
   remote → remote streams through the initiating machine (research R1).
4. **Verify** — `move manifest` on both sides: a digest over every file's path,
   executable bit and SHA-256 (symlinks by target), plus a Git summary (refs, HEAD,
   porcelain status). Any difference discards the staging copy; nothing retired.
5. **Install** — `move install` renames the staging folder into place, registers
   NAME in the destination's project index, and writes the incoming-move record.
6. **Retire** — `move retire --expect-digest D` re-checks the source still matches
   the verified copy and is idle, renames the checkout to a hidden dated backup (or
   deletes it with `--delete`), records the backup, removes NAME from the index,
   clears host-side tab records naming NAME, removes any incoming-move record for
   NAME there, and revokes the source path's remo-owned reference-runtime approval.
7. **Resume follows** — workstation tab records `{source, NAME}` → `{dest, NAME}`
   (`core/tab_records.repoint`).

Reruns derive the stage from the hosts (research R4): identical content on both
hosts finishes the retirement; an incoming-move record with no source copy reports
"already moved".

## Technical Context

**Language/Version**: Python 3.11–3.13 (CLI); Bash >= 4 host scripts (Jinja2
templates rendered by Ansible and by `remo local setup`).

**Primary Dependencies**: Click, stdlib (`subprocess`, `secrets`, `datetime`); host
side: `tar`, `git`, `sha256sum`/`shasum`, `df`, `du`, `xargs` — all already present
on supported hosts. No new runtime or dev dependencies.

**Storage**: host-side, additive files under `~/.local/state/remo/`:
`moves/<NAME>` (incoming-move record), `backups.tsv` (backup records); staging and
backup folders are hidden siblings of the checkout. Workstation: the existing
`tab-records.json` (re-pointed in place). No registry writes.

**Testing**: pytest. Rendered host-script harness (the `tests/unit/test_project_index.py`
pattern: temp HOME, rendered `remo-host`/`remo-lib.sh`, PATH shims) for every verb;
a two-host engine test where both "hosts" are temp HOMEs reached through an injected
command prefix (real tar/git/sha256 on both ends); CLI tests with Click's runner;
real-sshd integration (`tests/integration/sshd_fixture.py`) for a local ↔ SSH round
trip; the incus smoke job for a runner ↔ container round trip.

**Target Platform**: Linux/macOS workstations; Linux and macOS hosts (BSD tar via
`COPYFILE_DISABLE=1`, `shasum` fallback like `remo_sha256`).

**Project Type**: CLI with host-side scripts.

**Performance Goals**: hashing in batches (one `sha256sum`/`shasum` per batch of
files, not one process per file); the copy is a single stream.

**Constraints**: protocol stays v1; no provider literals in `core/`; typed errors in
`core/errors.py`; `--json` = one document on stdout; confirmations decline on end
of input naming `--yes`; never retire an unverified source.

**Scale/Scope**: one project per run; checkouts up to a few GB and tens of
thousands of files.

## Constitution Check

| Principle | How this plan complies |
|---|---|
| I Layering | Click wiring in `cli/projects.py`; business logic (host resolution, preflight decisions, the step runner, messages) in `providers/project_move.py`; provider-neutral pieces in `core/project_move.py` (move id, state/manifest parsing, comparison, stage decision — pure) and `core/remo_host_client.py` (`run_remo_host_words`, `remo_host_command_words`); `core/tab_records.repoint`. |
| II Providers declared | Nothing provider-specific: hosts are reached through `get_host_access`; upgrade advice through `upgrade_command_for`. `test_architecture_provider_literals.py` covers the new core module. |
| III Typed errors | New `MoveInterruptedError` and `MoveVerificationError` (subclasses of `OperationFailedError`) in `core/errors.py`; preflight refusals are `PreconditionError`; declines are `UserAbortedError` (exit 3); the JSON boundary is the existing `json_command`. Preflight runs before any change. |
| IV Generated contracts | No service model or frame changes. |
| V Ansible defaults | Template-only changes; no new registered-variable access. The smoke-workflow step is shell. |
| VI Every skip/fail path | Each preflight refusal, each decline, verification mismatch, interruption at every stage, every rerun row, every host-verb rejection (exit 2/3/4/5), backups remove decline/accept, too-old hosts. |
| VII Idempotent | Every host verb is idempotent (install/retire recognise their own completed state); the move as a whole re-runs to completion or reports "already moved"; destructive steps (stopping a live project, `--delete-source`, removing a backup) are confirmed or `--yes`, and the default keeps a backup. |
| VIII Docs | `docs/moving-projects.md` (new), `docs/automation.md` (JSON table, confirmations), `docs/local.md` link, README command list, CLAUDE.md/AGENTS.md structure diagrams, `remo-host` usage header. |
| IX Releases | No packaging surface change (templates already ship as package data). Tier 1 is enough. |

No violations; Complexity Tracking empty.

## Project Structure

### Documentation (this feature)

```text
specs/041-project-move/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── cli.md              # remo projects move / backups: flags, output, exit codes
│   ├── json-output.md      # the move and backups documents
│   └── remo-host-move.md   # additive host verbs, payloads, exit codes (protocol v1)
├── checklists/requirements.md
└── tasks.md
```

### Source Code (repository root)

```text
src/remo_cli/
├── cli/projects.py              # + move, backups list, backups remove (Click only)
├── providers/project_move.py    # NEW business logic: resolve hosts, preflight, run, report, backups
├── core/
│   ├── project_move.py          # NEW pure pieces: move id, HostMoveState/Manifest parsing, compare, decide_stage()
│   ├── remo_host_client.py      # + run_remo_host_words() / remo_host_command_words() for verbs with free-form flags
│   ├── tab_records.py           # + repoint(old_host, project, new_host) -> int
│   └── errors.py                # + MoveInterruptedError, MoveVerificationError
ansible/roles/user_setup/templates/
├── remo-lib.sh.j2               # + remo_move_* helpers (file list, manifest)
└── remo-host.sh.j2              # + move {state,stop,pack,manifest,receive,install,discard,retire}, backups {list,delete}; capabilities ops
tests/
├── unit/test_host_move_verbs.py         # NEW rendered-script tests for every verb
├── unit/providers/test_project_move.py  # NEW engine: two temp-HOME hosts, every stage, every rerun row
├── unit/core/test_project_move.py       # NEW pure decision/compare tests
├── unit/core/test_tab_records.py        # + repoint
├── unit/cli/test_projects_move_cmd.py   # NEW CLI: flags, confirmations, --json, exit codes
└── integration/test_project_move_sshd.py  # NEW local ↔ real sshd round trip
.github/workflows/smoke-test.yml # incus job: runner ↔ container move round trip
docs/moving-projects.md          # NEW
```

**Structure Decision**: Single CLI project; new modules follow cli → providers →
core. Host-side work lives in the host scripts so each host acts on its own files;
the workstation only joins the two ends with a pipe.

## Complexity Tracking

None.
