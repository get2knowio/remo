# Feature Specification: Release Readiness Baseline

**Feature Branch** `034-release-readiness-baseline`

**Created** 2026-12-12

**Status** In review

## User Scenarios & Testing

### User Story 1 — Choose a supported install (Priority P1)

As a new or upgrading user, I can tell whether my requested release is
installable and select a supported path without silently changing channels.

**Independent Test**: Run the installer against stable, RC, helper, and
incomplete release fixtures. Check the public release feed and installer
using an isolated Linux tool directory.

1. **Given** a named version, **when** its manifest is missing, **then**
   installation stops and the requested version remains unchanged.
2. **Given** the stable feed contains no manifest-bearing stable product
   release, **when** someone requests the default install, **then** the
   installer explains why it cannot proceed. It does not claim that artifact
   publication is underway or select an RC or helper tag.
3. **Given** a legacy package-index install, **when** a manifest-backed
   release is available, **then** the existing installer migration path
   remains the supported path. A failed lookup must not remove the old copy.

### User Story 2 — Know what a release can claim (Priority P1)

As a release maintainer, I can evaluate a proposed release against the exact
source, artifacts, CI evidence, and platform coverage.

**Independent Test**: Compare the dated baseline with the referenced GitHub
metadata and check that uncovered qualification records state `NOT RUN`.

1. **Given** the repository and release evidence, **when** a maintainer
   evaluates stable promotion, **then** missing stable coverage is recorded
   as a release blocker with an explicit verification procedure.
2. **Given** Spec 033 and Spec 032 are still in progress, **when** a user
   reads the README, **then** the planned terminal and IDE capabilities are
   distinguishable from the current release.

## Requirements

- **FR-001** Reuse the GitHub Releases installer, channel selection, checksum
  checking, and migration behavior in Spec 031.
- **FR-002** Explain when no manifest-backed release is available on the
  requested channel. Keep exact pins exact and retain the stable/RC boundary.
- **FR-003** Record source ref, release and CI evidence, environment,
  dependencies, and verification outcome. Preserve a separate record for
  checks that require other platforms, services, or owner action.
- **FR-004** Document the supported product scope and release channel policy
  along with the difference between current and planned capabilities.
- **FR-005** Record the possible stable bridge and its qualification
  prerequisites. The repository owner decides any stable version and
  promotion through release-please.

## Clarifications

### Session 2026-12-12

- Q: Where do installer changes belong? → A: Retain Spec 031 as the
  authoritative design. Limit this change to reporting and verification.
- Q: When does the browser IDE become release-qualified? → A: When Spec 032
  is qualified after Spec 033. The SSH and IDE views share a project session
  on user-controlled infrastructure.
- Q: What if stable assets are absent? → A: Record a release blocker. Keep
  pre-release installation explicit and leave release promotion to the owner.

## Success Criteria

- **SC-001** The default, exact-pin, and RC paths have recorded outcomes
  against the public release feed and deterministic tests for missing or
  incomplete assets.
- **SC-002** The baseline records the source SHA, current release and
  artifact metadata, observed CI results, and limits of platform coverage.
- **SC-003** A maintainer can reproduce the checks and see the stable
  promotion criteria and owner decision still required.
