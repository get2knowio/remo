# Research: Release Supply Chain, Plugin Packaging and Qualification Gates

All anchors read on `main` at `7ad6eae` (2026-12-16).

## R1 — What the release workflows do today

| Anchor | Observation | Consequence |
|---|---|---|
| `.github/workflows/release.yml` `release` job, "Create Release" | `softprops/action-gh-release` attaches `dist/*.whl` and writes notes | wheels land on a release release-please already made public |
| same, "Attach the manifest" | `gh release upload "$TAG" dist/manifest.json --clobber` | a re-run can replace manifest bytes behind a public tag (FR-004) |
| same, "Attest build provenance" | runs **after** the manifest upload | a release is installable before its provenance exists (FR-001) |
| same, `test` job | runs only the core suite (`uv sync --all-extras`, `pytest`) | no lint/types/plugin/frontend/wheel evidence for the tagged commit (FR-006) |
| `.github/workflows/dev-build.yml` `prerelease` job | `gh release create "$TAG" dist/*.whl dist/manifest.json --prerelease`, attestation afterwards | the RC is public and installable at creation, before attestation (FR-001/003) |
| `release-please-config.json` | `draft: false`, `prerelease: false`, `include-component-in-tag: false` | stable v-tags; draft staging for stable is OD-2 |
| `plugins/*/pyproject.toml` | `version = "0.1.0"` for both plugins since #258/#259 | the same file name is rebuilt with new contents each release (FR-005, OD-1) |
| `scripts/release_manifest.py` | stdlib, normative line layout, verifies digests of a local `dist/` | reused as-is; it never sees the uploaded copy |
| `install.sh` `validate_additions` | `--with-url` already restricted to `https://` | FR-011 half already true; warning still missing |
| `install.sh` `install_remo` | on any command failure: error + exit 1, `write_record` not reached | record preservation already holds; pipx mid-sequence failure leaves a replaced CLI without guidance (FR-010) |
| `core/provider_plugins.py` `discover_entry_points` | API mismatch → warning, still loaded; any exception → `skipped` record with reason | runtime diagnostics already satisfy US3-6; Tier 2 proves them on real wheels |
| `core/ansible_runner.py` `_ensure_collections` + `ansible/requirements.yml` | core requirements carry only `ansible.posix`, `community.general`, `community.crypto`; plugins install their own under per-plugin markers | #94's collection scoping shipped |
| `pyproject.toml` `dependencies` | `click`, `InquirerPy`, `ansible-core`; boto3 belongs to `remo-provider-ec2` | #94's dependency move shipped (#258) |
| `ci.yml` | jobs: Tests ×3, Hetzner ×3, EC2 ×3, Docker image, Wheel install, Fish, Host scripts (macOS), Lint & Types, Frontend; no path filters | the PR gate set exists; only 7 of these are required by the ruleset |
| ruleset 19921639 (read-only API) | requires Tests ×3, Lint & Types, Frontend, Wheel install, Docker image; `allow_auto_merge: false` | #93 remains: plugin suites, macOS host scripts, fish, CodeQL, dependency review not required |
| `codeql.yml` | push + PR to main + weekly, job `Analyze (<language>)` | observable on the tagged commit |
| `dependency-review.yml` | PR only, job id `dependency-review` (no `name:`) | PR gate only; cannot be checked on a tagged commit |

Known, pre-existing and out of scope: `release.yml` rebuilds wheels at the stable tag rather than promoting a validated RC artifact (constitution IX "promote, don't rebuild"); a stable version cannot be byte-identical to an `rcN` build, so closing that needs a release-model decision and is not attempted here. FR-005 at least guarantees a rebuilt first-party wheel never reuses a published file name with new bytes.

Closed anchors verified: #306 (deacon digest #320; Zellij removed), #310
(devcontainers CLI pinned 0.92.0 + sha512), #52 (anchored pre-release regex,
`test_release_prerelease_detection.py`), #288 (closed). Not redone.

## R2 — Publication order and markers

