# Research: Documentation, Support Matrix and Repository Governance

## R1 — Matrix format and evidence tokens

- **Decision**: Markdown tables, one per area, columns
  `Combination | Status | Evidence | Notes`. Evidence uses three token kinds a
  test can check offline: relative Markdown links to repository files (with an
  optional `#anchor`), `` `lane:<workflow-stem>#<job-id>` `` tokens (the
  convention spec 036's evidence already uses), and `#NNN` issue numbers.
- **Rationale**: readable on GitHub, diffable, and verifiable without network.
  Workflow job **ids** are stable; display names contain matrix expressions.
- **Alternatives**: a YAML data file rendered into Markdown (rejected: a
  generator for ~30 rows adds a gate without adding truth); linking CI runs
  (rejected: run URLs are not checkable offline and go stale; ledgers keep
  run links).

## R2 — Status vocabulary

- **Decision**: Supported, Preview, Unverified, Unsupported, Planned,
  Deprecated. Supported requires a `lane:` token or a link to a committed
  evidence file (`specs/*/evidence.md`, `qualification.md`, `baseline.md`).
  Unverified requires the literal `NOT RUN` and an issue number.
- **Rationale**: matches the readiness prompt's "supported vs preview vs
  unsupported" and adds the two states the evidence actually shows
  (documented but never run; not built) plus the frozen console.

## R3 — Host protocol versioning statement

- **Decision**: the matrix's compatibility section names the range from
  `SUPPORTED_PROTOCOL_RANGE` and the test imports the constant, so a range
  change without a docs change fails.
- **Finding**: the Zellij → tmux switch did not bump the protocol; it is
  carried by additive capability flags (`tmux`, `zellij`) and the host-side
  deferral described in `docs/upgrading-to-tmux.md`. That is what the docs say.

## R4 — CLAUDE.md / AGENTS.md drift

- **Finding**: `AGENTS.md` lags `CLAUDE.md` in Active Technologies (an entry
  order/duplicate) and Project Structure comments (`setup.py`, `state/`,
  `terminal/`, `theme/`). Both pass `test_docs_structure.py` because it checks
  file names, not comments.
- **Decision**: make `AGENTS.md` identical to `CLAUDE.md` outside the
  `<!-- SPECKIT START -->…<!-- SPECKIT END -->` block (which each agent's
  context script writes in its own wording), and test that equality.
- **Alternative**: symlink (rejected: `.specify/init-options.json` sets
  `allow_symlinks: false`, and Windows checkouts).

## R5 — Governance checklist

- **Decision**: evaluate the organization governance tool's 32-check catalog
  by hand from public repository state and the read-only REST API. The tool
  itself is NOT RUN (it needs its own installation and an app connection).
- **Unreadable here**: Actions default workflow-token permissions and
  Dependabot alert status (the API proxy refuses those paths) → NOT VERIFIED,
  owner step in the issue.

## R6 — Secret and history review

- **Decision**: `detect-secrets` 1.5.0 over every blob reachable from any ref
  (excluding images, fonts and lockfiles), triaging high-signal types (private
  key, cloud key, chat token, secret keyword) by hand and classifying entropy
  hits by path family.
- **Alternative**: gitleaks (preferred, history-native) could not be fetched
  in this environment.
- **Rule**: no history rewrite without owner approval; a live credential
  would be reported out of band, not written into the repository.

## R7 — Tracked tool state

- **Finding**: `.maverick/checkpoints/*.json` (three run-state files from the
  first spec) have been tracked since `40b4ce4`; they hold a local workflow
  tool's resume state, no credentials and no personal paths.
- **Decision**: `git rm --cached`-equivalent removal from the tree plus a
  `.gitignore` rule; test that no tracked path matches the tool-state patterns.
  The tool's config `maverick.yaml` is not state and stays; its stale content
  is filed as an issue.

## R8 — Settings changes vs existing issues

| Gap | Existing issue | Action |
|---|---|---|
| Ruleset requires 7 of the 20 `required-checks.json` PR checks; auto-merge off | #93 (and spec 038's ledger points there) | reuse, no new issue |
| Settings hygiene follow-up from the first governance scan | #71 (all items ticked) | reconcile in ledger |
| Private vulnerability reporting disabled | none | new issue |
| No ruleset protects release tags | none | new issue |
| Dependabot security updates disabled; alerts unreadable | none | new issue |
| No description/topics; wiki on; Discussions decision; token-permission check | none | new issue |
| Docker base images not digest-pinned | none | new issue (deferred code change) |
| No Conventional Commits enforcement on PR titles (release-please relies on it) | none | new issue (deferred) |
| `maverick.yaml` stale | none | new issue (deferred) |

## R9 — Web console removal policy

- **Decision**: removal no earlier than the first release after the one that
  ships a working browser IDE for every host kind remo supports, and only
  after a dependency check finds nothing else needs the console; at least one
  release carries the removal notice in the changelog. Stated identically in
  README, the console guide and CONTRIBUTING (Principle VIII asks deprecations
  to name their removal release; the release is defined by that rule because
  its number is not known yet).
