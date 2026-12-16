# Implementation Plan: Provider Lifecycle, Persistence and Registry Safety

**Branch**: `036-provider-lifecycle-qualification` | **Date**: 2026-12-15 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/036-provider-lifecycle-qualification/spec.md`

## Summary

This is a qualification spec with a small set of defensive code changes.
The code changes:

1. Make `destroy` keep the registry entry whenever teardown does not
   succeed. This supersedes Spec 018's "best-effort removal always".
2. Make the Incus and Proxmox teardown roles fail, rather than report
   "absent", when they cannot read host state.
3. Add an explicit `remo remove NAME --forget` escape hatch for entries
   whose provider can never be reached again.
4. Fix #288, #12 and #10, and qualify #19 on the free lane.

Everything else is evidence:

- a traceability table that maps each registry/reconcile guarantee to a
  test (new tests only where a guarantee has none);
- a provider × verb lifecycle evidence matrix;
- Hetzner paid-lane steps for #96;
- a paid qualification checklist recorded as NOT RUN.

No registry schema change, no descriptor field, and no new runtime
dependency.

## Technical Context

**Language/Version**: Python 3.11+ (CI matrix 3.11/3.12/3.13); Ansible
2.18–2.19 (ansible-core) YAML; GitHub Actions YAML.

**Primary Dependencies**: Click, ansible-core (core). boto3 (ec2 plugin) and
hcloud (hetzner plugin). No new dependencies.

**Storage**: `~/.config/remo/registry.json` (registry v2 through
`core/registry.py`), and the legacy `known_hosts.v1.bak` migration backup.

**Testing**: pytest. Core suite with no plugins:
`uv sync --all-extras --no-extra hetzner --no-extra ec2 && uv run --no-sync pytest`.
Plugin suites: `uv run --no-sync pytest plugins/{hetzner,ec2}/tests` after
`uv sync --all-extras`. Ansible structural tests live in `tests/ansible/`
and `plugins/*/tests/ansible/`.

**Target Platform**: POSIX workstation (Linux/macOS) driving remote hosts.

**Project Type**: CLI, with provider plugins and an Ansible configuration
layer.

**Performance Goals**: Bounded waits only. The EC2 root-volume retry is at
most about 30 s, and the SSH readiness wait is at most 120 s. Both are
injectable so tests take no wall time.

**Constraints**: No real cloud spend, and no dispatch of paid workflows.
The Incus-on-PR versus paid main/scheduled split stays as pinned by
`tests/unit/test_smoke_test_scope.py`. Do not edit spec 025, connector
code, or the "Diagnose SSM connectivity" step. Spec 037 runs in parallel,
so edits to shared files (`CLAUDE.md`, `AGENTS.md`, `docs/`) stay additive.

**Scale/Scope**: About 10 production files and about 12 test files touched,
plus one workflow, four docs and the spec's evidence file.

## Constitution Check

*GATE: checked before Phase 0 and again after Phase 1. PASS both times.*

| Principle | How this plan complies |
|---|---|
| I Layers | The readiness helper goes in `core/ssh.py` (no provider knowledge). The EC2 plugin calls it. `--forget` logic stays in `providers/added.py`, with Click wiring in `cli/added.py`. |
| II Declared providers | No `host.type` literal enters `core/`. `run_destroy` stays generic. The forget path is type-agnostic (it refuses only `ssh`/`local`, which it already special-cases through the existing constants). |
| III Typed errors | Root-volume exhaustion raises `OperationFailedError` through the existing wrapper. Destroy failure propagates the teardown's typed error unchanged. Forget declined returns exit 1 like the existing `remove`. |
| IV Generated contracts | No service model change, so there is nothing to regenerate. |
| V Ansible defaults | #12 adds `\| default()` on every `hetzner_volume_result` access. The new teardown checks use `\| default()` on `rc`/`stderr`/`stdout`. |
| VI Every skip/fail path | Tests cover: decline, EOF, teardown failure, interrupt, already-gone, unreadable host state, retry exhaustion, readiness timeout, forget declined, forget on an unknown name, and forget on an `ssh`/`local` entry. |
| VII Idempotent | Re-running `destroy` after a partial teardown completes. Destroying an already-gone resource succeeds. The deacon staging directory is created idempotently. |
| VIII Docs | `docs/providers.md` gains the lifecycle matrix and the destroy/forget/snapshot consistency rules. `docs/incus.md`, `docs/proxmox.md` and `docs/hetzner.md` get notes. CLAUDE.md/AGENTS.md get the Recent Changes line and the plan pointer. The structure diagram changes only if a file is added under a diagrammed path. |
| IX Releases | Changes ship as package data (Ansible roles, plugin role). Run the Tier 2 wheel check (`uv build --wheel --all-packages -o dist && scripts/check_plugin_wheels.sh dist`). Nothing is published. |

**Deliberate supersession (not a violation)**: Spec 018's edge case
"registry removal last and best-effort" becomes "registry removal only
after teardown succeeds" (spec Clarifications, Q1). The 018 tests that pin
removal after failure (`tests/unit/core/test_lifecycle.py::test_registry_removal_runs_even_when_teardown_fails`,
`tests/unit/cli/providers/test_incus_snapshot.py` destroy-failure case) are
rewritten to assert retention. Each assertion becomes stricter, not weaker.

## Project Structure

### Documentation (this feature)

```text
specs/036-provider-lifecycle-qualification/
├── plan.md              # This file
├── research.md          # Phase 0 decisions R1–R9
├── data-model.md        # Registry entry, probe result, evidence row, destroy outcome
├── quickstart.md        # Local verification + paid qualification checklist (NOT RUN)
├── contracts/
│   ├── destroy-and-forget.md    # destroy retention + remo remove --forget CLI contract
│   ├── teardown-existence.md    # absent vs cannot-determine rule for teardown roles
│   └── lifecycle-evidence.md    # evidence matrix row format and allowed kinds
├── evidence.md          # Written during implement: traceability + lifecycle matrix + NOT RUN list
├── checklists/requirements.md
└── tasks.md             # /speckit-tasks
```

### Source Code (repository root)

```text
src/remo_cli/
├── core/lifecycle.py          # FR-002: remove from registry only after teardown() returns
├── core/ssh.py                # FR-020: wait_for_tcp_port(host, port, timeout, *, connect, sleep, clock)
├── providers/added.py         # FR-004: remove(..., forget=False)
└── cli/added.py               # FR-004: --forget flag
ansible/roles/
├── deacon/tasks/main.yml                      # FR-017: fixed staging dir, ensured before unarchive
├── incus_container_teardown/tasks/main.yml    # FR-003: not-found vs error
└── proxmox_container_teardown/tasks/main.yml  # FR-003: unreadable /etc/pve fails
plugins/ec2/src/remo_provider_ec2/provider.py  # FR-018 root-volume retry; FR-020 readiness wait
plugins/hetzner/src/remo_provider_hetzner/ansible/roles/hetzner_server/tasks/main.yml  # FR-019
.github/workflows/smoke-test.yml               # FR-013 (hetzner), FR-014 (incus)
docs/{providers,incus,proxmox,hetzner}.md      # FR-021
tests/unit/core/test_lifecycle.py, tests/unit/cli/providers/test_incus_snapshot.py
tests/unit/core/test_ssh_wait.py (new), tests/unit/providers/test_added_update_remove.py
tests/unit/core/test_registry_qualification.py (new; only the gaps the audit finds)
tests/unit/core/test_reconcile.py (probe-conformance cases, generic)
tests/unit/providers/test_incus_create_memory.py (new)
tests/ansible/test_deacon_role.py, tests/ansible/test_teardown_existence.py (new)
tests/unit/test_smoke_test_scope.py            # pin the new steps; split unchanged
plugins/ec2/tests/unit/test_ec2_root_volume.py, test_ec2_auto_start.py (new)
plugins/hetzner/tests/ansible/test_hetzner_server_defaults.py (new)
```

**Structure Decision**: Use the existing three-layer package, the existing
plugins and the Ansible roles. Only new test modules and spec artifacts
are added. No new production module is needed (`core/ssh.py` already exists
and is diagrammed). The docs-structure test is unaffected unless the
implementer adds a source file, in which case it is diagrammed in the same
change.

## Phase 0 / Phase 1 outputs

- [research.md](research.md): decisions R1–R9.
- [data-model.md](data-model.md)
- [contracts/](contracts/)
- [quickstart.md](quickstart.md)

## Post-design Constitution re-check

PASS. The design adds no provider literal to core, no hand-authored
contract and no new exit boundary. Every new failure path has a named test
in the contracts. The paid-lane edits are limited to the Hetzner and Incus
jobs and keep their `if:` conditions unchanged.

## Complexity Tracking

None. No constitution violations.
