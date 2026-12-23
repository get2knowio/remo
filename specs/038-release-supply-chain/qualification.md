# Qualification ledger — spec 038 (release supply chain)

Exact-candidate evidence for this change (FR-022). A row reads **PASS** only
when the gate itself ran against the candidate and passed; compilation, CodeQL
or a smoke run alone never counts as a PASS for any other gate. Everything that
needs a live release, a paid account, a platform this session does not have,
or a maintainer is **NOT RUN** with a tracking issue. The readiness baseline
this builds on is [spec 034's baseline](../034-release-readiness-baseline/baseline.md).

## Candidate

| Field | Value |
|---|---|
| Base commit | `7ad6eae2dbb2324e66bdd1716a95e03da268077e` (`origin/main`) |
| Candidate | branch `038-release-supply-chain`, working tree on that base (uncommitted at qualification time; the PR head SHA replaces this row when branch CI runs) |
| remo-cli version | `pyproject.toml` unchanged by this spec (release-please owns it) |
| Plugin versions | `remo-provider-ec2` 0.1.0, `remo-provider-hetzner` 0.1.0 (unchanged; see #345) |
| Lockfile | `uv.lock` unchanged |
| Local platform | Linux x86_64 container, running as root, Python 3.13, uv, pipx 1.x |

## Results

| Gate | Platform | Result | Evidence |
|---|---|---|---|
| Unit: `tests/unit/test_release_integrity.py` (release_integrity commands) | Linux (local) | PASS | 57 passed |
| Unit: workflow structure (`test_release_workflows.py`, prerelease detection, dev-build, action pins) | Linux (local) | PASS | 99 passed |
| Unit: required-checks contract + core dependency scope | Linux (local) | PASS | 65 passed |
| Unit: docs trust story (`test_docs_release_trust.py`) | Linux (local) | PASS | 10 passed |
| Unit: installer third-party warning + pipx restore guidance (`TestThirdPartyTrustAndRestore`) | Linux (local) | BLOCKED (environment) | All hermetic `test_install_script.py` cases fail in this container on the unmodified base too (a sandbox `rm` wrapper is not reachable from the tests' restricted `PATH`); must pass in branch CI |
| Tier 2 install, uv (`tests/tier2`, 8 scenarios: core, plugin add/remove, broken plugin, upgrade/rollback, tampered, partial, missing wheel, failed install) | Linux (local) | PASS | `REMO_RUN_TIER2=1 pytest tests/tier2` — 8 passed |
| Tier 2 install, pipx (2 scenarios) | Linux (local) | PASS | `REMO_RUN_TIER2=1 REMO_TIER2_REQUIRE_PIPX=1` — 2 passed (pipx on Python 3.13) |
| Tier 2 install | Linux (`ubuntu-latest`, CI) | pending branch CI | job `Tier 2 install (ubuntu-latest)` |
| Tier 2 install | macOS (`macos-latest`, CI) | pending branch CI | job `Tier 2 install (macos-latest)`; not runnable locally |
| Tier 2 install | WSL2 | NOT RUN | No WSL2 host or hosted runner — #342 |
| `required-checks` against `main` (read-only, live API) | GitHub API | PASS (tool) / gate FAILS as expected | Every existing check green on `7ad6eae`; the two new Tier 2 checks are reported missing until this lands |
| `immutability` against published releases (read-only, live API) | GitHub API | FAIL (expected, blocks next release) | `remo_provider_ec2-0.1.0` and `remo_provider_hetzner-0.1.0` were published with different bytes on earlier pre-releases and rebuild differently now — #345 |
| `sbom` / `check-metadata` on the real `uv.lock` | Linux (local) | PASS | 48 runtime components; metadata consistent for the current version |
| Live pre-release through `dev-build.yml` (draft → assets → attest → verify → manifest → publish) | GitHub | NOT RUN | Needs maintainer approval — #347 |
| Live stable release through `release.yml` (`qualify` on the tagged commit) | GitHub | NOT RUN | Needs maintainer approval — #347 |
| `gh attestation verify` against a real release's wheels and SBOM | GitHub | NOT RUN | No release built by the new pipeline yet — #347 |
| Ruleset requires `.github/required-checks.json`; auto-merge enabled | GitHub settings | NOT RUN | Maintainer action — #93 |
| Automatic rollback after a failed pipx inject (2026-12-23, #343) | Linux (local) | PASS | `REMO_RUN_TIER2=1 REMO_TIER2_REQUIRE_PIPX=1 pytest tests/tier2 -k pipx` — `test_failed_pipx_inject_restores_the_recorded_install` passed (failed on the unmodified installer: `remo 98.1.0` left behind) |
| Installs constrained to the released dependency inventory | Any | NOT RUN | Not implemented; documented in the trust model — #344 |
| Draft-staged stable releases (decided 2026-12-23, #346) | GitHub | NOT RUN | Implemented and structure-tested (`test_release_workflows.py`); the first live stable release must confirm the tag still triggers `release.yml` and the draft is published last — #347 |
| Paid provider paths (AWS, Hetzner) | Cloud | NOT RUN | Out of scope for this spec; paid lanes stay outside the required gate — #330 |

## Local suites

Run serially in this container (no pytest-xdist), split into parts because two
session-shell test files fail slowly here; each part was run on the candidate
and on a clean `origin/main` worktree and the failure lists were compared.

| Part | Candidate | `origin/main` | Failure lists |
|---|---|---|---|
| Core, all files before `test_session_shell.py` (installer file excluded) | 6 failed, 3841 passed, 43 skipped | 6 failed, 3697 passed, 33 skipped | identical (root-only/environment failures on both) |
| Core, files after `test_session_shell_container_ownership.py` | 20 failed, 671 passed, 17 skipped | 20 failed, 671 passed, 17 skipped | identical |
| `test_session_shell.py` + `test_session_shell_container_ownership.py` (files untouched) | stopped after 42 results | stopped after 42 results | identical pass/fail pattern for those 42; slow environment failures on both |
| `test_install_script.py` | 83 failed, 33 passed → after fixing one stale assertion: 82 failed, 34 passed | 74 failed, 34 passed | the extra 8 are the new `TestThirdPartyTrustAndRestore` cases; every hermetic case fails here for the same environment reason on both trees |
| Release/workflow/contract/docs unit set (10 files) | 263 passed | — | — |
| Tier 2 (`REMO_RUN_TIER2=1 REMO_TIER2_REQUIRE_PIPX=1`) | 10 passed | — | — |
| Plugins: `plugins/ec2/tests`, `plugins/hetzner/tests` | 178 passed, 154 passed | — | plugin sources untouched |
| Lint: ruff check, mypy `src/remo_cli`, workflow YAML parse, `bash -n install.sh` | clean | — | — |
| quickstart.md deterministic + read-only commands | as documented | — | `immutability` fails as documented (#345) |

## Independent review

A second, independent review of the full diff found and fixed five defects:

| # | Severity | Defect | Fix and guard |
|---|---|---|---|
| F1 | Medium | `required-checks` counted check runs from any GitHub App, so another app could satisfy a gate or mask a real failure | Only `github-actions` runs count; three tests in `test_release_integrity.py` |
| F2 | Medium | A merge to `main` cancelled the tagged commit's CI and CodeQL runs (`cancel-in-progress` per ref), so `qualify` saw `cancelled` and blocked the release | Pull requests still cancel superseded runs; each `main` commit now has its own concurrency group and runs to completion. Guarded by `test_release_gate_runs_on_main_are_never_cancelled` |
| F3 | Low–Medium | `dev-build.yml` read any `gh release view` failure as "no release yet" and could stage a second draft | Only "release not found" creates; any other error stops the run. Guarded in `test_release_workflows.py` |
| F4 | Low | Docs said both lanes run `check-metadata`; pre-releases cannot (the lockfile never records the pre-release version) | SECURITY.md, CONTRIBUTING.md and the pipeline contract corrected |
| F5 | Medium | Three US3 scenarios had no test | Three Tier 2 scenarios added |

After the fixes: release/workflow/contract/docs unit set 234 passed; Tier 2 with real uv and pipx 13 passed.
