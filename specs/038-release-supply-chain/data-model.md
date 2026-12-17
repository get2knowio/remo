# Data Model: Release Supply Chain

## Required-checks contract (`.github/required-checks.json`)

| Field | Type | Rule |
|---|---|---|
| `format` | int | `1` |
| `pull_request` | list[str] | rendered check names; each must be a job of a workflow triggered by `pull_request` to `main` with no `paths`/`paths-ignore` filter; no paid smoke job |
| `release` | list[str] | subset of `pull_request`; each job's workflow must also trigger on `push` to `main` without path filters |

## Check-run observation (input to `required-checks`)

`name`, `status` (`queued`/`in_progress`/`completed`), `conclusion`, `started_at`.
Per name, the run with the greatest `started_at` (ties: greatest `id`) decides.
Outcome per contract name: `success` | `pending` | `failed(<conclusion>)` | `missing`.
Gate passes iff every name is `success`.

## Asset (release asset or local file)

`name`, `sha256` (64 hex). Upload plan per local file:
`upload` (absent on release) | `skip` (same name, same sha256) | `conflict` (same name, other sha256 → whole plan fails, nothing uploaded).

## Prior-asset index (input to `immutability`)

List of `{tag, draft, assets: [{name, digest?}]}` from the releases API.
Product release: `tag` matches `^v` or `^rc-` and `draft == false`.
Violation: built wheel `name` equals a prior product asset name with a different sha256 → `(name, tag, prior_sha, new_sha)`.

## SBOM (`sbom.cdx.json`)

CycloneDX 1.5 JSON: `bomFormat`, `specVersion`, `serialNumber` (`urn:uuid:` from a SHA-256 of lock bytes + tag), `version: 1`, `metadata.component` (remo-cli at release version), `components[]`: locked packages (`type: library`, `name`, `version`, `purl`, `hashes[]` SHA-256 from the lock) and released wheels (`type: library`, `name` = distribution, `version`, `hashes` = wheel sha256, `properties: [{name: "remo:file", value: <wheel file>}]`). Sorted by (`name`, `version`); `json.dumps(sort_keys=True, indent=2)` + newline. A lock package missing `name`/`version`, or a non-workspace package without a source, is an error.

## Release verification result

Per manifest component: present?, sha256 equal?, attestation verified?, attested subject digest equal?; plus `unlisted_wheels`, `sbom_present`. Pass iff all true and lists empty.

## Qualification ledger row (`qualification.md`)

`Gate | Environment | Command / evidence | Result (PASS/FAIL/NOT RUN) | Reason / issue`. NOT RUN requires reason + issue; PASS requires direct evidence (run URL or command output).
