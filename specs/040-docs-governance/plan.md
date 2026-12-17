# Implementation Plan: Documentation, Support Matrix and Repository Governance

**Branch**: `040-docs-governance` | **Date**: 2026-12-17 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/040-docs-governance/spec.md`

## Summary

A documentation-and-governance change with no product behavior change:

1. **Support matrix** — new `docs/support-matrix.md`: one table per area
   (workstation, host, engine/runtime, provider, transport, Python, optional
   components) with a fixed status vocabulary and an evidence cell using three
   checkable token kinds: repository links, `lane:<workflow>#<job>` tokens and
   issue numbers. A "Versions and compatibility" section states the host
   protocol range the client accepts (`core/remo_host_client.SUPPORTED_PROTOCOL_RANGE`)
   and lists every migration guide. A test parses the page.
2. **Docs reconciliation** — README intro, web section (legacy notice only),
   troubleshooting (`remo doctor` first), uninstall (uv or pipx);
   `docs/web-session-interface.md` and CONTRIBUTING agree on the removal
   policy; links to the matrix from README, install, getting-started and
   transports; `AGENTS.md` brought in line with `CLAUDE.md` outside the
   speckit-managed block, with a test; feature-history entry.
3. **Operator handbook** — new `docs/operator-handbook.md`, twelve short
   topic sections linking to authoritative sections.
4. **Contributor guide** — CONTRIBUTING gains provider contract/entry point,
   generated types, "test as CI does" and "reproduce an issue" sections;
   `.github/ISSUE_TEMPLATE/{bug_report,feature_request}.yml`, `config.yml`
   (blank issues off, security contact link) and
   `.github/pull_request_template.md`.
5. **Governance** — new `docs/governance.md`; pin the two tag-referenced
   actions in `release-please.yml` to commit SHAs; repo-wide pin test;
   untrack `.maverick/checkpoints/` and ignore it, with a tracked-state test;
   audit recorded in `evidence.md`; settings changes filed as issues.
6. **Ledger** — `evidence.md`: environment, commands, the governance audit,
   the secret-history scan result, the anchor-issue reconciliation table,
   NOT RUN items with issues.

## Technical Context

**Language/Version**: Markdown docs; Python 3.11–3.13 for tests (pytest);
GitHub Actions YAML.

**Primary Dependencies**: none new. Tests use `pyyaml` (already a test
dependency, used by `tests/unit/test_docs_examples.py`) and the Click tree
(`remo_cli.cli.main.cli`, as `test_docs_getting_started.py` does).

**Storage**: N/A.

**Testing**: pytest unit tests under `tests/unit/` (`test_docs_*` naming so
they run with the docs gate): `test_docs_support_matrix.py`,
`test_docs_handbook.py`, `test_docs_agents_parity.py`,
`test_docs_public_hygiene.py`, `test_github_templates.py`,
`test_actions_pinned.py`, `test_tracked_state.py`. The existing
`test_docs_getting_started.py` command checker is generalised to also read the
handbook.

**Target Platform**: repository documentation and CI configuration.

**Project Type**: CLI repository (docs + governance).

**Performance Goals**: tests are hermetic and fast (no network; the only
subprocess is `git ls-files`).

**Constraints**: product-neutral public wording; no private workspace links;
no model identifiers; no GitHub setting changed; no history rewrite.

**Scale/Scope**: 3 new docs, ~10 edited docs, 4 template files, 7 test files,
one workflow edit, one untracked directory.

## Grounding (verified against the tree at `2609694`)

