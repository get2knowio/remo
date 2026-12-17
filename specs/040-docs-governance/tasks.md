# Tasks: Documentation, Support Matrix and Repository Governance

**Input**: `specs/040-docs-governance/` (spec, plan, research, data-model, contracts)

**Tests**: required by the spec (FR-014, FR-022, FR-041, FR-042, FR-045,
SC-001..SC-005) and Constitution VI/VIII; each test is written with its doc
and includes a negative case on an in-memory fixture.

Format: `- [ ] Tnnn [P?] [USn?] description (path)`.

## Phase 1: Setup

- [X] T001 Record the baseline on origin/main for the docs and governance test files touched later (`pytest tests/unit/test_docs_*.py tests/unit/test_release_workflows.py tests/unit/test_required_checks_contract.py tests/unit/test_dependabot_config.py`) (specs/040-docs-governance/evidence.md)

## Phase 2: Foundational

- [X] T002 Shared Markdown helpers for tests: GitHub heading slug, relative-link extraction and resolution (path + anchor), `remo` command extraction from bash blocks (tests/unit/_docs_helpers.py)
- [X] T003 [P] Tests for the helpers, including a missing path, a missing anchor and an external link that is skipped (tests/unit/test_docs_helpers.py)

## Phase 3: US1 — support matrix (P1)

- [X] T010 [US1] Write the matrix: workstation, hosts, engine/runtime, providers, transports, Python, optional components; status definitions; every row's evidence per contracts/support-matrix.md (docs/support-matrix.md)
- [X] T011 [US1] "Versions and compatibility": host protocol range, mismatch symptom and fix (`remo doctor`, host upgrade), capability flags, migration guide list (docs/support-matrix.md)
- [X] T012 [P] [US1] Matrix test: area headings, table header, status vocabulary, evidence tokens resolve (links, anchors, `lane:` job ids), Supported/Unverified rules, Windows rows, IDE rule against the Click tree, protocol range from `SUPPORTED_PROTOCOL_RANGE`, migration links; negative cases on synthetic tables (tests/unit/test_docs_support_matrix.py)
- [X] T013 [US1] Link the matrix from README (intro + Choose Your Platform), docs/install.md, docs/getting-started.md, docs/transports.md, and test the four links exist (README.md, docs/*.md, tests/unit/test_docs_support_matrix.py)

## Phase 4: US2 — docs match the candidate (P1)

- [X] T020 [US2] README: intro states tmux sessions as current and the IDE as planned; web section becomes a short legacy notice with the removal policy; troubleshooting starts with `remo doctor`; uninstall matches uv/pipx (README.md)
- [X] T021 [US2] One canonical removal-policy sentence in README, docs/web-session-interface.md and CONTRIBUTING.md (docs/web-session-interface.md, CONTRIBUTING.md)
- [X] T022 [P] [US2] Test: removal policy sentence present in all three; README web section has no feature-pitch phrases and is short; no public page outside the console guide and feature history describes the browser terminal as new (tests/unit/test_docs_public_hygiene.py)
- [X] T023 [US2] Bring AGENTS.md in line with CLAUDE.md outside the speckit block; document the rule (AGENTS.md, docs/maintaining-claude-md.md)
- [X] T024 [P] [US2] Test: CLAUDE.md and AGENTS.md identical outside `<!-- SPECKIT START -->…<!-- SPECKIT END -->`; negative case (tests/unit/test_docs_agents_parity.py)
- [X] T025 [US2] Feature-history entry for 040 (docs/feature-history.md) and the CLAUDE.md/AGENTS.md Recent Changes / plan pointer (CLAUDE.md, AGENTS.md)

## Phase 5: US3 — operator handbook (P2)

- [X] T030 [US3] Write the handbook: twelve topic sections (FR-020), each a short rule plus links to the authoritative section (docs/operator-handbook.md)
- [X] T031 [P] [US3] Test: required headings, every relative link and anchor resolves (handbook, matrix, governance, CONTRIBUTING, README) (tests/unit/test_docs_handbook.py)
- [X] T032 [US3] Generalise the getting-started command checker to the handbook and the matrix (tests/unit/test_docs_getting_started.py)
- [X] T033 [US3] Link the handbook from README and getting-started (README.md, docs/getting-started.md)

## Phase 6: US4 — contributor guide and templates (P2)

- [X] T040 [US4] CONTRIBUTING: provider contract and entry point, generated types, test as CI does (core vs plugins, sshd fixture, Tier 2, frontend), reproducing an issue, governance pointer (CONTRIBUTING.md)
- [X] T041 [P] [US4] Issue forms and config, PR template (.github/ISSUE_TEMPLATE/bug_report.yml, feature_request.yml, config.yml, .github/pull_request_template.md)
- [X] T042 [P] [US4] Test: forms parse, required fields (version, workstation OS, host kind/provider, steps, expected/actual), blank issues disabled, security contact link points at private reporting, PR template lists the gates; CONTRIBUTING has the four sections (tests/unit/test_github_templates.py)

## Phase 7: US5 — governance (P2)

- [X] T050 [US5] Pin `actions/create-github-app-token` and `googleapis/release-please-action` to commit SHAs with version comments (.github/workflows/release-please.yml)
- [X] T051 [P] [US5] Repo-wide test: every external `uses:` in workflows and composite actions is a 40-hex SHA; negative case (tests/unit/test_actions_pinned.py)
- [X] T052 [US5] Untrack `.maverick/checkpoints/` and ignore it (.gitignore)
- [X] T053 [P] [US5] Test: no tracked path matches tool-state patterns (`.maverick/checkpoints/`, `.env`, private-key names); negative case (tests/unit/test_tracked_state.py)
- [X] T054 [US5] Governance policy page; link it from SECURITY.md and CONTRIBUTING (docs/governance.md, SECURITY.md)
- [X] T055 [US5] Public-hygiene test: new docs carry no private-workspace links or account identifiers; governance page names `.github/required-checks.json` and the private reporting route (tests/unit/test_docs_public_hygiene.py)
- [X] T056 [US5] Governance audit table (32 catalog checks + repository checks) and secret-history scan result (specs/040-docs-governance/evidence.md)
- [X] T057 [US5] File settings issues (private vulnerability reporting; release tag ruleset; Dependabot security updates + alert check; repository metadata/features + token-permission check) via REST (GitHub)
- [X] T058 [US5] File deferred-work issues (Docker base image digests; Conventional Commits PR-title check; stale `maverick.yaml`) via REST (GitHub)

## Phase 8: US6 — reconciliation and ledger (P3)

- [X] T060 [US6] Anchor-issue reconciliation table (#71, #93, #94, #52, #207, #217, #278) and prior-spec links (specs/040-docs-governance/evidence.md)

## Phase 9: Polish and verification

- [X] T070 Build wheels, run `scripts/check_plugin_wheels.sh`, install into a clean venv, resolve every documented command in the installed CLI; run Tier 2 locally (specs/040-docs-governance/evidence.md)
- [X] T071 Run targeted tests, the docs gates, the release/workflow tests and the core suite; compare failures with origin/main (specs/040-docs-governance/evidence.md)
- [X] T072 Self-review against spec and constitution; fix confirmed defects (all touched files)

## Dependencies

- T002 before T012, T031, T032.
- T010/T011 before T012; T030 before T031/T032.
- T050 before T051; T052 before T053.
- T056 needs T050–T053 results; T057/T058 before T056 is final (issue numbers).
- Phase 9 last.
