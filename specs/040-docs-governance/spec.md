# Feature Specification: Documentation, Support Matrix and Repository Governance

**Feature Branch**: `040-docs-governance`

**Created**: 2026-12-17

**Status**: Draft

**Input**: Launch-readiness work for documentation and repository governance.
Reconcile the public documentation (README, install and upgrade guide, local
and provider guides, feature history, `CLAUDE.md`/`AGENTS.md`) with what the
current candidate actually does; publish a support matrix in which every
workstation, host, engine, provider and transport combination is labelled
supported, preview, unverified, unsupported or planned and traces to recorded
evidence; give operators one handbook for day-two work; give contributors one
guide for the provider contract, generated types, testing and issue
reproduction; audit repository governance (protected refs, required gates,
permissions, pinned actions, dependency and vulnerability reporting, tracked
state, secret history) and either remediate each finding in the repository or
assign it to the owner as an issue. Existing issue anchors: #71, #93, #94, #52,
#207, #217, #278.

## Context

### What already exists (link to it, do not duplicate)

- **Install and release trust** (specs 031, 034, 038): `install.sh`, channels,
  checksum and attestation verification, `docs/install.md`, `SECURITY.md`
  "Release integrity", `.github/required-checks.json`, the release qualify gate.
  Spec 034's `baseline.md` and spec 038's `qualification.md` are the release
  evidence ledgers.
- **Host trust and workspace trust** (spec 035): `docs/ssh-host-trust.md`,
  `docs/workspace-trust.md`.
- **Provider lifecycle** (spec 036): `docs/providers.md` "Destroy and data
  safety", "Registry backup and recovery", "Provider and verb support";
  `specs/036-provider-lifecycle-qualification/evidence.md`.
- **Transports** (spec 037): `docs/transports.md` capability table;
  `specs/037-transport-qualification/evidence.md`.
- **Operational experience** (spec 039): `docs/getting-started.md`,
  `docs/automation.md`, `docs/costs.md`, `remo doctor`, `remo list`.