| Claim the docs will make | Where it is true |
|---|---|
| Client accepts host protocol 1..1 | `src/remo_cli/core/remo_host_client.py:82` `SUPPORTED_PROTOCOL_RANGE = (1, 1)`; a mismatch is `remo doctor`'s `…protocol` check (`core/diagnostics.py:595`) |
| Host reports `tmux` and `zellij` flags in capabilities v1 | `ansible/roles/user_setup/templates/remo-host.sh.j2:150` |
| Native Windows refused at first command | `tests/unit/cli/test_platform_gate.py`; installer refuses Git Bash/MSYS2/Cygwin (`docs/install.md` Notes) |
| Remote hosts must be Debian/Ubuntu; Ubuntu 24.04 is every provider's default image | README "Register an SSH-reachable host"; `ansible/roles/incus_container/defaults/main.yml`, `proxmox_container/defaults/main.yml`, `docs/hetzner.md`, `docs/ec2.md` |
| Incus lane runs on every PR, incl. devcontainer project, PTY shell, `-L`, `cp`, snapshots | `.github/workflows/smoke-test.yml` job `incus` |
| EC2 and Hetzner lanes are push/schedule/dispatch only (paid) | `smoke-test.yml` jobs `aws`, `hetzner` (`if: … != 'pull_request'`) |
| Proxmox has no CI lane | `docs/providers.md` "Provider and verb support"; 036 evidence "Proxmox" |
| Tier 2 install runs on ubuntu-latest and macos-latest | `ci.yml` job `tier2-install`; `.github/required-checks.json` |
| macOS host scripts run on BSD userland in CI; live macOS `remo shell local` NOT RUN | `ci.yml` job `host-scripts-macos`; #278 |
| macOS `-L`/`cp` NOT RUN | #332 |
| WSL2 Tier 2 NOT RUN | #342 |
| SSM connector is preview, verified once before tmux | `docs/ssm-connector.md#what-has-been-verified`; #207, #331 |
| `remo ide` not built | Click tree has no `ide` command; #335, #336, #337 |
| deacon default, nested overlayfs not verified | `docs/nested-overlayfs.md`; #216, #217 |
| Python 3.11–3.13 tested; 3.14 only in the image | `ci.yml` matrices; `pyproject.toml` classifiers; `Dockerfile` |
| Ruleset on `main` requires 7 checks; `required-checks.json` lists 20 for PRs | `gh api repos/…/rulesets/19921639` (read 2026-12-17); tracked by #93 |
| Two actions tag-pinned | `.github/workflows/release-please.yml:47,52` |
| `.maverick/checkpoints/*.json` tracked since `40b4ce4` | `git ls-files .maverick` |
| Private vulnerability reporting disabled; SECURITY.md sends reporters to it | `gh api repos/…/private-vulnerability-reporting` → `{"enabled": false}`; `SECURITY.md` "Reporting a Vulnerability" |
| No tag ruleset | `gh api repos/…/rulesets` lists only `main protection` (branch target) |

## Constitution Check

| Principle | Effect of this change | Status |
|---|---|---|
| I Layering | No `src/` change | PASS |
| II Providers declared | Docs only; no type literal added to core | PASS |
| III Typed errors | No code path | PASS (N/A) |
| IV Generated contracts | Docs point at the generator; no artifact edited | PASS |
| V Ansible `default()` | No Ansible change | PASS (N/A) |
| VI Every skip/fail path tested | Each new test has a negative case (unknown status, missing path, unpinned ref, tracked state, private link) built from an in-memory fixture | PASS |
| VII Idempotent | N/A | PASS |
| VIII Docs reflect reality, CI proves it | The point of the change; every mechanical claim gets a test; the deprecation states its removal-release rule | PASS |
| IX Releases via GitHub only | Docs restate it; nothing published | PASS |

No violations; Complexity Tracking empty. Re-checked after Phase 1: unchanged.

## Project Structure

### Documentation (this feature)

```text
specs/040-docs-governance/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── evidence.md            # readiness ledger (FR-043, FR-050), filled at implementation
├── contracts/
│   ├── support-matrix.md  # page format the test enforces
│   └── governance-audit.md
├── checklists/requirements.md
└── tasks.md
```

### Source Code (repository root)

```text
docs/
├── support-matrix.md        # NEW
├── operator-handbook.md     # NEW
├── governance.md            # NEW
├── web-session-interface.md # removal policy wording
├── install.md, getting-started.md, transports.md   # link to the matrix
├── maintaining-claude-md.md # AGENTS.md parity rule
└── feature-history.md       # entry
README.md, CONTRIBUTING.md, AGENTS.md, CLAUDE.md, SECURITY.md (link to governance)
.github/
├── ISSUE_TEMPLATE/{bug_report.yml,feature_request.yml,config.yml}   # NEW
├── pull_request_template.md                                        # NEW
└── workflows/release-please.yml                                    # SHA pins
.gitignore                    # .maverick/checkpoints/
tests/unit/
├── _docs_helpers.py              # NEW shared slug/link/command helpers
├── test_docs_helpers.py          # NEW
├── test_docs_support_matrix.py   # NEW
├── test_docs_handbook.py         # NEW
├── test_docs_agents_parity.py    # NEW
├── test_docs_public_hygiene.py   # NEW
├── test_github_templates.py      # NEW
├── test_actions_pinned.py        # NEW
├── test_tracked_state.py         # NEW
└── test_docs_getting_started.py  # generalised to the handbook
```

**Structure Decision**: docs under `docs/`, tests under `tests/unit/` with the
existing `test_docs_*` convention. No `src/` change, so the Project Structure
diagrams need no edit.

## Complexity Tracking

None.
