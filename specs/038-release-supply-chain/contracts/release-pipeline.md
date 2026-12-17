# Contract: release pipeline order

Both `release.yml` (stable, `v*`) and `dev-build.yml` (`prerelease=true`,
`rc-*`) MUST perform, in this order, with any failure stopping the run before
the manifest exists on the release:

| # | Step | stable (`release.yml`) | pre-release (`dev-build.yml`) |
|---|---|---|---|
| 0 | Qualify | `qualify` job: `required-checks --list release` on `github.sha` | n/a (dev-build is a manual Tier 2 channel; its commit's CI is the tester's responsibility, recorded in the ledger) |
| 1 | Build | `uv build --all-packages`, `check_plugin_wheels.sh`, `check-metadata`, `release_manifest.py generate/verify`, `sbom` | same, without `check-metadata`: the build stamps only `pyproject.toml`, so `uv.lock` never records the pre-release version |
| 2 | Immutability | `immutability --exclude-tag $TAG` | same |
| 3 | Release object | exists (release-please); notes written by the release action **without** `files:` | `gh release create $TAG --draft --prerelease --target $SHA --notes-file` (or reuse an existing draft; refuse if a published release for $TAG has a manifest) |
| 4 | Upload | `plan-uploads` vs existing → `gh release upload` wheels + `sbom.cdx.json` (no `--clobber`) | same, on the draft |
| 5 | Attest | `attest-build-provenance` `subject-path: dist/*.whl, dist/sbom.cdx.json` | same |
| 6 | Verify | `gh release download $TAG -D verify/` → `verify-release --assets verify/ --manifest dist/manifest.json` | same |
| 7 | Manifest | `plan-uploads --only manifest.json` → upload `manifest.json` | same |
| 8 | Publish | (already public) → `publish-image` needs `release` | `gh release edit $TAG --draft=false` → `image` job |

Structural assertions in `tests/unit/test_release_workflows.py`: step order
4 < 5 < 6 < 7 by step index; no `--clobber` in any workflow; release action
has no `files:`; `qualify` is a `needs` of `build` (and transitively of
`release`, `publish-image`); dev-build creates `--draft` and un-drafts only
after the manifest step; `id-token: write`/`attestations: write` only on the
jobs that attest.
