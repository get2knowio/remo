# Security Policy

## Supported Versions

remo is developed as a rolling release; only the latest published version on the
`main` branch (and the most recent tagged release) receives security fixes.

| Version        | Supported          |
| -------------- | ------------------ |
| Latest release | :white_check_mark: |
| Older releases | :x:                |

## Release integrity

remo is distributed only through GitHub Releases, never through PyPI or
TestPyPI. Every release (stable `vX.Y.Z` tags created by release-please, and
pre-releases tagged `rc-X.Y.Z…`) is published by GitHub Actions in this order,
and any failed step stops the run before the release becomes installable:

1. **Qualify** (stable releases): the required checks listed in
   `.github/required-checks.json` must have passed on the exact tagged commit.
   A missing, pending or failed check blocks publication.
2. **Check**: no wheel name that was already published on any earlier release
   is rebuilt with different bytes, and (stable releases) the release metadata
   is consistent (tag, project version, lockfile).
3. **Upload** the wheels and `sbom.cdx.json` (a CycloneDX inventory of the
   runtime dependency closure pinned by `uv.lock`). Assets are **never
   overwritten**: a re-run skips an asset whose bytes are identical and fails on
   one that differs.
4. **Attest**: build-provenance attestations are created for every wheel and
   the SBOM.
5. **Verify** the uploaded assets: every listed wheel is present, every digest
   matches the manifest, and every attestation's subject digest matches.
6. **Attach `manifest.json` last.** The manifest is the installability marker:
   `install.sh` only installs a release that has one, so a run that stops early
   leaves nothing installable behind.

Every release, stable and pre-release, is staged as a draft and published
only after step 6, so a run that stops early leaves no public release. Release
assets of the separate helper-tool releases (for example the tmux builds) are
not part of this pipeline. Publishing a stable release always needs explicit
maintainer approval (merging the release-please pull request).

## Verifying a download

`install.sh` already checks every wheel's SHA-256 against `manifest.json` and
installs nothing on a mismatch. To verify by hand:

```bash
TAG=v5.0.0   # or rc-5.0.0rc1
gh release download "$TAG" -R get2knowio/remo -p manifest.json -p 'remo_cli-*.whl'
sha256sum remo_cli-*.whl            # macOS: shasum -a 256 remo_cli-*.whl
grep remo_cli manifest.json         # the sha256 must match

gh attestation verify remo_cli-*.whl --repo get2knowio/remo
```

`gh attestation verify` succeeds only for a file whose digest was attested by
this repository's release workflow. The same command works for each plugin
wheel and for `sbom.cdx.json`.

What remo does **not** vouch for is documented in the trust model in
[docs/install.md](docs/install.md#trust-model): third-party dependencies are
resolved from the package index within their declared ranges, and plugins
added with `--with-pkg` / `--with-url` are installed as given.

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues.**

Instead, use GitHub's private vulnerability reporting:

1. Go to the [Security tab](https://github.com/get2knowio/remo/security) of this
   repository.
2. Click **Report a vulnerability** to open a private advisory.

Please include:

- A description of the vulnerability and its impact.
- Steps to reproduce, or a proof of concept.
- The affected version(s) and, if known, any suggested remediation.

The maintainer, [@pofallon](https://github.com/pofallon), acknowledges every
report within 7 days. Once a report is confirmed, we share a plan for the fix; we
do not promise a fix date. We follow a 90-day coordinated-disclosure window.

## Repository governance

How changes reach `main` and releases (protected refs, required checks,
workflow permissions, action pinning, dependency updates, tracked files) is
described in [docs/governance.md](docs/governance.md).
