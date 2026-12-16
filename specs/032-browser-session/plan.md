# Implementation Plan: The Remo Editor in the Browser

**Branch**: `032-browser-ide` | **Date**: 2026-12-15 | **Spec**: [spec.md](spec.md)

## Summary

`remo ide` opens a project's dev container in the browser: code-server runs
in the container, behind a door on the remo host made of Caddy and a small
remo helper (`remo-ide-door`) that does the login, the cookie and the
Host/Origin checks. On a remote host the door listens only on a 0600 unix
socket, reached through an ssh local forward to a workstation loopback port.
Each project has its own loopback origin. A remo extension makes the
editor's terminal panel the session's `remo-term` terminals.

The work ships in three slices (research R1). **Slice 1, this pull
request**: the door, the extension and its offline package, the pinned
artifact role (not wired into any play) and `remo-term busy N --print`, with
real local qualification. Slice 2: digests, the command, the launcher, the
host operations, wiring and docs. Slice 3: local hosts.

## Technical Context

**Language/Version**: Python 3.11+ for the CLI (slice 2); Python 3.8+ stdlib
for the host helper (hosts run their own Python, like `remo-host`'s
scripts); JavaScript (Node API of VS Code 1.80+, no dependencies) for the
extension; POSIX sh for `viewer.sh` and `remo-term`; Ansible for the role.

**Primary Dependencies**: code-server 4.150.0 and Caddy 2.11.9, both pinned
release assets (R9); spec 033's `remo-term` and container tools; spec 035's
`remo_prepare_runtime` (slice 2).

**Storage**: files in the remo user's home on the host (data-model.md);
nothing on the workstation; the registry is unchanged.

**Testing**: pytest (unit, and `tests/ansible` real `ansible-playbook`
against localhost with `file://` fixtures); `node --test` driven from pytest;
real Caddy, OpenSSH, tmux, code-server and Chromium for Part A of
quickstart.md.

**Target Platform**: remo hosts on Linux x86_64 and aarch64; workstations on
Linux and macOS with a Chromium-based browser, Firefox or Safari.

**Project Type**: CLI with host-side scripts (existing layout).

**Performance Goals**: workbench within 5 s (SC-002); panel follows within
2 s (SC-003); door ≤ 64 MB (SC-009).

**Constraints**: no host TCP listener on remote hosts (FR-010); no engine or
multiplexer socket in a container (FR-018); single-use 120 s secret never
on workstation disk (FR-012); pinned SHA-256 for every download (FR-060).

**Scale/Scope**: one door per host, one editor per enabled project.

## Constitution Check

| Principle | Slice 1 | Status |
| --- | --- | --- |
| I. One-way layers | no CLI or core code in slice 1; slice 2's command lives in `cli/`, transport in `core/` | pass |
| II. Providers declared | nothing depends on the provider type (FR-070); the role runs on every configured host | pass |
| III. Typed errors | the helper is a host script with exit statuses; slice 2's command uses `core/errors.py` (contracts/cli.md) | pass |
| IV. Generated contracts | no web/API shape changes; the frozen `remo web` console is untouched | pass |
| V. Defensive Ansible | every registered variable in `roles/ide` is read with `\| default()`; tested | pass |
| VI. Test every skip/fail path | placeholder pins, digest mismatch, every door refusal, every adopt/private-folder refusal, `node` missing (fails) | pass |
| VII. Idempotent | the role's second run changes nothing; `serve` exits 0 when another helper holds its lock; `register` and `adopt` repeat safely | pass |
| VIII. Docs ship with code | structure diagrams in CLAUDE.md/AGENTS.md gain the role; user docs come with the command in slice 2 (nothing user-visible ships in slice 1) | pass |
| IX. GitHub Releases only | no publishing; the wheel carries the role as package data (Tier 2 check) | pass |

Re-checked after design: no violations; Complexity Tracking is empty.

## Project Structure

### Documentation (this feature)

```text
specs/032-browser-session/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── door.md
│   ├── editor-extension.md
│   ├── ide-artifacts.md
│   ├── cli.md                 (slice 2, design)
│   └── remo-host-protocol.md  (slice 2, design)
└── tasks.md
```

### Source Code (repository root)

```text
ansible/roles/ide/                       # slice 1, not included by any play yet
├── defaults/main.yml                    # versions, placeholder pins, download bases
├── tasks/main.yml                       # arch, pin checks, installs, helper, vsix
├── tasks/fetch_artifact.yml             # download + verify + unpack one artifact
├── templates/Caddyfile.j2               # the door (contracts/door.md)
└── files/
    ├── remo_ide_door.py                 # forward_auth, login, cookie, adopt, ctl
    ├── pack_vsix.py                     # deterministic offline vsix
    └── remo-terminals/                  # the extension
        ├── package.json
        ├── extension.js
        ├── sync.js
        ├── viewer.sh
        └── test/sync.test.js
ansible/roles/tmux/templates/remo-term.sh.j2   # busy N --print
tests/unit/test_ide_door.py
tests/unit/test_ide_extension.py
tests/unit/test_ide_pins.py
tests/unit/test_remo_term.py                   # busy --print
tests/ansible/test_ide_role.py
```

Slice 2 adds `src/remo_cli/cli/ide.py`, a transport helper in `core/`, the
`remo-host ide` operations and launcher under `roles/user_setup`, the role's
inclusion in the configure plays, and the docs.

**Structure Decision**: the existing layout; the editor's host parts are a
new role beside `tmux`, mirroring its pin and fetch pattern.

## Phases

- **Phase 0** (done): research.md R1–R14, with real runs of Caddy, the
  helper, OpenSSH forwarding, code-server and Chromium.
- **Phase 1** (done): data-model.md, contracts/, quickstart.md.
- **Phase 2**: tasks.md.

## Risks

| Risk | Mitigation |
| --- | --- |
| The pins cannot be computed here (no github.com egress) | placeholders refused by the role and by a unit test; T040 and its issue gate slice 2 |
| code-server keeps closed windows' terminal processes | `viewer.sh` watchdog (R7), tested |
| A container could swap its socket for a link | adoption by rename into a 0700 folder the container cannot see (R3), tested |
| Browser support beyond Chromium | Part B of quickstart.md, NOT RUN |
| Reference CLI cannot mount read-only | refused with a typed error; follow-up issue (R10) |

## Complexity Tracking

None.
