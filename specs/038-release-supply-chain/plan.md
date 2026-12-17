# Implementation Plan: Release Supply Chain, Plugin Packaging and Qualification Gates

**Branch**: `038-release-supply-chain` | **Date**: 2026-12-16 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/038-release-supply-chain/spec.md`

## Summary

Make publication fail closed and immutable, prove real-wheel installs on two
platforms, and write the gate set down once. Grounded in `main` at `7ad6eae`
(every anchor below was read there, see [research.md](research.md)):

1. **`scripts/release_integrity.py`** (new, stdlib only, beside
   `scripts/release_manifest.py`): pure decision functions plus a thin `gh`
   wrapper, one subcommand each — `required-checks` (FR-006), `immutability`
   (FR-005), `plan-uploads` (FR-004), `sbom` (FR-007), `check-metadata`
   (FR-009) and `verify-release` (FR-002). The manifest contract and
   `release_manifest.py` are unchanged.
2. **`.github/required-checks.json`** (new): the deterministic gate contract —
   `pull_request` (PR gate, FR-016) and `release` (the subset that also runs on
   a push to `main`, which the stable gate can observe on the tagged commit).
3. **`release.yml`**: a new `qualify` job (required checks on `github.sha`)
   that every other job needs; `build` adds `check-metadata`, `immutability`
   and `sbom`; `release` stops attaching files through the release action
   (notes only), then: download existing assets → `plan-uploads` → upload wheels
   + SBOM (no `--clobber`) → attest wheels + SBOM → download the release back →
   `verify-release` → `plan-uploads` + upload `manifest.json` last.
4. **`dev-build.yml` `prerelease` job**: the same pipeline against a **draft**
   pre-release (`gh release create --draft --prerelease`, reused if a draft for
   the tag already exists; refused if a *published* release for the tag already
   has a manifest), `immutability` before creation, and
   `gh release edit --draft=false` only after the manifest is attached.
5. **`install.sh`**: a third-party-trust warning whenever the installed set
   carries `--with-pkg`/`--with-url` additions (stderr, so `--dry-run` stdout
   stays command-only), and on a pipx failure after the CLI was replaced, the
   exact restore command for the recorded version and set (FR-010/011). No
   change to manifest parsing, record format or the uv path.
6. **Tier 2 suite `tests/tier2/`** (new) and a CI job `Tier 2 install (<os>)`
   on `ubuntu-latest` + `macos-latest`: builds real wheels at two stamped
   versions from a copy of the tree, lays out two fixture releases, and runs
   the real `install.sh` with real uv (and pipx on Linux) in an isolated HOME;
   only `curl` is shimmed, mapping GitHub release/API URLs to the fixture
   directory. Opt-in via `REMO_RUN_TIER2=1` (skips with that reason otherwise,
   like `REMO_RUN_IMAGE_TESTS`); with the variable set, a missing tool fails.
7. **Tests**: `tests/unit/test_release_integrity.py` (decision functions + a
   fake `gh`), `tests/unit/test_required_checks_contract.py`, extended
   `test_release_workflows.py` (ordering, no overwrite, draft staging, qualify
   job), `test_install_script.py` (warning, pipx restore line),
   `test_core_dependency_scope.py` (#94 remainder), docs tests.
8. **Docs/evidence**: SECURITY.md (pipeline + verification), docs/install.md
   (trust model), CONTRIBUTING.md + release skill (new order, gates, owner
   approval), `qualification.md` ledger for the current candidate, small
   additive entries in README/feature-history/CLAUDE.md/AGENTS.md.

## Technical Context

**Language/Version**: Python 3.11–3.13 (scripts and tests; scripts stdlib-only incl. `tomllib`), Bash 3.2+ (install.sh), GitHub Actions YAML

**Primary Dependencies**: no new runtime or dev dependency. Workflows use the `gh` CLI (preinstalled on hosted runners) and the already-pinned `actions/attest-build-provenance`; no new third-party action

**Storage**: N/A (install record format unchanged; manifest format 1 unchanged)

**Testing**: pytest unit tests (pure functions, workflow structure, docs); Tier 2 integration under `tests/tier2/` (real uv/pipx, opt-in, CI on Linux + macOS)

**Target Platform**: GitHub-hosted `ubuntu-latest` and `macos-latest`; user workstations Linux/macOS (WSL2 NOT RUN)

**Project Type**: CLI distribution + release tooling

**Performance Goals**: release gate waits ≤ 60 min for pending checks (30 s poll); Tier 2 job ≤ 20 min per OS

**Constraints**: never PyPI; never overwrite a release asset; manifest layout and `format: 1` frozen; no provider literals in `src/remo_cli/core`; no repository-setting changes; no live release, tag or publish during this spec

**Scale/Scope**: 1 new script (~450 lines), 1 contract file, 3 workflows edited, install.sh (~40 lines), ~6 test files, ~6 docs

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Status | How |
|---|---|---|
| I Layered architecture | PASS | No change to the `remo_cli` package; release logic lives in `scripts/` |
| II Providers declared | PASS | FR-012 test keeps core deps/collections provider-free; no provider literal added to core |
| III Typed errors | N/A | No CLI error path added; scripts exit non-zero with named causes |
| IV Contracts generated | PASS | Manifest format untouched; SBOM generated from `uv.lock`, never hand-written |
| V Ansible defaults | N/A | No Ansible change |
| VI Test every skip/fail path | PASS | Every refusal branch (conflict, mismatch, missing, pending, failed, API error, incomplete lock) has a unit test; Tier 2 skips only without the opt-in, with a reason, and fails when opted in and a tool is missing |
| VII Idempotent | PASS | Re-runs skip byte-identical assets; draft reuse; SBOM byte-stable; install re-run unchanged |
| VIII Docs reflect reality | PASS | SECURITY.md/install.md/CONTRIBUTING.md/release skill change in the same change, with docs tests |
| IX GitHub Releases only | PASS | No PyPI; `v*` still only from release-please; RC still `rc-*`; promotion approval unchanged; packaging Tier 2 now automated |

Re-check after design: PASS (no violations; Complexity Tracking empty).

## Project Structure

### Documentation (this feature)

```text
specs/038-release-supply-chain/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md          # live / owner / NOT RUN procedures
├── qualification.md       # exact-candidate ledger (FR-022), written during implement
├── contracts/
│   ├── release-integrity-cli.md
│   ├── required-checks.md
│   └── release-pipeline.md
├── checklists/requirements.md
└── tasks.md
```

### Source Code (repository root)

```text
scripts/release_integrity.py                 # NEW
.github/required-checks.json                 # NEW
.github/workflows/release.yml                # qualify job; ordered, no-overwrite publication
.github/workflows/dev-build.yml              # draft-staged pre-release pipeline
.github/workflows/ci.yml                     # Tier 2 jobs; lint covers the new script
install.sh                                   # trust warning; pipx restore guidance
tests/unit/test_release_integrity.py         # NEW
tests/unit/test_required_checks_contract.py  # NEW
tests/unit/test_core_dependency_scope.py     # NEW (#94 remainder)
tests/unit/test_release_workflows.py         # extended
tests/unit/test_install_script.py            # extended
tests/unit/test_docs_release_trust.py        # NEW: SECURITY/install trust sections, ledger shape
tests/tier2/{__init__,conftest,test_tier2_install}.py  # NEW
SECURITY.md, docs/install.md, CONTRIBUTING.md, .claude/skills/release/SKILL.md
README.md, docs/feature-history.md, CLAUDE.md, AGENTS.md (small additive entries)
```

**Structure Decision**: release logic stays in stdlib scripts next to
`release_manifest.py` so workflows can run it before any `uv sync`, and so it
is unit-testable without network. Nothing is added to the `remo_cli` package.

## Key design points (from research)

- **Ordering (FR-001)**: notes via `softprops/action-gh-release` without
  `files:`; uploads via `gh release upload` (never `--clobber`) after
  `plan-uploads`; `attest-build-provenance` with `subject-path` covering
  `dist/*.whl` and `dist/sbom.cdx.json`; `gh release download` into a fresh
  dir; `verify-release`; then manifest.
- **Verification (FR-002)**: completeness and digests from the downloaded copy;
  `gh attestation verify <file> --repo <repo> --format json`, whose subject
  `digest.sha256` must equal the manifest's. Up to three attempts per API call.
- **Gate (FR-006)**: `gh api --paginate repos/R/commits/SHA/check-runs`; per
  name the most recently started run decides; only `success` passes
  (`neutral`, `skipped`, `cancelled`, `timed_out` do not).
- **Immutability (FR-005)**: `gh api --paginate repos/R/releases`; product tags
  `v*`/`rc-*`, `draft == false`; asset `digest` (`sha256:…`) used when present,
  otherwise the asset is downloaded and hashed.
- **SBOM (FR-007)**: CycloneDX 1.5 JSON with a `serialNumber` derived
  deterministically from the lock digest and tag and no timestamp, so re-runs
  produce identical bytes and the no-overwrite rule holds.
- **Tier 2**: two final versions that cannot collide with a real release
  (`98.0.0`, `98.1.0`) stamped into a copied tree, stable `v` tags, a fixture
  `releases` API response, plugin wheels at their own version; broken and
  API-mismatched third-party plugins are minimal wheels built by the test and
  added with `uv pip install --python <tool venv python>`.

## Complexity Tracking

None.
