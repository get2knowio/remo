# Quickstart: validating spec 038

## Deterministic (local, any machine)

```bash
uv sync --all-extras --no-extra hetzner --no-extra ec2
uv run --no-sync pytest tests/unit/test_release_integrity.py \
  tests/unit/test_required_checks_contract.py tests/unit/test_release_workflows.py \
  tests/unit/test_install_script.py tests/unit/test_core_dependency_scope.py \
  tests/unit/test_docs_release_trust.py -q
uv run --no-sync ruff check src/remo_cli scripts/release_manifest.py scripts/release_integrity.py
```

Expected: all pass. Exercise the tool by hand:

```bash
uv build --wheel --all-packages -o /tmp/d
python3 scripts/release_integrity.py check-metadata --dist /tmp/d --tag "v$(grep -m1 '^version' pyproject.toml | cut -d'"' -f2)" --lock uv.lock
python3 scripts/release_integrity.py sbom --lock uv.lock --dist /tmp/d --tag v0.0.0 --out /tmp/sbom.json
mkdir -p /tmp/empty && python3 scripts/release_integrity.py plan-uploads --dist /tmp/d --existing /tmp/empty
```

## Tier 2 (real uv/pipx; needs network to the package index)

```bash
REMO_RUN_TIER2=1 uv run --no-sync pytest tests/tier2 -v
```

Linux CI also sets `REMO_TIER2_REQUIRE_PIPX=1`. Expected: every scenario of
US3 passes; each refused install leaves the previous `remo --version` and
`install.json` unchanged.

## Read-only against GitHub (safe; no writes)

```bash
python3 scripts/release_integrity.py required-checks --repo get2knowio/remo \
  --sha "$(git rev-parse origin/main)" --contract .github/required-checks.json --list release --timeout 0
python3 scripts/release_integrity.py immutability --repo get2knowio/remo --dist /tmp/d
```

The second command is expected to FAIL today for the plugin wheels if their
sources changed since the last pre-release (OD-1).

## NOT RUN here — owner / live procedures

1. **OD-3 / #93**: apply `.github/required-checks.json` `pull_request` list to
   ruleset 19921639 and `gh api repos/get2knowio/remo -X PATCH -F allow_auto_merge=true`.
2. **First pre-release through the new pipeline** (after OD-1 is decided):
   `gh workflow run dev-build.yml -f version=<X.Y.ZrcN> -f prerelease=true`.
   Check: the release stays a draft until `manifest.json` exists; then
   `gh release download rc-<ver> -D v && python3 scripts/release_integrity.py verify-release --repo get2knowio/remo --assets v --manifest v/manifest.json`;
   `gh attestation verify v/remo_cli-*.whl --repo get2knowio/remo`.
   Re-run the same workflow run: it must skip every upload and change nothing.
3. **Stable** (owner approval, release-please PR merge): the `qualify` job must
   pass before any asset appears. Since 2026-12-23 (#346) also check that the
   `v<ver>` tag exists right after the merge and triggered `release.yml`, that
   the release is a draft (`gh release view v<ver> --json isDraft`) until the
   `Publish the release` step, and that it is then public and marked latest
   (if the tag never appears, publish the draft by hand or set `draft: false`
   in `release-please-config.json` and re-push the tag). Then repeat step 2's
   checks on `v<ver>`, plus
   the default install, `--version` pin, `self-update`, and rollback with
   `--version <previous>`.
4. **WSL2**: on a Windows host with WSL2 Ubuntu, clone the branch, run the Tier
   2 command above, and record the result in `qualification.md`.
5. **Paid providers / interactive terminal and IDE**: unchanged procedures in
   specs 036/037/033; record against the exact candidate SHA.
