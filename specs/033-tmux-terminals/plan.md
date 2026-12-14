# Implementation Plan: tmux Sessions With Several Terminals

**Branch**: `033-tmux-switch` | **Date**: 2026-12-06 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/033-tmux-terminals/spec.md`

## Summary

Replace Zellij with tmux everywhere remo keeps a project's session, and let a
session hold several terminals that outlive every viewer. For a project with
a dev container the tmux server and every viewer run **inside the
container**; the host only runs the devcontainer runtime's `exec` with a
remo-owned POSIX helper, `remo-term`, and fixed arguments. For a project
without one, a per-project tmux server runs on the host as the remo user.
remo ships its own static tmux 3.8 (built by remo's CI, published as a
non-latest GitHub release, digest-pinned in the repo) into a per-version tool
folder in the remo user's home. Deacon can mount it read-only at
`/opt/remo`. Existing containers without the mount and reference CLI
containers receive the tools through a tar stream. One status row
shows a clickable detach hint (`Ctrl ]` then `d`) and, with two or more
terminals, the tabs. The stop rule of #303 gains "no terminal exists"
(`remo-term idle`). Hosts with live Zellij sessions are not switched until
those end. Decisions R1-R16 are in [research.md](research.md).

## Delivery: three pull requests

| Slice | Pull request | Covers | Commit type | Merge constraint |
| --- | --- | --- | --- | --- |
| 0 | tmux build pipeline | FR-060, FR-064, the source digests of FR-061; contract [tmux-release.md](contracts/tmux-release.md) | `build(tmux): …` | any time (no product change) |
| 1 | the switch (this run's main deliverable) | US1, US2, US3, US4, US5, US8, US9, US10, US11; FR-001 to FR-026, FR-030 to FR-033, FR-040 to FR-044, FR-050, FR-061 to FR-065, FR-070, FR-072, FR-074, FR-075, FR-080 to FR-083, FR-090, FR-091, FR-092 (ending terminals), FR-100, FR-101, FR-110, FR-120 to FR-123 | `feat(sessions)!: …` + `BREAKING CHANGE:` footer | after slice 0's helper and committed digests (T054) and the owner trial, including direct upgrade and rollback from 4.4.2 (quickstart B1 and B2) |
| 2 | terminals from the command line, and counts | US6, US7; FR-071, FR-073 (menu count, `remo projects list` column), FR-092 (count in confirmations), SC-008 | `feat(sessions): …` | after slice 1 and the owner checks for slice 2 |

Keep [#256](https://github.com/get2knowio/remo/pull/256) open while
[#315](https://github.com/get2knowio/remo/pull/315) and
[#321](https://github.com/get2knowio/remo/pull/321) are qualified and merged.
Release-please then refreshes #256 for one stable release with the installer,
host trust and both tmux slices. Choose the version at promotion and obtain
separate approval to publish.

Why this split (R1): the digests slice 1 commits can only come from a
workflow run on the default branch; the shared host scripts make a
remote-only slice cost two code paths; the stop-rule condition cannot be
separated from the first terminal. `tasks.md` covers slices 0 and 1 in full
and lists slice 2 as follow-up phases (filed as an issue, not executed in
this run). `remo-term` implements every FR-020 verb in slice 1 (spec 032 and
slice 2 consume them); slice 2 adds only the surfaces.

## Technical Context

**Language/Version**: Python 3.11+ (CLI); Bash ≥ 4 host scripts (Jinja
templates, macOS-portable); POSIX `sh` for `remo-term` (runs in any Linux
image); Ansible core 2.18/2.19; GitHub Actions YAML; tmux 3.8 (C, built
static with musl by slice 0).

**Primary Dependencies**: Click, ansible-core (existing). New third-party
binary: tmux 3.8 (ISC) with libevent and ncurses, built by remo; no new
Python runtime dependency.

**Storage**: Host files only: `~/.local/share/remo/{tmux,container-tools}/<release>/`,
sockets and version records under `~/.local/state/remo/tmux/` (container:
`/tmp/remo-tmux-<uid>/`), `host-info` gains `multiplexer=tmux`, marker
`~/.config/remo/tmux-mouse-off`. Registry unchanged (v2). No FastAPI model
change.

**Testing**: pytest (serial, as CI); rendered-template execution with PATH
shims (existing harnesses); `ansible-playbook` task-file tests; a real tmux
≥ 3.4 on private sockets for `remo-term` and the configuration; shellcheck;
actionlint for the new workflow. Real-host checks are owner-run
(quickstart Part B).

**Target Platform**: Remote hosts Debian/Ubuntu x86_64/aarch64; local hosts
Linux and macOS (Homebrew bash and tmux); dev container images Linux
x86_64/aarch64 with `/bin/sh` and a writable `/tmp` (`tar` for the
running-container path).

**Project Type**: CLI + Ansible-provisioned host scripts + CI build of one
static binary.

**Performance Goals**: SC-005 (terminal shown within 3 s when the container
runs); counts bounded at 2 s per project (FR-073); tabs within 2 s
(`status-interval 1`); SC-010 (< 10 MB per project).

**Constraints**: the security invariants below; remo-host protocol 1
additive only; `zellij_state` values limited to `active`/`absent`; every SSH
argv from the CLI unchanged in slice 1; no root on local hosts; idempotent
plays.

**Scale/Scope**: up to 32 terminals per session; one tmux server per project;
about 70 files touched in slice 1 (comparable to spec 029's change).

## Constitution Check

Source: `.specify/memory/constitution.md` (v3.0.0).

| # | Principle | Check | Status |
| --- | --- | --- | --- |
| I | Layered Architecture | New Python: `models/host_info.py` and `models/capability.py` fields, `core/remo_host_client.py` field, `core/ssh.py` notice, `core/validation.py` tool name, `providers/local.py` detection; no Click in `providers/`, no `sys.exit`; `test_architecture.py` unchanged | PASS |
| II | Providers Declared | No provider literal; host differences are host kind, dev container or not, architecture (FR-100); plugin playbooks change only their summary text | PASS |
| III | Typed Errors | Local refusals `MissingDependencyError`/`PreconditionError`; `--only zellij` `click.BadParameter`; the pending-host notice is not an error | PASS |
| IV | Generated Contracts | No FastAPI model or WS frame change; `CapabilityOut` untouched; no regeneration; drift tests stay green | N/A |
| V | Defensive Ansible | Every registered var in the tmux role and the switch probe read with `\| default()`; grep gate in tasks | PASS |
| VI | Test Skip/Fail Paths | Digest mismatch, missing pin, tmux too old, unsafe socket folder, cap reached, unknown terminal, `idle` timeout/error, deferred switch, no `tar`, mouse off, pending host; both sides of every new `when:` | PASS |
| VII | Idempotent | Switch second run `changed=0`; tool download skipped when the folder's `VERSION` matches; stream path skipped when present | PASS |
| VIII | Docs | README, `docs/local.md`, per-provider docs, `docs/ssm-connector.md`, `docs/provider-plugins.md`, `docs/web-session-interface.md`, `ansible/README.md`, CONTRIBUTING, CLAUDE.md/AGENTS.md (structure + Recent Changes), the release-notes text for the detach key, in slice 1 | PASS |
| IX | GitHub Releases only | tmux published as a GitHub release asset of this repo with attestations; never PyPI; `make_latest=false` keeps install/self-update on `v*`; new templates ship as package data → Tier 2 (`check_plugin_wheels.sh` asserts them) | PASS |

Post-design re-check: all PASS. No complexity-tracking entries.

## Hard invariants (pass verbatim to every subagent)

Repository (CLAUDE.md, AGENTS.md, constitution):

1. `uv` only (`uv sync`, `uv run`); never pip; do not change `uv.lock` or
   `frontend/package-lock.json`.
2. Layers: `cli/` → `providers/` → `core/`; no Click in `providers/`, no
   `sys.exit` in `providers/`, no provider names in `core/`.
3. Failures raise `core/errors.py` types; only `provider_command` maps exit
   codes.
4. Ansible: every registered-variable access uses `| default()`; grep
   `.rc ==` and `.stdout` before finishing.
5. Every conditional path tested both ways; error/skip/abort paths tested;
   no test skipped, `xfail`ed or made conditional to get green.
6. Idempotent: a second run is a no-op.
7. Docs and the CLAUDE.md/AGENTS.md structure diagrams change in the same
   change (`tests/unit/test_docs_structure.py`).
8. Nothing is ever published to PyPI/TestPyPI.
9. The web console (`src/remo_cli/web/`, `frontend/`) is frozen: no new
   features; only keep it working (`zellij_state` keeps its name and values).
10. Deferred work becomes a GitHub issue (`gh issue create --repo
    get2knowio/remo`), never an inline TODO.

Feature security invariants (spec FR-021, FR-022, FR-033, FR-061; issue #306):

11. No dev container is ever given a host multiplexer socket or socket
    folder, the person's own multiplexer socket, or the container engine's
    socket.
12. The host never runs a tmux (or any multiplexer) client against a socket
    inside a container or in a folder a container can write; it reaches
    container terminals only through `<runtime> exec … remo-term <verb>` with
    fixed arguments.
13. Anything printed by a container is untrusted: the host reads only exit
    statuses and `list`/`count` lines matching the contract's patterns;
    nothing from a container is run, sourced or used as a host path.
14. Every downloaded binary is checked against a SHA-256 committed in this
    repository before it is installed; a missing pin or a mismatch fails the
    run naming the digests.
15. remo's tmux always uses `-S <remo socket>` and `-f <remo tmux.conf>`;
    never the default socket and never `~/.tmux.conf`.
16. Nothing new listens on TCP.

Environment (this workspace):

17. Never start, attach to or stop a remo session, `remo shell`, `remo
    local`, zellij or tmux session against a real project; never run
    Ansible against a host. Tests may start tmux only on a private socket in
    a short temp folder and must kill that server.
18. No commit, push, branch switch, stash or reset; the parent session owns
    git. Scratch files go in `/home/vscode/tmp-remo033` (removed at the end).
19. remo is public: no private host names, domains, user names or emails in
    any file.

## Project Structure

### Documentation (this feature)

```text
specs/033-tmux-terminals/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md            # Part A agents, Part B owner-run
├── contracts/
│   ├── remo-term.md
│   ├── tmux-config.md
│   ├── remo-host-protocol.md
│   ├── tmux-release.md
│   ├── migration.md
│   └── cli.md
└── tasks.md
```

### Source code (repository root)

```text
scripts/tmux/                              # slice 0
├── build.sh                               # static musl build in Alpine (contract tmux-release)
└── sources.sha256                         # tmux, libevent, ncurses source digests
.github/workflows/tmux-build.yml           # slice 0: PR build; dispatch publish (make_latest=false)
.github/workflows/ci.yml                   # apt tmux in test jobs; brew tmux (not zellij) on macOS
.github/workflows/smoke-test.yml           # tmux version; --exec through a terminal

