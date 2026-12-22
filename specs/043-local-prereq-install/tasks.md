---

description: "Tasks for spec 043: offer to install missing local prerequisites, with consent"
---

# Tasks: Offer to install missing local prerequisites, with consent

**Input**: Design documents from `specs/043-local-prereq-install/`

**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md),
[data-model.md](data-model.md), [contracts/cli-local.md](contracts/cli-local.md), [quickstart.md](quickstart.md)

**Tests**: Required. Constitution VI and FR-041: every skip, decline and failure path is
tested with the package manager faked; no test touches the network or a real package manager.

**Labels**: `[P]` parallelizable (different files, no dependency on an unfinished task);
`[USn]` user story; **`[OWNER]`** = run by the owner on a real machine. The implementing agent
does not run an `[OWNER]` task, leaves it unchecked and records it as NOT RUN in
`specs/043-local-prereq-install/evidence.md`.

**Gates after every phase**: `uv run ruff check src/remo_cli plugins`, `uv run mypy src`,
targeted pytest files.

## Phase 1: Setup

- [X] T001 [P] Add `PrerequisiteInstallError(OperationFailedError)` with `command: list[str]` and `exit_status: int` to `src/remo_cli/core/errors.py` (data-model.md "Typed error"), with a test of its exit code, attributes and message in `tests/unit/core/test_errors.py`.

## Phase 2: Foundational — the catalog (blocks every user story)

- [X] T002 Tests first in `tests/unit/providers/test_local_packages.py`: manager detection (brew on PATH wins on Darwin and Linux; Linux family apt/dnf/pacman only when its program is on PATH; none for unknown distro, native Windows, macOS without brew); `install_argv` for each manager with and without assume-yes, as root (no `sudo`), and package de-duplication/order; every catalog package matches the plain-name pattern; `package_for` returns `None` for the engine everywhere, the devcontainer runtime outside Homebrew, Caddy through apt, tmux through apt on Debian 12 / Ubuntu 22.04 / a jammy-based derivative, and a package on Debian 13 / Ubuntu 24.04; `hint_for` returns the single-package command, the advice text, or the fallback URL; `run_install` passes the argv list (no shell), redirects stdout to fd 2 only when asked, maps `FileNotFoundError` to 127 and `PermissionError` to 126.
- [X] T003 Implement `src/remo_cli/providers/local_packages.py` per data-model.md (Manager, CatalogEntry, CATALOG, `detect_manager`, `hint_manager`, `package_for`, `hint_for`, `install_argv`, `display`, `render_docs_table`, `run_install`), moving the `_PACKAGES` table and the hint logic out of `providers/local.py`.

## Phase 3: User Story 1 — Install what is missing during setup (P1) 🎯 MVP

**Goal**: setup shows one command, asks once, installs on yes, re-detects and finishes.

**Independent test**: spec.md User Story 1.

- [X] T004 [US1] Tests first in `tests/unit/providers/test_local_install_offer.py` (fake runner, `interactive=True`, `confirm` answered through `input` monkeypatch): yes → one runner call with `brew install fzf caddy`, re-detection, `outcome == "installed"`, the local host registered; no → zero runner calls, `UserAbortedError` (exit 3) naming fzf and the command, nothing registered; EOF → same as no, and stderr names `--yes`; optional-only + no → setup continues and says what was skipped; failure (exit 1) → `PrerequisiteInstallError` naming the command and status, play not run, nothing registered; runner raises `KeyboardInterrupt` → `UserAbortedError`, nothing registered; still missing after a successful install → action `still_missing` and setup stops with `PreconditionError`; nothing offered → no question and the old behavior; a just-installed Caddy reaches the play vars (`remo_local_caddy`).
- [X] T005 [US1] Extend `Prerequisite` with `key` and `package` (defaults keep positional constructors valid) and fill them in `check_prerequisites()` from the catalog; replace `_install_hint` with `local_packages.hint_for`.
- [X] T006 [US1] Implement `InstallReport`, `plan_install`, `offer_install` (the single `confirm` call, `yes_flag="--yes"`) and `require_prerequisites` in `src/remo_cli/providers/local.py`; make `setup()` run the offer first (new keywords `install_yes=False`, `interactive=None`, `json_output=False`, `runner=None`, `prerequisites=None`) and keep the play/registration path unchanged.
- [X] T007 [US1] Add the site `("src/remo_cli/providers/local.py", "offer_install")` to `REVIEWED` in `tests/unit/test_confirm_audit.py` with `yes_flag` expected true.
- [X] T008 [P] [US1] Test in `tests/unit/cli/test_preconnect.py` that `run_tools_upgrade` on a local host calls `local.setup` without `install_yes` (consent for the upgrade is not consent to install).

## Phase 4: User Story 2 — `remo local check` offers the same install (P1)

