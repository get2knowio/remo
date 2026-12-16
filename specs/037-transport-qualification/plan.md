# Implementation Plan: Optional SSM Connectivity and Supported Transport Qualification

**Branch**: `037-transport-qualification` | **Date**: 2026-12-15 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/037-transport-qualification/spec.md`

## Summary

Qualify the transports remo already ships and make the optional SSM connector
honest. Four code changes, each fixing a defect measured against a real OpenSSH
9.6p1 server and rsync 3.2.8 (see [research.md](research.md)):

1. **Port forwarding** (`core/ssh.shell_connect`): a session that asks for `-L`
   gets its own, non-multiplexed SSH connection with
   `ExitOnForwardFailure=yes` and explicit `127.0.0.1:` binds; tunnel specs are
   parsed and checked (portable socket bind probe, duplicate detection) up front
   and refused with `PreconditionError`. Sessions without tunnels keep their
   byte-identical argv.
2. **File copy** (`core/rsync.transfer`, `cli/cp.py`): rsync's `-e` string quotes
   every SSH option per rsync's documented splitter (inner `"` doubled);
   non-recursive copies run `-a --no-recursive` and turn rsync's
   `skipping directory NAME` lines into a named error with a non-zero exit;
   remote-rsync-missing and other failures map to actionable messages.