ansible/roles/tmux/                        # new (replaces roles/zellij)
├── defaults/main.yml                      # tmux_release, tmux_releases, tmux_sha256, tmux_download_base
├── tasks/main.yml                         # host build (configured hosts) + container_tools.yml + prune.yml
├── tasks/container_tools.yml              # download+verify, unpack, render tmux.conf + remo-term (shared with local)
├── tasks/prune.yml                        # remove unused release folders (FR-063)
└── templates/{tmux.conf.j2,remo-term.sh.j2}
ansible/tasks/multiplexer_switch_probe.yml # live-Zellij probe (moved from the zellij role), project-name filter
ansible/tasks/configure_dev_tools.yml      # configure_tmux replaces configure_zellij
ansible/local_setup.yml                    # probe + container tools + host scripts (switch rules)
ansible/roles/user_setup/
├── tasks/main.yml                         # .bashrc: menu guard on REMO_TERMINAL; drop the hand-over block; legacy Zellij file removal
├── tasks/host_scripts.yml                 # skipped when remo_switch_deferred
├── files/zellij-legacy.sha256             # digests of remo's past Zellij config renders
└── templates/
    ├── remo-session-shell.sh.j2           # container up (+mount), tools probe/stream, remo-term view, stop rule + idle
    ├── project-launch.sh.j2               # viewer path, --exec via remo-term, nested refusal
    ├── project-menu.sh.j2                 # viewer path, live mark from counts, delete/rebuild end terminals
    ├── remo-host.sh.j2                    # capabilities tmux/terminals.*, terminals count, zellij_state mapping
    ├── remo-lib.sh.j2                     # tmux socket folder rule; remo_stop_rule_check; drop remo_pin_session_dir
    ├── devshell.sh.j2                     # drop the Zellij tab rename and pins
    └── host-info.j2                       # multiplexer=tmux