- **Terminals** (spec 033): tmux sessions, `docs/upgrading-to-tmux.md`.
- **Browser IDE** (spec 032): only the host role exists; `remo ide` is not
  built (#335, #336). No document may present it as available.
- **Web console**: deprecated and frozen (`docs/web-session-interface.md`).
- **Provider plugins** (spec 027): `docs/provider-plugins.md`,
  `docs/providers.md`.
- **Generated types** (spec 020): `docs/maintaining-generated-types.md`.

### Out of scope

New product behavior; changes to any GitHub repository setting, ruleset,
label or account (owner actions, filed as issues); history rewriting; closing
issues; publishing, tagging or releasing; paid-provider or other live runs that
need accounts or hardware this work does not have (recorded as NOT RUN).

## Clarifications

### Session 2026-12-17

Answers chosen by the pipeline (the owner is not available interactively);
each is the recommended or most defensible option.

- Q: Where does the support matrix live, and in what form? → A: One public
  page, `docs/support-matrix.md`, as Markdown tables with a fixed status
  vocabulary and an evidence column. A test parses it; no generated data file
  (the matrix is small and a reviewer reads it directly).
- Q: What does "supported" require? → A: At least one automated CI job or a
  recorded qualification run in a committed evidence file exercising the row's
  core path. A row with only a design argument is **Unverified** and says NOT
  RUN with its tracking issue.
- Q: Where do governance audit findings go, given the instruction to keep them
  private? → A: The public repository records only facts already visible to
  anyone (file contents, public settings states) and their remediation or
  tracking issue. If the secret-history review finds a live credential, its
  location is not written into the repository; it is reported to the owner out
  of band and the ledger says only that a finding exists. Repository policy
  (what is required and why) is public in `docs/governance.md`.
- Q: Should stale issues be commented on or closed? → A: Neither. The ledger
  records, per anchor issue, its current evidence and a recommended owner
  action. No issue is closed by this work.
- Q: How are the governance settings changes delivered? → A: One GitHub issue
  per independent settings change, each with exact steps, and only where no
  open issue already tracks it (#71 and #93 are reused, not duplicated).
- Q: Handbook form — new prose or index? → A: A task-oriented handbook that
  states the rule for each topic in a few sentences and links to the
  authoritative section; it does not copy procedures that already exist.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Know whether my setup is supported (Priority: P1)

As a prospective user, I can look up my workstation, the host I want to use,
its container engine, the provider and the transport, and see whether that
combination is supported, in preview, unverified, unsupported or planned, and
what evidence the claim rests on.

**Why this priority**: an announcement without a truthful matrix invites users
onto paths nobody has run.

**Independent Test**: parse `docs/support-matrix.md`; every row has a status
from the vocabulary and an evidence cell whose repository paths exist; every
**Supported** row cites a CI job that exists in a workflow file or a committed
evidence file; native Windows and WSL2 are separate rows; no IDE row is
Supported while the CLI has no `ide` command.

**Acceptance Scenarios**:

1. **Given** a Windows user, **when** they read the matrix, **then** native
   Windows reads Unsupported with the reason, and WSL2 reads Unverified with
   the tracking issue for its qualification run.
2. **Given** a reader who wants a browser IDE, **when** they read the matrix,
   **then** the IDE row reads Planned with its tracking issues, and the legacy
   web console reads Deprecated.
3. **Given** an evidence link in the matrix, **when** a maintainer follows it,
   **then** it reaches an existing file, workflow job or issue.

---

### User Story 2 — Docs match the candidate (Priority: P1)

As a user upgrading from an older remo, I find current, non-contradictory
instructions for install, upgrade and migration (package-index installs,
Zellij hosts, the frozen web console, the `aws` → `ec2` rename, registry
format v1 → v2) and a statement of which host protocol versions this CLI
speaks.

**Why this priority**: stale instructions are the most common cause of a
failed first run after an announcement.

**Independent Test**: docs tests assert the compatibility section names the
CLI's supported host-protocol range as the code defines it, every migration
guide it lists exists, no public page presents the browser terminal console
as new or recommended, the web removal policy states at least one release of
notice and the replacement precondition, and `CLAUDE.md` and `AGENTS.md`
agree on their shared sections.

**Acceptance Scenarios**:

1. **Given** the CLI's supported host-protocol range changes, **when** the
   docs are not updated, **then** a test fails.
2. **Given** a reader of the README's web section, **when** they read it,
   **then** it is a short legacy notice pointing to the frozen-console guide,
   not a feature pitch.
3. **Given** the uninstall instructions, **when** a user follows them,
   **then** they match the installer's actual install tools (uv or pipx).

---

### User Story 3 — Operate remo safely (Priority: P2)

As an operator, I have one handbook covering SSH host trust, credentials,
local and remote provisioning, costs, safe snapshot and restore, registry
backup, upgrade, teardown, the container stop rule, the IDE network boundary
and troubleshooting, each linking to the authoritative procedure.

**Independent Test**: the handbook contains every required topic heading;
every relative link and anchor resolves; every `remo` command in it exists in
the CLI.

**Acceptance Scenarios**:

1. **Given** an operator about to destroy a host, **when** they read the
   teardown topic, **then** they learn the registry-entry retention rule and
   the storage-removal flags, with links.
2. **Given** an operator asking about IDE exposure, **when** they read the IDE
   boundary topic, **then** it states that no browser IDE is available yet and
   what boundary the planned design keeps, without claiming it is built.

---

### User Story 4 — Contribute and report reproducibly (Priority: P2)

As a contributor, I find the provider contract and entry-point API, how
generated types are refreshed, how to run each test suite as CI does, and how
to write a reproducible issue; issue and pull-request templates ask for the
details maintainers need.

**Independent Test**: CONTRIBUTING has the required sections with resolving
links; the issue forms parse as YAML and require version, workstation OS,
host kind/provider and reproduction steps; the PR template names the quality
gates.

---

### User Story 5 — Governance is audited and every finding has an owner (Priority: P2)

As the maintainer, I can see the repository's governance policy, the current
state of each governance check, and for each gap either the in-repo fix or the
owner issue with exact steps.

**Independent Test**: every third-party action reference in every workflow and
composite action is pinned to a full commit SHA (test); no tool-run state is
tracked (test); `docs/governance.md` names the required-checks source of truth
and the vulnerability-reporting route; the ledger lists each audited check
with PASS/FAIL/NOT VERIFIED and a fix or issue number.

**Acceptance Scenarios**:

1. **Given** a workflow adds an action pinned to a tag, **when** tests run,
   **then** they fail naming the file and reference.
2. **Given** a settings gap (for example private vulnerability reporting
   disabled while the security policy points reporters to it), **when** the
   audit runs, **then** an issue with exact steps exists and the ledger cites
   it.

---

### User Story 6 — Old issues and specs reconciled (Priority: P3)

As the maintainer, I see for each anchor issue and each earlier readiness spec
what evidence now exists and what action is recommended, without bulk closure.

**Independent Test**: the ledger has one row per anchor issue with state,
evidence and recommended action.

### Edge Cases

- A matrix row whose only evidence is a CI job that does not run on pull
  requests (paid smoke lanes): allowed for Supported, and the row states the
  lane and its trigger.
- A row whose last live run failed (for example a paid lane): stays at its
  status only if a later green run exists; otherwise it says so and links the
  failure issue.
- A settings state this environment cannot read: recorded NOT VERIFIED with
  the step the owner uses to check it.
- Secret scan hits on test fixtures, digests and placeholders: classified and
  counted, not listed value by value.
- A document link to a GitHub URL (issue, run): not resolved by tests (no
  network); only repository-relative links are checked.

## Requirements *(mandatory)*

### Functional Requirements

**Support matrix**

- **FR-001**: `docs/support-matrix.md` MUST cover workstation OS, host kind,
  container engine and devcontainer runtime, provider, transport, Python
  version and optional components (SSM connector, browser IDE, legacy web
  console).
- **FR-002**: Each row MUST carry exactly one status from: Supported, Preview,
  Unverified, Unsupported, Planned, Deprecated; the page MUST define each.
- **FR-003**: Each row MUST carry evidence: repository paths that exist, CI job
  names that exist in a workflow, or issue numbers. Supported rows MUST cite a
  CI job or a committed evidence file. Unverified rows MUST say NOT RUN and
  cite a tracking issue.
- **FR-004**: Native Windows and WSL2 MUST be separate rows; native Windows is
  Unsupported.
- **FR-005**: No row MAY claim the browser IDE as Supported or Preview while
  the CLI has no `ide` command.
- **FR-006**: README, `docs/install.md`, `docs/getting-started.md` and
  `docs/transports.md` MUST link to the matrix.

**Docs reconciliation and compatibility**

- **FR-010**: The matrix page MUST have a "Versions and compatibility" section
  stating the host protocol range the CLI accepts (as defined in code), what a
  mismatch looks like and how to fix it, and listing each migration guide:
  package index → GitHub Releases, Zellij → tmux, web console freeze, `aws` →
  `ec2`, registry v1 → v2.
- **FR-011**: No public page MAY present the browser terminal console as new
  or recommended; the README web section MUST be a short legacy notice.
- **FR-012**: The web console removal policy MUST state at least one release
  of notice and that removal waits for a working replacement and a dependency
  check, consistently in README, `docs/web-session-interface.md` and
  CONTRIBUTING.
- **FR-013**: README intro MUST describe tmux sessions as current and the IDE
  as planned; uninstall MUST match the installer's tools.
- **FR-014**: `CLAUDE.md` and `AGENTS.md` MUST be identical outside the
  speckit-managed block (each agent's context script writes that block in its
  own wording); a test MUST enforce it.
- **FR-015**: `docs/feature-history.md` MUST gain an entry for this spec.

**Operator handbook**

- **FR-020**: `docs/operator-handbook.md` MUST have a section for each of: SSH
  host trust; credentials; local provisioning; remote provisioning; costs;
  snapshots and restore; registry backup; upgrades; teardown; the container
  stop rule; the IDE network boundary; troubleshooting.
- **FR-021**: Each section MUST link to the authoritative existing section and
  MUST NOT restate procedures at length.
- **FR-022**: All relative links and anchors in the new and changed docs MUST
  resolve; every `remo` command in the handbook MUST exist in the CLI.

**Contributor guide and templates**

- **FR-030**: CONTRIBUTING MUST have sections for: the provider contract and
  entry point; generated types; running tests as CI does; reproducing an issue.
- **FR-031**: The repository MUST ship issue forms (bug report, feature
  request, config pointing security reports to private reporting) and a PR
  template naming the quality gates.

**Governance**

- **FR-040**: `docs/governance.md` MUST state: protected refs and the
  required-checks source of truth, workflow token permissions policy, action
  and dependency pinning, dependency update cadence, vulnerability reporting
  route, tracked-state rule, secret handling, and that history is never
  rewritten without owner approval.
- **FR-041**: Every third-party `uses:` in `.github/workflows/*` and
  `.github/actions/*` MUST be pinned to a 40-hex commit SHA; a test MUST
  enforce it repo-wide.
- **FR-042**: Tool-run state (`.maverick/checkpoints/`) MUST NOT be tracked; a
  test MUST guard tracked-state paths.
- **FR-043**: The evidence ledger MUST record the governance audit: each check
  with result and fix or issue; the secret-history scan's tool, scope and
  classified result; settings that could not be read as NOT VERIFIED.
- **FR-044**: Each repository setting change MUST be an issue with exact steps
  unless an open issue already tracks it.
- **FR-045**: Public docs added by this spec MUST NOT link to private
  workspaces or contain account identifiers; a test MUST guard it.

**Reconciliation and ledger**

- **FR-050**: `specs/040-docs-governance/evidence.md` MUST record source ref,
  environment, commands with counts, pass/fail/skip, NOT RUN items with
  issues, and the anchor-issue reconciliation table.
- **FR-051**: Deferred work MUST be GitHub issues, never inline TODOs.

### Key Entities

- **Matrix row**: area, combination, status, evidence, notes.
- **Governance check**: id, expectation, observed state, result, remedy.
- **Anchor issue reconciliation**: issue, state, evidence, recommended action.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 100% of matrix rows carry a valid status and resolvable
  evidence; tests fail on any unresolvable path or unknown status.
- **SC-002**: 0 unpinned third-party action references across workflows and
  composite actions.
- **SC-003**: 0 broken relative links or anchors in the new and changed docs.
- **SC-004**: Every governance check in the audit has a result and either an
  in-repo fix or an issue number (0 unowned findings).
- **SC-005**: Built wheels install in a clean environment and every `remo`
  command named in the getting-started guide and the handbook resolves in the
  installed CLI.

## Assumptions

- The audit uses the 32-check catalog of the organization's governance tool as
  a checklist, evaluated by hand from public repository state; the tool itself
  is not run against this repository (NOT RUN: it needs an installation this
  environment does not have).
- GitHub settings this environment cannot read through its API proxy (Actions
  default token permissions, Dependabot alert status) are NOT VERIFIED.
- Live install/upgrade runs against a stable product release are NOT RUN until
  a manifest-bearing stable release exists (#347).
