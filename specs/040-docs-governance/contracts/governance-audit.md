# Contract: governance audit and settings issues

- The audit table in `evidence.md` covers every check in the catalog (32),
  plus repository-specific checks: tag protection, private vulnerability
  reporting, required checks parity with `.github/required-checks.json`,
  tracked tool state, secret history.
- Every non-PASS row names a remedy: a task id in `tasks.md` (in-repo fix) or
  an issue number (owner action or deferred work).
- Settings issues are created through the REST API (`POST /repos/{owner}/{repo}/issues`),
  one per independent change, with: what is wrong (observed fact and how it
  was read), exact UI path and/or REST call, and how to verify.
- No setting, ruleset, label or issue state is changed by this work.