ansible/roles/zellij/                      # removed (FR-090)
ansible/{incus,proxmox,ssh}_*.yml, plugins/*/ansible/*_{site,configure}.yml   # summary text: tmux

src/remo_cli/
├── core/validation.py                     # ALL_TOOLS tmux; --only zellij error
├── core/ssh.py                            # pending-host notice from host-info
├── core/remo_host_client.py               # ProjectEntry.terminals
├── models/host_info.py                    # multiplexer
├── models/capability.py                   # tmux
├── providers/local.py                     # detect tmux >= 3.4; migration notice; PATH dirs
└── providers/added.py, cli/added.py, cli/web.py   # wording

tests/unit/    new: test_tmux_pins.py, test_tmux_build_workflow.py, test_remo_term.py,
               test_tmux_config.py, test_session_shell_terminals.py;
               rewritten: test_ansible_templates.py, test_session_shell*.py,
               test_project_launch_*.py, test_bashrc_menu_hook.py, test_project_index.py,
               test_host_info.py, providers/test_local.py, core/test_remo_host_client.py,
               models/test_capability.py, cli/test_configure_cmd.py, …
tests/ansible/ new: test_tmux_role.py, test_multiplexer_switch.py;
               removed: test_zellij_live_session_guard.py
```

**Structure Decision**: the existing CLI + Ansible layout; one new role
(`tmux`) replaces `zellij`; host-side behaviour stays in the shared
`user_setup` templates so remote and local hosts share it (spec 029).

## Phases

- **Phase 0 (done)**: [research.md](research.md) R1-R16; no NEEDS
  CLARIFICATION remains. Items marked *gated* are confirmed by the
  owner-run validation (quickstart B1) before slice 1 merges.
- **Phase 1 (done)**: [data-model.md](data-model.md), [contracts/](contracts/),
  [quickstart.md](quickstart.md); the agent-context pointer in `AGENTS.md`
  now names this plan (CLAUDE.md has no SPECKIT block; its Recent Changes
  and structure diagram are updated by the implementation tasks).
- **Phase 2**: [tasks.md](tasks.md).

## Risks carried into implementation

- Gated decisions (R4 mount flags, R5 click binding, R6 grouped sessions,
  FR-026 ghost viewers) may change after B1; each is isolated in one
  template, so a change stays local.
- deacon 0.5.0 `exec` after a configuration change: the fix (deacon pull
  request #802) is unreleased; `--mount` does not change the configuration
  file, so it is not expected to trigger it (**Inferred**; B1 item 2).
- Spec 035 pins the reference CLI at 0.92.0 and Deacon at 0.5.0. The
  reference CLI rejects `--mount …,readonly`; use the tar stream through
  the runtime's exec (B1 item 2).
