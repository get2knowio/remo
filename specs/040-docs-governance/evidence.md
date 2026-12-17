# Evidence: 040 Documentation, support matrix and repository governance

Readiness ledger for spec 040 (FR-043, FR-050). Branch `040-docs-governance`,
based on `origin/main` `2609694bf429d079248e8b30bc92016ce949193b`. All work was
uncommitted at the time of writing; the coordinator commits. Remote CI on the
pull request is the authority; this file records what ran locally and what
did not run at all.

## Environment

| Item | Value |
|---|---|
| OS | Linux 6.18 container, x86-64, running as root |
| Python | 3.13.18 (uv-managed venv) |
| uv | 0.11.32 |
| git | 2.43.0 |
| GitHub access | read-only REST through a proxy that refuses the Actions settings paths (`/actions/permissions*`) and `/vulnerability-alerts` |
| Docker, cloud accounts, macOS, Windows | none |

## Requirement → evidence

| Area | Requirements | Evidence |
|---|---|---|
| Support matrix | FR-001..FR-006 | `docs/support-matrix.md`; `tests/unit/test_docs_support_matrix.py` (every row's status and evidence, lanes exist, Supported/Unverified rules, Windows rows, IDE rule against the Click tree, entry-point links, negative cases) |
| Compatibility and migrations | FR-010 | `docs/support-matrix.md#versions-and-compatibility`; `test_protocol_statement_matches_the_client` imports `SUPPORTED_PROTOCOL_RANGE`; `test_every_migration_guide_is_linked` |
| Web console honesty and removal policy | FR-011, FR-012 | README web section, `docs/web-session-interface.md`, CONTRIBUTING, matrix; `tests/unit/test_docs_public_hygiene.py` (same policy sentence in four places, every public page that mentions the console labels it, README section short and not a pitch) |
| README intro, troubleshooting, uninstall | FR-013 | README; `test_readme_intro_does_not_present_an_ide_as_available` |
| CLAUDE.md / AGENTS.md | FR-014 | `AGENTS.md` regenerated from `CLAUDE.md`; `tests/unit/test_docs_agents_parity.py`; rule in `docs/maintaining-claude-md.md` |
| Feature history | FR-015 | `docs/feature-history.md` (040 entry; 037 entry moved there when it left `CLAUDE.md`'s newest three) |
| Operator handbook | FR-020..FR-022 | `docs/operator-handbook.md`; `tests/unit/test_docs_handbook.py` (twelve topics, each links out, relative links and anchors resolve across eleven pages); `tests/unit/test_docs_getting_started.py` now also resolves every `remo` command in the handbook and matrix |
| Contributor guide and templates | FR-030, FR-031 | CONTRIBUTING (four new sections); `.github/ISSUE_TEMPLATE/{bug_report,feature_request,config}.yml`, `.github/pull_request_template.md`; `tests/unit/test_github_templates.py` |
| Governance policy | FR-040 | `docs/governance.md`, linked from SECURITY.md and CONTRIBUTING |
| Pinned actions | FR-041 | `.github/workflows/release-please.yml` (two actions pinned); `tests/unit/test_actions_pinned.py` (all 12 workflows and the composite action; fails on the `origin/main` version of `release-please.yml` with both references named) |
| Tracked state | FR-042 | `.maverick/checkpoints/` removed from the tree and ignored; `tests/unit/test_tracked_state.py` |
| Audit, scan, settings issues | FR-043, FR-044 | below |
| No private material | FR-045 | `test_new_pages_carry_no_private_material` |
| Deferred work as issues | FR-051 | #360–#364; no TODO added to any file |
| Shared helpers | — | `tests/unit/_docs_helpers.py`, `tests/unit/test_docs_helpers.py` |

## Governance audit (2026-12-17)

The organization governance tool's 32-check catalog, evaluated by hand from
the repository tree and the read-only REST API, plus repository-specific
checks. The tool itself was **NOT RUN** against this repository (it needs its
own installation and a GitHub App connection).

| Check | Observed | Result | Remedy |
|---|---|---|---|
| branch_protection | ruleset `main protection` active on the default branch: pull request required, deletion and non-fast-forward blocked, 7 required status checks | PASS | — |
| codeowners | `.github/CODEOWNERS` | PASS | — |
| default_branch | `main` | PASS | — |
| signed_commits | not required by the ruleset | FAIL (policy) | owner decision, #359 |
| license | `LICENSE` | PASS | — |
| readme | `README.md` | PASS | — |
| description | `description: null`, `topics: []` | FAIL | #359 |
| templates | none before this change | FAIL → fixed | T041 |
| contributing | `CONTRIBUTING.md` | PASS | — |
| release_please | `release-please-config.json`, `release-please.yml` | PASS | — |
| conventional | no PR-title or commit-message check | FAIL | #361 |
| changelog | `CHANGELOG.md`, maintained by release-please | PASS | — |
| release_health | latest stable `v4.4.2` published 2026-10-04 with no assets; `main` has moved on since | FAIL | #347 (first release through the new pipeline) |
| ci_workflow_green | check runs on `2609694`: 22 success, 1 failure (`aws` paid smoke) | FAIL (paid lane) | #364 |
| ci_tests_on_pr | `ci.yml`, `codeql.yml`, `dependency-review.yml`, Incus smoke run on `pull_request` | PASS | — |
| signed_releases | `release.yml` creates build-provenance attestations; the latest stable predates that pipeline | PASS (workflow) | #347 for a release that carries them |
| security_md | `SECURITY.md` | PASS | — |
| secret_scanning | secret scanning and push protection `enabled` | PASS | — |
| code_scanning | `codeql.yml` (python, javascript-typescript) | PASS | — |
| two_fa | organization setting, not readable here | NOT VERIFIED | recorded done in #71 |
| workflow_permissions | every workflow declares top-level `permissions:`; the repository default could not be read (`/actions/permissions/workflow` refused) | NOT VERIFIED | #359 |
| dangerous_workflow | no `pull_request_target` or `workflow_run`; `inputs.*` reach shell only through `env:` | PASS | — |
| dependabot_alerts | not readable here (`/vulnerability-alerts` refused) | NOT VERIFIED | #358 |
| dependabot_security_updates | `disabled` | FAIL | #358 |
| dependabot_updates | `.github/dependabot.yml`: uv, github-actions (incl. the composite action), docker | PASS | — |
| cooldown (≥ 7 days) | 7 days on all three ecosystems | PASS | — |
| lockfile | `uv.lock`, `frontend/package-lock.json` | PASS | — |
| dep_review | `dependency-review.yml` | PASS | — |
| actions_pinned_sha | 2 tag-pinned references in `release-please.yml` | FAIL → fixed | T050, T051 |
| sbom | CycloneDX SBOM built and attested by the release workflow | PASS | — |
| binary_artifacts | no compiled or archive files tracked | PASS | — |
| pinned_deps | `FROM python:3.14-slim`, `node:24-slim` without digests | FAIL | #360 |
| *Release tag protection* | no tag ruleset (`v*`, `rc-*`, `tmux-*` unprotected) | FAIL | #357 |
| *Private vulnerability reporting* | `{"enabled": false}` while SECURITY.md sends reporters to it | FAIL | #356 |
| *Ruleset vs `.github/required-checks.json`* | ruleset requires 7 of the 20 `pull_request` checks (missing: both plugin suites ×3, Tier 2 ×2, host scripts macOS, fish, CodeQL ×2, dependency review); auto-merge off | FAIL | #93 (already open; its check list predates the file) |
| *Tracked tool state* | `.maverick/checkpoints/*.json` (3 files) tracked since `40b4ce4` | FAIL → fixed | T052, T053 |
| *Tool configuration* | `maverick.yaml` names a missing `site.yml` and a model identifier | FAIL | #362 |
| *Secret history* | see below | PASS | — |

## Secret and history review

- **Tool**: `detect-secrets` 1.5.0 (`scan --all-files`). gitleaks could not be
  fetched in this environment.
- **Scope**: every blob reachable from any ref (`git rev-list --all --objects`,
  497 commits, 3,927 blobs; 3,854 scanned after excluding images, fonts and
  lockfiles). Working tree and history alike.
- **Result**: 71 blobs with 259 hits. Every high-signal hit (private key,
  cloud access key, chat token, secret keyword) is a deliberate synthetic
  fixture in a redaction or diagnostics test, a placeholder in `.env.example`
  or `docker/compose.example.yml`, or a code identifier. The entropy hits are
  content digests (tool manifests, Ansible checksum defaults), canned host-key
  test data and inline assets of a frozen design mockup. **No live credential
  found; no revocation or history change needed.**
- No history was rewritten. Removing `.maverick/checkpoints/` is an ordinary
  deletion in the next commit; the files contained run state only (no
  credentials, no personal paths).

## Issues filed by this change

| Issue | Kind | Subject |
|---|---|---|
| #356 | settings | Enable private vulnerability reporting |
| #357 | settings | Tag ruleset for `v*`, `rc-*`, `tmux-*` |
| #358 | settings | Dependabot security updates; confirm alerts |
| #359 | settings | Description/topics, wiki, Discussions decision, token-permission check, signed-commit decision |
| #360 | deferred | Pin Docker base images by digest |
| #361 | deferred | Conventional Commit PR-title check |
| #362 | deferred | Stale `maverick.yaml` |
| #363 | deferred | Qualify the Unverified matrix rows (Ubuntu 22.04/Debian 12 images, arm64 hosts and workstations, Python 3.14) |
| #364 | finding | Paid EC2 smoke lane intermittent on `main` |

No setting, ruleset, label or issue state was changed.

## Anchor issues and prior specs

| Issue | State (2026-12-17) | Evidence now | Recommended owner action |
|---|---|---|---|
| #71 | open, every checkbox ticked | ruleset exists; secret scanning and push protection on; CodeQL workflow present; token default NOT VERIFIED here; its "policy mismatch" list is stale (release-please and `CHANGELOG.md` now exist) | close, pointing at this audit and #356–#359 for what remains |
| #93 | open | a ruleset now requires 7 checks; `.github/required-checks.json` lists 20; auto-merge off | keep open; update its check list to the file (CONTRIBUTING has the commands) |
| #94 | open | superseded: `boto3` and `hcloud` moved to the `remo-provider-ec2`/`remo-provider-hetzner` plugins with their collections (#258, `docs/feature-history.md` "ec2-plugin") | close as superseded by #258 |
| #52 | closed | fixed by PR #229; regression test in `tests/unit/test_release_prerelease_detection.py` | none |
| #207 | open | SSM connector Preview in the matrix; live gate still NOT RUN; #331 depends on it | keep open |
| #217 | open | deacon default; the Incus lane runs the `auto` selection but does not assert which runtime it picked | keep open; it is the evidence the matrix's runtime rows wait on |
| #278 | open | macOS host scripts run in CI; live session on macOS NOT RUN; title still says Zellij although sessions are tmux (spec 033) | keep open; retitle to tmux |

Prior specs are linked from the matrix and handbook rather than restated:
release evidence ([034 baseline](../034-release-readiness-baseline/baseline.md),
[038 qualification](../038-release-supply-chain/qualification.md)), provider
lifecycle ([036](../036-provider-lifecycle-qualification/evidence.md)),
transports ([037](../037-transport-qualification/evidence.md)), operational
experience ([039](../039-operational-experience/evidence.md)).

## Commands and results

| Command | Result |
|---|---|
| Baseline on `origin/main`: `uv run --no-sync pytest tests/unit/test_docs_*.py tests/unit/test_release_workflows.py tests/unit/test_required_checks_contract.py tests/unit/test_dependabot_config.py` | 211 passed, 3 skipped |
| New and changed gates: `pytest tests/unit/test_docs_*.py tests/unit/test_actions_pinned.py tests/unit/test_tracked_state.py tests/unit/test_github_templates.py` | see final run below |
| Wheels: `uv build --wheel --all-packages` then `scripts/check_plugin_wheels.sh` | 3 wheels; exit 0 (plugin discovery, legacy `aws` migration, install sizes) |
| Clean venv (Python 3.13) with the three built wheels; every `remo …` line in bash blocks of getting-started, handbook, matrix, README, install and upgrading-to-tmux resolved against the installed Click tree | 170 resolved; 12 unresolved are README syntax lines with `<provider>`/`<command>` placeholders, by design |
| `remo --version`, `remo doctor --json` from that venv | `remo 4.4.2`; doctor emitted one JSON report (exit 1: `ansible-playbook` not on the test's `PATH`, as expected outside an installed tool environment) |
| Tier 2: `REMO_RUN_TIER2=1 uv run --no-sync pytest tests/tier2` | 13 passed (uv and pipx scenarios) |
| Targeted suites reading the changed files (CLI, diagnostics, registry, ansible task tests, release/workflow/required-checks/dependabot/schema-drift/smoke-scope/tmux-build/web-image/action-pin tests, every docs test, architecture) | 1223 passed, 3 skipped, 2 failed: one root-only baseline (below) and the governance-page link to this file, which did not exist yet |
| Core suite, parallel: `uv run --no-sync --with pytest-xdist pytest -n 4 tests --ignore=tests/tier2` minus `test_session_shell_container_ownership.py` (times out here), `test_session_shell.py` and `test_remo_term.py` (60 s per-test environment timeouts, untouched files) | 4994 passed, 50 skipped, 6 failed in 8 min 25 s; 5 are baseline (below), 1 was the same not-yet-written link |

### Baseline failures (present on `origin/main`)

Re-run on a detached `origin/main` worktree with the same interpreter: all
five fail identically there.

- `tests/unit/cli/test_connector_lazy_import.py::test_connector_works_without_web_extra_installed` (root: the launcher refuses uid 0)
- `tests/unit/core/test_registry_migration.py::TestBothPresentResilience::test_nonreadonly_both_present_degrades_on_unreadable_legacy` (root reads an unreadable fixture)
- `tests/unit/core/test_web_adopt_trust.py::TestConfirmPersistsTrust::test_write_failure_warns_but_still_trusts` (root writes a read-only fixture)
- `tests/unit/web/test_setup_api.py::test_status_mount_configured_has_null_identity[mount_configured_readonly]` (same)
- `tests/unit/test_ansible_templates.py::test_remo_host_sessions_list_json_stdout_only` (container state, as recorded in spec 037)

## Independent review (2026-12-17)

A second read of the tree against the code, the workflows and the live
repository settings, with each new test perturbed (the guarded input broken
in place, the test run, the input restored). Every perturbation failed its
test except where noted below. Confirmed and fixed:

- `test_docs_public_hygiene.py` accepted a page whose only "frozen" was
  `@dataclass(frozen=True)` in a code sample (`docs/providers.md` passed that
  way): labels are now read from prose only, and `docs/providers.md` labels
  its `remo web serve` mention.
- The support matrix contributed no command to `test_docs_getting_started.py`
  (it had no bash block), and nothing failed a guide whose blocks yield
  nothing: the compatibility fix is now a checked bash block and
  `test_every_guide_contributes_commands` fails an empty guide.
- Overclaims: the Incus lane runs on pull requests that change the CLI,
  plugins or Ansible, not on every pull request (matrix, governance page,
  `docs/transports.md`); an added host set up with `remo configure` runs
  `ansible/ssh_configure.yml`, which no lane runs against a live host, so it
  is its own Preview row; Python 3.14 is allowed, not shown to install, and
  Python 3.15 is listed Unsupported (#271); the governance page no longer
  states as fact the default token permission (NOT VERIFIED, #359) or that
  the ruleset mirrors `.github/required-checks.json` (#93), and names
  `release-please.yml`'s top-level write permissions; the PR template no
  longer says a squash merge always uses the title (the repository uses the
  commit title for one-commit pull requests); README's uninstall note points
  at `install.json`'s `installer` field (`remo doctor` reports the origin,
  not the tool).
- `.gitignore`: the old `!.maverick/checkpoints/` exception is gone rather
  than overridden, and `id_ed25519`/`id_ecdsa` key names are ignored as
  `id_rsa` already was.
- The audit contract no longer prescribes a tool-specific footer.

## NOT RUN

| Item | Why | Tracking |
|---|---|---|
| The governance tool against this repository | needs its own installation and app connection | — (catalog evaluated by hand above) |
| Install, upgrade and migration on a stable manifest-bearing release | no such release exists yet | #347 |
| WSL2, macOS live session, macOS `-L`/`cp`, Linux arm64, other host images, Python 3.14 | no such platform here | #342, #278, #332, #363 |
| Paid provider lanes and Proxmox | accounts and hardware | #330 |
| Browser IDE docs | nothing to test: `remo ide` is not built | #335, #336, #337 |
| Settings changes | owner actions | #356–#359, #93 |
| Branch CI | runs on the pull request | — |
