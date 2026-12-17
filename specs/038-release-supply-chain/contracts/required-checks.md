# Contract: `.github/required-checks.json`

```json
{
  "format": 1,
  "pull_request": [
    "Tests (Python 3.11)", "Tests (Python 3.12)", "Tests (Python 3.13)",
    "Hetzner plugin (Python 3.11)", "Hetzner plugin (Python 3.12)", "Hetzner plugin (Python 3.13)",
    "EC2 plugin (Python 3.11)", "EC2 plugin (Python 3.12)", "EC2 plugin (Python 3.13)",
    "Lint & Types",
    "Frontend (typecheck + unit + build)",
    "Wheel install smoke test",
    "Tier 2 install (ubuntu-latest)", "Tier 2 install (macos-latest)",
    "Docker image (amd64 + arm64)",
    "Host scripts (macOS, local host)",
    "Fish completion (real shell)",
    "Analyze (python)", "Analyze (javascript-typescript)",
    "dependency-review"
  ],
  "release": ["…every pull_request entry except dependency-review…"]
}
```

(The real file lists `release` explicitly; the ellipsis is shorthand here.)

Rules, enforced by `tests/unit/test_required_checks_contract.py`:

1. Every `pull_request` name equals the rendered name of a job (its `name:` with
   matrix values substituted, or its id when it has no `name:`) in a workflow
   whose `on.pull_request` targets `main` (or all branches) with no `paths` /
   `paths-ignore`.
2. Every `release` name is in `pull_request` and its workflow also has
   `on.push` to `main` with no path filter.
3. No name belongs to `smoke-test.yml`, `smoke-test-cleanup.yml`,
   `provision.yml` or `teardown.yml`.
4. Coverage: at least one name per area — tests on each of 3.11/3.12/3.13,
   both plugin suites, lint/types, frontend, wheel install, Tier 2 on Linux and
   macOS, Docker image, host scripts, CodeQL, dependency review.

Applying it (OD-3, owner, #93) — not run by this spec:

```bash
gh api repos/get2knowio/remo -X PATCH -F allow_auto_merge=true
# then edit ruleset 19921639's required_status_checks to the pull_request list
```
