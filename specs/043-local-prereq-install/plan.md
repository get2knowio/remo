# Implementation Plan: Offer to install missing local prerequisites, with consent

**Branch**: `043-local-prereq-install` | **Date**: 2026-12-21 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/043-local-prereq-install/spec.md`

## Summary

`remo local check` and `remo local setup` keep detecting prerequisites exactly
as today, then classify every missing or too-old one as *offered* (the one
package manager remo chose carries it) or *advice*. The offered ones become one
command, shown and asked about once through spec 039's shared `confirm`
(default no, end of input declines), run in the foreground as an argument list
with the person's own terminal, and followed by a fresh detection in the same
run. Without a terminal, or with `--json` and no `--yes`, nothing is asked or
run. The per-platform package catalog moves out of `docs/local.md` into a new
`providers/local_packages.py`; the docs table is rendered from it and compared
by a test. A new typed error, `PrerequisiteInstallError`, carries a failed
command and its exit status. Both commands gain `--json`, `check` gains `--yes`.
No new runtime dependency, no registry or host-protocol change, remote hosts
untouched.

## Technical Context

**Language/Version**: Python 3.11–3.13.

**Primary Dependencies**: existing only — `click`; stdlib `subprocess`, `shlex`, `shutil`, `re`, `contextlib`.

**Storage**: none new. No file records a refusal (clarification 4).

**Testing**: pytest with fake runners and `PATH` shims (`tests/unit/providers/test_local.py` style); no real package manager, no network. ruff, mypy.

**Target Platform**: workstations — macOS (Homebrew), Linux (Homebrew, apt, dnf, pacman), WSL2 as Linux; native Windows gets advice only.

**Project Type**: CLI.

**Constraints**: never install without an explicit yes or `--yes`; no shell; no password handling; stdout purity under `--json`; behavior unchanged when nothing installable is missing.

**Scale/Scope**: eight prerequisites, four package managers.

## Seams verified in the code (main at `c5d4ff5`)

| Seam | Where | What this feature does with it |
|---|---|---|
| `remo local check` / `setup` wiring | `src/remo_cli/cli/local.py` (`check` returns 0/1 through `provider_command`; `setup --yes` already exists for `--allow-ssh-resume`) | `check` gains `--yes`, `--json`; `setup` gains `--json`; both move to `json_command`, which keeps `provider_command`'s text behavior. |
| Detection | `providers/local.py` `check_prerequisites()` → `list[Prerequisite]`, `_install_hint()` with the inline `_PACKAGES` table, `_linux_family()` from `OS_RELEASE_PATH`, `_tmux_prereq`, `_caddy_prereq`, `_container_engine` | Unchanged probing. `_PACKAGES`/`_install_hint` replaced by the catalog. `Prerequisite` gains `key` and `package` (defaults keep every existing positional constructor valid). |
| Setup gate | `providers/local.setup()` prints the table and raises `PreconditionError("required tools are missing: …")` before the play | The offer runs first; the old gate then runs on the (re-)detected results. |
| Consent caller that must NOT imply install | `cli/preconnect.run_tools_upgrade` calls `local.setup(assume_yes=True)` | New `install_yes` keyword, default `False`; preconnect leaves it unset (pinned by a test). |
| `local.env` / Caddy path | `setup()` computes `detect_caddy()`, `detect_tmux()`, `_tool_path_dirs()` after the gate and passes them to `local_setup.yml`, which writes `REMO_CADDY`, `REMO_PATH` | Ordering preserved: the install happens before these are computed, so a just-installed Caddy is recorded in the same run. |
| Shared confirmation | `core/output.confirm(prompt, default, *, yes_flag)`: EOF declines and names `yes_flag` on stderr | Used once, in `providers/local.offer_install`, with `yes_flag="--yes"`. |
| Confirmation audit | `tests/unit/test_confirm_audit.py` `REVIEWED` keyed by (file, enclosing function) | New row `("src/remo_cli/providers/local.py", "offer_install")`. |
| JSON boundary | `cli/_json.json_command`, `core/output.emit_json`, `json_error_document` | Reused; the CLI builds the combined report+error document itself for setup failures (FR-033). |
| Docs pinned by tests | No test pins `docs/local.md` today (only its link in `test_docs_support_matrix.py`); `test_docs_agents_parity.py` pins CLAUDE.md ≡ AGENTS.md; `test_docs_structure.py` pins the Project Structure tree | New `tests/unit/test_docs_local_prereqs.py`; Project Structure gains `providers/local_packages.py`. |
| Messages claiming "never installs" | `cli/ide.py` local refusal, `cli/local.py` setup help, `providers/local.py` docstrings, `docs/local.md` (×3), `docs/operator-handbook.md`, `docs/support-matrix.md` row | Amended. |

## Constitution Check

*GATE: passes before Phase 0; re-checked after Phase 1 (no change).*

| Principle | Status | How |
|---|---|---|
| I Layered architecture | PASS | `cli/local.py` stays Click wiring; logic in `providers/local.py` + new `providers/local_packages.py` (no Click, no `sys.exit`); the new error lives in `core/errors.py`. |
| II Providers declared | PASS | No provider type is involved; `local` is a pseudo-type and no core module learns a package manager or provider name. |
| III Typed errors | PASS | `PrerequisiteInstallError(OperationFailedError)` with `command` and `exit_status`; declined → `UserAbortedError` (exit 3); interrupt → `UserAbortedError`. |
| IV Generated contracts | N/A | No service shape changes. |
| V Ansible defaults | N/A | No playbook change. |
| VI Test every path | PASS | Each of: no manager, advice-only rows, non-TTY, `--json` without `--yes`, decline, EOF, yes, `--yes`, failure, not found, interrupt, still-missing after install, root, preconnect consent — its own test with a fake runner. |
| VII Idempotent | PASS | Nothing missing → no question and no change; a second run after a successful install is today's no-op. |
| VIII Docs reflect reality | PASS | Docs table generated from the catalog and tested; README, automation, support matrix, handbook, CLAUDE.md/AGENTS.md in the same change. |
| IX Releases | PASS | No packaging change. |

## Module map

```text
src/remo_cli/
├── cli/
│   ├── local.py             # EDIT check: --yes, --json; setup: --json (refuses with -v); json_command; JSON documents
│   ├── ide.py               # EDIT local refusal no longer says "remo never installs it"
│   └── preconnect.py        # (unchanged; pinned by a test: install_yes is not passed)
├── providers/
│   ├── local_packages.py    # NEW catalog (Tool → package per manager | advice), manager detection, command building, docs table render, foreground runner
│   └── local.py             # EDIT Prerequisite.key/.package; hints from the catalog; offer_install() (the one confirm); InstallReport; setup(install_yes=, interactive=, json_output=, runner=)
└── core/
    └── errors.py            # EDIT PrerequisiteInstallError
docs/local.md                # EDIT generated table between markers; consent wording
tests/unit/
├── providers/test_local_packages.py   # NEW
├── providers/test_local_install_offer.py  # NEW
├── cli/test_local_cmd.py   # EDIT --yes/--json
├── test_docs_local_prereqs.py          # NEW docs ≡ code
└── test_confirm_audit.py   # EDIT new site
```

Flow (setup, text mode):

```text
check_prerequisites() ──► plan (manager, offered, advice)
    │ nothing offered ─────────────────────────────► old gate (unchanged)
    ▼
print table + "remo can install … with Homebrew:\n    brew install caddy fzf"
    │ install_yes ──► run   │ --json ──► not_asked   │ no TTY ──► not_asked (print)   │ TTY ──► confirm()
    ▼                                                                                        │ no/EOF ──► declined
run(argv) foreground ── exit≠0 ──► PrerequisiteInstallError (nothing registered)
    ▼ exit 0
check_prerequisites() again ──► old gate on the new results
    (required missing: declined → UserAbortedError 3; otherwise PreconditionError 1)
    ▼
play + register (unchanged)
```

## Complexity Tracking

No constitution violation to justify.