3. **Resume** (`core/resume`): a connection warm-up under a 30 s
   `CONNECT_TIMEOUT_S` runs before the unchanged 5 s lookup, so the lookup reuses
   the ControlPersist master instead of paying connection setup inside its
   budget (#246).
4. **Connector enrollment** (`providers/connector.enroll`, `cli/connector.py`,
   the `ssm_connector` role/playbook): a registration probe before any prompt
   (re-run needs no activation code), an install-origin gate on the default pin,
   a version floor below which a release cannot satisfy the connector install
   contract, and a clearer candidate-policy failure (#224).

Plus documentation: a preview label on every connector surface, a new
`docs/transports.md` matrix with per-cell evidence, amendments to spec 025's
documents where their claims change, the SC-008 live gate rewritten as a
step-by-step NOT RUN checklist, and an automated doc check that keeps the preview
label and the scoped claims in place.

## Technical Context

**Language/Version**: Python 3.11–3.13 (CI matrix); Ansible (ansible-core >=2.18,<2.20); POSIX sh for remote commands

**Primary Dependencies**: click, InquirerPy, ansible-core (unchanged — no new runtime dependency); OpenSSH client and rsync 3.x on the workstation (existing external tools)

**Storage**: N/A (no registry schema change; connector state files unchanged)

**Testing**: pytest (unit, ansible structure, integration). New real-sshd integration fixture under `tests/integration/` (OpenSSH server + rsync installed in the CI Tests job)

**Target Platform**: Linux and macOS workstations; Debian-family connectors

**Project Type**: CLI (cli → providers → core) + Ansible roles

**Performance Goals**: forwarded port free ≤ 2 s after session end (SC-002); resume lookup succeeds when connection setup alone exceeds 5 s; connection allowance 30 s

**Constraints**: no change to `remo-attach` contract v1, registry schema, remo-host protocol; no provider literals in `core/`; no cloud resources; web console frozen

**Scale/Scope**: ~6 source modules, 1 Ansible role + 1 playbook, ~8 docs files, ~10 test files

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | How this plan complies |
|-----------|------------------------|
| I. Layered, one-way | Tunnel parsing/probe and rsync argv building stay in `core/`; enrollment preflight (`registration_state`, origin gate) in `providers/connector.py`; `cli/connector.py` only decides whether to read the code from the provider's answer. No new `cli/` → private-helper reach-ins. |
| II. Providers declared | Forwarding/copy/resume changes are provider-neutral (they act on the SSH argv after `build_ssh_opts`/proxy hook); no `host.type` literal added to `core/`. EC2's ProxyCommand flows through unchanged. |
| III. Typed errors | Tunnel-spec refusals become `PreconditionError` (surfaced by `cli/shell.py`'s existing `_exit_on_provider_error`); enrollment refusals are `PreconditionError` before any automation (pre-flight). `cli/cp.py` keeps its CLI-layer exits (it is the CLI layer); `core/rsync.py` returns codes/messages, no `sys.exit`. Every message names the fix. |
| IV. Contracts generated | No web/API shape touched; no schema artifacts change. |
| V. Ansible `\| default()` | The role's registration-probe usage and the code-required `fail` use `\| default()`; the existing structure test `test_no_registered_variable_used_without_default_filter` covers it. |
| VI. Every path tested | Each new branch has a unit test (bind probe in-use/EACCES/free, duplicate, malformed spec; skip-line mapping; quoting round-trip; warm-up ok/timeout/255; probe REGISTERED/UNREGISTERED/NOSUDO/garbage/ssh-fail; origin RECORDED/PYPI/SOURCE/UNKNOWN; version floor). Real-sshd integration tests for forwarding, copy, and slow-connect resume. Bug fixes arrive with regression tests that fail without them. |
| VII. Idempotent | Enrollment re-run without a code is now possible and remains a no-op; the role's registration task is still `creates:`-guarded. |
| VIII. Docs ship with code | New `docs/transports.md`, amended `docs/ssm-connector.md`, README, `docs/ec2.md`, CLAUDE.md/AGENTS.md structure diagram + Recent Changes, `docs/feature-history.md`; a doc test enforces the preview label and scoped claims. |
| IX. GitHub Releases only | The connector install never touches a package index: the default pin applies only to release CLIs (installer-made or index-origin exact version) and is always resolved through the GitHub release manifest + SHA-256; source/VCS/unknown origins must choose `--remo-version` or `--remo-source`. The role ships as package data → Tier 2 wheel check (`uv build --wheel --all-packages -o dist && scripts/check_plugin_wheels.sh dist`). |

**Deliberate pin change** (not a weakened test):
`tests/unit/core/test_host_access_ssh_baseline.py::test_menu_with_tunnel_when_probe_says_menu`
pins the tunnel argv as multiplexed with a bare `-L`. That shape is the defect
(FR-001/FR-002); the pin is updated to the new tunnel argv and every no-tunnel pin
stays byte-identical.

Gate result: **PASS**, no violations to justify.

## Project Structure

### Documentation (this feature)

```text
specs/037-transport-qualification/
├── plan.md              # This file
├── research.md          # Phase 0: measured defects, decisions
├── data-model.md        # Phase 1: tunnel spec, copy outcome, registration state, release floor
├── quickstart.md        # Phase 1: local validation + the SC-008 live checklist (NOT RUN)
├── contracts/
│   ├── cli-transports.md       # remo shell/resume -L and remo cp observable contract
│   └── connector-enroll.md     # enroll pre-flight, code handling, pin rules (extends 025 contracts/cli.md)
├── checklists/requirements.md
└── tasks.md             # Phase 2 (/speckit-tasks)
```

### Source Code (repository root)

```text
src/remo_cli/
├── core/
│   ├── ssh.py              # shell_connect: parse_tunnels() + check_local_port() + tunnel argv (non-mux, EOFF, 127.0.0.1)
│   ├── host_access.py      # SshAccess.interactive_argv gains multiplex= (default True; False for tunnel sessions)
│   ├── rsync.py            # rsync_e_command() quoting; transfer(): --no-recursive + skip-line mapping, error hints
│   ├── resume.py           # CONNECT_TIMEOUT_S + warm_connection() before run_lookup/is_project_live
│   └── connector.py        # LAST_RELEASE_WITHOUT_CONNECTOR_INSTALL_CONTRACT, release_predates_contract(), PREVIEW_NOTICE
├── providers/
│   └── connector.py        # registration_state(); enroll(code: str | None); origin gate; version floor
└── cli/
    ├── cp.py               # surfaces transfer()'s named errors; unchanged parsing
    └── connector.py        # group help "preview"; read code only when UNREGISTERED; preview line on stderr

ansible/
├── ssm_connector_enroll.yml          # play-1 no longer requires the code
└── roles/ssm_connector/tasks/
    ├── main.yml                      # probe registration first; fail(no_log) only when absent AND no code
    └── install_remo.yml              # clearer candidate-policy fail_msg

tests/
├── integration/
│   ├── sshd_fixture.py               # real local sshd (current user), REMO_REQUIRE_SSHD_FIXTURE gate
│   ├── test_transport_forwarding.py  # bind, cleanup (with/without master), EOFF, collision
│   ├── test_transport_copy.py        # rsync paths/quotes/perms/errors
│   └── test_resume_slow_connect.py   # 6 s ProxyCommand delay → lookup succeeds
├── unit/core/                        # test_ssh_tunnels.py, test_rsync.py (+), test_resume.py (+),
│                                     #   test_host_access_ssh_baseline.py (pin), test_connector_release_floor.py
├── unit/providers/test_connector_enroll.py (+ registration/origin/floor)
├── unit/cli/test_connector_cmd.py (+ code-read gating, preview), test_cp.py (+)
├── unit/test_docs_transport_claims.py   # preview label + scoped "no inbound ports" doc gate
└── ansible/test_ssm_connector_role.py (+ code optional when registered)
```

Docs: `docs/transports.md` (new), `docs/ssm-connector.md`, `docs/ec2.md`,
`README.md`, `docs/feature-history.md`, `CLAUDE.md`/`AGENTS.md` (structure lines +
Recent Changes), `.github/workflows/ci.yml` (`openssh-server rsync` +
`REMO_REQUIRE_SSHD_FIXTURE=1`), `specs/025-ssm-connector/{spec.md,quickstart.md}`
(marked amendments only).

**Structure Decision**: existing single-package layout; no new package or module
boundary. New integration tests sit beside the existing Docker-gated sshd tests
but need no Docker.

## Post-Design Constitution Re-check

Re-checked after Phase 1: the contracts add no exit code beyond those these
commands already use, keep every refusal pre-flight, add no provider branch, and
the only package-data change (the role) is covered by the Tier 2 wheel check.
**PASS.**

## Complexity Tracking

No constitution violations.