- [X] T009 [US2] Tests in `tests/unit/cli/test_local_cmd.py`: `check --yes` forwards `install_yes`; on a terminal yes → table printed twice with "Checking again..." and exit 0; declined → exit 1 when a required tool is missing, 0 when only optional; failure → exit 1 with the command and status; nothing offered → output identical to before.
- [X] T010 [US2] Implement `check [--yes] [--json]` in `src/remo_cli/cli/local.py` on `json_command`, calling `provider.check_with_offer(...)` (detect → print table → offer → re-detect → table) and returning 0/1.

## Phase 5: User Story 3 — No terminal, scripts and JSON (P1)

- [X] T011 [US3] Tests: no terminal and no `--yes` → zero runner calls, the command printed, setup exit 1 with today's text, check exit as today; `--yes` without a terminal → one call with `-y`/`--noconfirm`; `--json` without `--yes` on a terminal → no prompt, `outcome: not_asked`, actions `offered`; `--json --yes` → runner asked to send stdout to stderr and stdout parses as one document; setup `--json` failure (missing required, failed install) → one document with `error` plus the report, non-zero exit; `setup --json -v` → exit 2; every `--json` stdout is exactly one document.
- [X] T012 [US3] Implement `--json` on `check` and `setup` in `src/remo_cli/cli/local.py` (provider calls inside `redirect_stdout(sys.stderr)`, documents per contracts/cli-local.md, `local_host` from a new `providers/local.local_host_summary()`), and the `json_output` path in `providers/local.py` (no prompt; ssh-resume treated as non-interactive).

## Phase 6: User Story 4 — Advice for what remo will not install (P2)

- [X] T013 [US4] Tests in `tests/unit/providers/test_local_install_offer.py`: macOS without brew → nothing offered, hint names Homebrew; Debian 12 with apt → tmux advice, fzf offered; missing engine → advice and never in the batch; Linux without Homebrew and no deacon → devcontainer runtime advice.
- [X] T014 [US4] Make sure `plan_install` routes those rows to advice and the offer text lists them under "Install by hand:".

## Phase 7: User Story 5 — One table in the code and the docs (P2)

- [X] T015 [US5] Test `tests/unit/test_docs_local_prereqs.py`: the block between `<!-- local-prereqs:start -->` and `<!-- local-prereqs:end -->` in `docs/local.md` equals `render_docs_table()`; the failure message prints the expected block.
- [X] T016 [US5] Replace the hand-written table in `docs/local.md` with the rendered one between the markers.

## Phase 8: Polish & cross-cutting

- [X] T017 [P] Docs: `docs/local.md` (consent wording, install offer, `--yes`/`--json`, Browser editor section, troubleshooting), `README.md` (local commands), `docs/automation.md` (JSON commands and documents, confirmation list), `docs/support-matrix.md` (Caddy row wording), `docs/operator-handbook.md` (local provisioning), `cli/ide.py` local refusal text, `cli/local.py` help, `providers/local.py` docstrings.
- [X] T018 CLAUDE.md and AGENTS.md (identical except the SPECKIT block): Project Structure gains `providers/local_packages.py`, `providers/local.py` and `cli/local.py` descriptions updated; Recent Changes gains 043 and moves the oldest of the three (032) to `docs/feature-history.md`; the SPECKIT block points at this plan.
- [X] T019 Adversarial self-review of the whole diff (consent bypass, sudo/password handling, injection in package names, docs drift, non-TTY, `--json` purity, Windows/WSL); fix confirmed defects with tests.
- [X] T020 Full gates: `tests/unit/cli`, `tests/unit/providers`, docs/architecture/confirm-audit tests, ruff check, ruff format --check, mypy; record results in `specs/043-local-prereq-install/evidence.md`.
- [ ] T021 [OWNER] quickstart.md owner checks 1–6 on macOS, Debian/Ubuntu, Fedora and Arch; record in evidence.md.

## Dependencies

T001 → T006; T002 → T003 → T005 → T006 → (T007, T009–T014); T015 → T016; T017–T018 after T012; T019 → T020.

## Deferred Work

- [X] T022 [Deferral] Use `brew upgrade` for a too-old tool that Homebrew itself installed (research R6 backstop)
  - **Decision**: `brew install` of an outdated formula exits 0 without upgrading; the re-detection reports `still_missing`.
  - **Rationale**: needs a per-formula ownership check (`brew list --versions`) beyond this spec's scope.
  - **Acceptance**: an outdated Homebrew tmux or Caddy is offered as `brew upgrade NAME` and is present after a yes.
  - **Done**: `local._too_old` offers `brew upgrade` when `brew list --versions` shows the formula; `offer_install` runs it after the install batch under one yes (`tests/unit/providers/test_local.py::TestTooOldThroughHomebrew`, `test_local_install_offer.py::TestHomebrewUpgrade`).
- [X] T023 [Deferral] `core/ansible_runner._ensure_collections` calls `sys.exit(1)` on a Galaxy failure, which bypasses `--json`'s error document (pre-existing for every play-running command).
  - **Acceptance**: it raises a typed error and `remo local setup --json` prints the error document.
  - **Done**: `_ensure_collections` raises `core/errors.AnsibleCollectionsError` (exit 1, no marker written); `tests/unit/cli/test_local_cmd.py::TestCollectionsInstallFailure` covers text and `--json`.