- **Decision**: wheels + SBOM upload → attestations → download-back verification → manifest last; pre-release additionally as a draft until the end.
- **Rationale**: the manifest is the only thing the installer and `self-update` treat as "installable" (`install.sh` `fetch_manifest`, #290), so making it last keeps every failure non-installable. Verifying the *downloaded* copy catches truncation or a wrong asset, which verifying `dist/` cannot.
- **Alternatives**: attest the manifest too (rejected: manifest is the marker and must stay last; its contents are already bound by the wheel attestations' digests); draft stable releases (OD-2, owner).

## R3 — No overwrite / idempotent re-runs

- **Decision**: `plan-uploads` compares local files with a directory of the release's existing assets (`gh release download` of the same names into an empty dir); identical → skip, different → fail; uploads never use `--clobber`.
- **Rationale**: downloading and hashing does not depend on the API's `digest` field, which older assets lack.
- **Alternatives**: rely on API `digest` (used for FR-005 when present, with download fallback).

## R4 — Immutability across releases (FR-005)

- **Decision**: compare every built wheel name with every published product release (`v*`, `rc-*`, non-draft). Fail on a different digest.
- **Rationale**: hatchling builds are reproducible by default (fixed zip timestamps), so unchanged sources pass and only real content changes fail.
- **Consequence**: the next release that rebuilds a changed plugin at `0.1.0` fails until OD-1 is decided. This is the requirement working, not a defect.
- **Alternatives**: compare only the latest release (misses older ones); skip plugins (defeats the requirement).

## R5 — Stable qualification gate (FR-006)

- **Decision**: `.github/required-checks.json` `release` list evaluated against `check-runs` of `github.sha`; latest run per name decides; wait ≤ 60 min, 30 s poll; three attempts per API call; fail closed.
- **Rationale**: release-please tags the merge commit immediately; CI for that commit is still running, so waiting is required. `dependency-review` runs only on PRs, hence the separate `release` subset.

## R6 — SBOM / dependency inventory (FR-007, FR-021)

- **Decision**: CycloneDX 1.5 JSON from `uv.lock` via `tomllib`: one component per `[[package]]` (name, version, purl `pkg:pypi/...`, source, hashes from `sdist`/`wheels`), plus the released wheels (sha256). Deterministic bytes.
- **Assessment (dependency resolution trust)**: first-party wheels are digest-pinned by the manifest; their third-party dependencies (click, InquirerPy, ansible-core, boto3, hcloud, …) are resolved by uv/pipx from the package index at install time within declared ranges, so a user install can differ from the SBOM's locked set and trusts the index and TLS. Residual risk: a malicious or broken new upstream release within range. Mitigation available later: ship a constraints file derived from the lock with hashes and pass it to the tool manager — this changes the manifest/installer contract, so it is a tracked follow-up, not done here.
- **Assessment (bootstrap trust)**: `install.sh` is fetched from the default branch over TLS (not from the release tag), and when uv is absent it runs uv's vendor installer. Both are trust-on-first-use over HTTPS; `self-update` fetches the installer from the target release's tag. Documented in docs/install.md; pinning the bootstrap to a release tag is noted as an option for users who want it (`…/releases/download/<tag>/` does not carry install.sh; the tag's raw URL does).
- **Assessment (third-party plugins)**: never implied; `--with-pkg`/`--with-url` (https only) are the user's explicit trust; warning added (FR-011); runtime still loads any installed `remo.providers` entry point and reports skipped ones.

## R7 — Failed install preservation (FR-010)

- **uv**: one `uv tool install --force` command. uv resolves and builds the new environment before replacing the tool, so a resolution failure is expected to leave the old tool in place. This is an expectation, not a measured fact: Tier 2 asserts it on real uv, and if it does not hold, Tier 2 fails and the installer needs the same restore guidance on the uv path (do not weaken the test).
- **pipx**: `pipx install --force` then `pipx inject` per plugin. A failed inject leaves the new CLI without that plugin; the tool manager has no transaction. Decision: print the exact restore command for the recorded version and set and keep the record; automatic rollback is a follow-up issue.

## R8 — Tier 2 harness

- **Decision**: copy the tree (`git ls-files` + working-tree contents of those files) to a temp dir, stamp `98.0.0`/`98.1.0` into the root `pyproject.toml`, `uv build --wheel --all-packages` each, generate manifests with `scripts/release_manifest.py`, and shim `curl` to serve `https://github.com/<repo>/releases/download/<tag>/<file>`, `…/releases/latest/download/manifest.json` and `https://api.github.com/repos/<repo>/releases?per_page=20` from the fixture tree. Everything else (uv, pipx, index resolution) is real.
- **Rationale**: no product seam is added to install.sh (no test-only URL override in a security-sensitive installer); the existing unit tests already use the same shim idea.
- **Alternatives**: a local HTTP server + base-URL override (adds a production knob); act/GitHub-run replay (not deterministic).

## R9 — #114 and #93

- #114 (native arm64): renaming the image check would deadlock PRs against the active ruleset; ship together with a ruleset edit. Left open.
- #93: contract + test + commands here; applying them is owner action (OD-3).
