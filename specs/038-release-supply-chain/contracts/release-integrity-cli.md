# Contract: `scripts/release_integrity.py`

Stdlib only (Python ≥ 3.11). Every subcommand prints one line per finding to
stderr and exits `0` on pass, `1` on a refusal (the release must not proceed),
`2` on a usage/input error. No subcommand ever modifies a release; uploads are
done by the workflow with `gh release upload` (never `--clobber`).

`gh` is invoked as a subprocess (overridable with `GH` env var for tests).
Every `gh api` call is attempted up to 3 times with backoff (1 s, 2 s); a
persisting failure is a refusal (exit 1), never a pass.

| Subcommand | Arguments | Pass condition |
|---|---|---|
| `required-checks` | `--repo R --sha SHA --contract .github/required-checks.json [--list release] [--timeout 3600] [--interval 30] [--check-runs FILE]` | every name in the list concluded `success` on SHA (latest run per name; only check runs created by the GitHub Actions app count, so another app's run of the same name can neither satisfy nor mask a gate). `--check-runs FILE` evaluates a saved API response once, without polling (tests, dry runs). Output names each `missing`/`pending`/`failed(<conclusion>)` check. |
| `immutability` | `--repo R --dist DIR [--releases FILE] [--exclude-tag TAG]` | no `*.whl` in DIR shares a name with an asset of a published product release (`v*`/`rc-*`, not draft) with a different sha256. Assets without an API `digest` are downloaded (`gh release download TAG -p NAME`) and hashed. `--exclude-tag` skips the release being (re)published. |
| `plan-uploads` | `--dist DIR --existing DIR [--only NAME ...]` | no conflict; prints the names to upload, one per line, on stdout (empty when all already present and identical). |
| `sbom` | `--lock uv.lock --dist DIR --tag TAG --out FILE` | lock complete; writes deterministic CycloneDX 1.5 JSON. |
| `check-metadata` | `--dist DIR --tag TAG --lock uv.lock` | remo-cli wheel version == tag version; lock's `remo-cli` package version == same; every first-party plugin wheel's `entry_points.txt` has a `[remo.providers]` section; every wheel's `Requires-Python` == the root project's `requires-python`. |
| `verify-release` | `--repo R --assets DIR --manifest FILE` | every manifest wheel present in DIR with equal sha256; no other `*.whl` in DIR; `sbom.cdx.json` present; `gh attestation verify <wheel> --repo R --format json` succeeds and lists a subject whose `digest.sha256` equals the manifest digest, for every wheel; same attestation check for the SBOM file. |

Exit codes are asserted by `tests/unit/test_release_integrity.py`.
