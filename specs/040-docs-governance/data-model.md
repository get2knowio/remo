# Data Model: Documentation, Support Matrix and Repository Governance

No runtime data. The entities below are document structures the tests parse.

## Matrix row (`docs/support-matrix.md`)

| Field | Type | Rule |
|---|---|---|
| Combination | text | non-empty, unique within its table |
| Status | enum | Supported, Preview, Unverified, Unsupported, Planned, Deprecated (bold allowed) |
| Evidence | tokens | ≥1 token; links resolve; `lane:` jobs exist; Supported ⇒ lane or evidence file; Unverified ⇒ `NOT RUN` + `#NNN` |
| Notes | text | optional |

Tables are those under the `## ` area headings listed in
[contracts/support-matrix.md](contracts/support-matrix.md).

## Governance check (`evidence.md` audit table)

| Field | Rule |
|---|---|
| Check | catalog id |
| Expectation | one line |
| Observed | fact with its source |
| Result | PASS, FAIL, NOT VERIFIED, N/A (policy) |
| Remedy | in-repo change (task id) or issue number; required unless PASS |

## Anchor issue reconciliation (`evidence.md`)

| Field | Rule |
|---|---|
| Issue | `#NNN` |
| State | open/closed as read on 2026-12-17 |
| Evidence | links |
| Recommended action | for the owner; never performed here |
