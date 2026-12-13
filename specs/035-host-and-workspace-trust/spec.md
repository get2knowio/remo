# Feature Specification: Host and Workspace Trust

**Feature Branch** `035-host-and-workspace-trust`

**Created** 2026-12-13

## User Scenarios & Testing

### User Story 1 — Provision and configure a trusted SSH host

An operator can enroll a verified host identity, configure that host through
its supported SSH alias or transport, and rotate its key explicitly. An
unexpected key change stops the operation before host configuration runs.

**Independent test**: Use a disposable SSH server and a scratch trust store.
Check the enrolled key, aliases and custom ports, then change the server key
and check refusal. Credentialed provider and SSM verification depends on an
approved test environment.

### User Story 2 — Keep permission to start and configure explicit

An unattended attach with no affirmative response leaves tools unchanged.
Opening a cloned or adopted workspace uses a scoped trust decision for any
repository-controlled lifecycle hooks.

**Independent test**: Exercise EOF, refusal, and affirmative consent through
the production entry points. Verify argument construction and verify that
noninteractive execution cannot confer persistent trust by default.

### User Story 3 — Install verified tooling

Provisioning selects a supported architecture, verifies downloaded executable
assets before activation, and leaves the prior tool usable on verification
failure. The installed tool version can be traced to its declared pin.

**Independent test**: Assert the known digests and correct architecture
selection. Use fixtures for a missing or mismatched digest and unsupported
architecture. Check idempotency and the reference runtime path.

### User Story 4 — Keep the frozen console within its current trust boundary

Operators can identify the legacy console's single-user boundary and configure
an appropriate private endpoint. Host identity, local paths and command
arguments continue to use existing typed validation and redaction boundaries.

**Independent test**: Review the bind and adoption defaults and use existing
trust and redaction checks. Record deployment qualification that requires
infrastructure outside the test environment.

## Requirements

- **FR-001** Enforce SSH key validation for Remo-managed configuration. Reuse
  available operator trust or trustworthy provider identity evidence and fail
  safely where the target cannot be verified.
- **FR-002** An unanswered prompt must never authorize a mutation. Keep
  explicit consent and the existing `--yes` and dry-run interfaces.
- **FR-003** Pin downloaded tools and verify published digests for supported
  builds. Do not download from a fallback architecture or activate an
  unverified artifact. Reuse the tmux and browser IDE specifications for
  tooling that belongs to those implementations.
- **FR-004** Do not grant persistent Deacon workspace trust automatically.
  Scope operator trust to the workspace and preserve the explicit supported
  runtime fallback. Record advisory and compatibility checks with their limits.
- **FR-005** Use existing validation and redaction boundaries for defensive
  review of SSH, registry, command arguments, privileges, and plugin discovery.
  Keep the frozen console private to the operator's trust domain.
- **FR-006** Record exact test refs, tested scope, observed failures, provider
  qualifications that could not be run, and existing issue anchors.

## Clarifications

### Session 2026-12-13

- Q: Should an unverified host be configured automatically? → A: Require an
  operator-approved or independently verified identity. Keep rotation explicit.
- Q: Should EOF accept a displayed default? → A: Require an actual response.
  An interactive blank line can still select the displayed default.
- Q: Should trust be remembered by opening a repository? → A: Persistent
  trust requires an explicit operator decision for that workspace.
- Q: Where do future tmux and browser packages belong? → A: Keep their
  implementation and qualification in Specs 033 and 032.

## Success Criteria

- Unknown or changed SSH identity prevents configuration.
- Unanswered confirmations cause no configuration or upgrade.
- Supported tools have traceable pins and integrity checks before activation.
- Operator docs describe trust enrollment, rotation, workspace hooks and the
  legacy console boundary.
- The evidence record distinguishes local tests from provider and platform
  qualification.
