# Feature Specification: Provider Lifecycle, Persistence and Registry Safety

**Feature Branch**: `036-provider-lifecycle-qualification`

**Created**: 2026-12-15

**Status**: Draft

**Input**: Qualify the lifecycle of every provider remo advertises (the Incus
and Proxmox built-ins, the EC2 and Hetzner plugins) through the existing
provider descriptors and host protocol: create, configure, list, info, sync,
upgrade, resize, snapshot create/list/restore/delete and destroy, with
idempotency, interruption, stop/start, storage, owner tagging, resource scope
and paid-resource cleanup. Reconcile the Hetzner resize gap (#96) and the
EC2 smoke flake (#288). Fold in the small provider defects #12, #10 and #19.
Decide the Proxmox root SSH question (#75) only as far as secure support
requires, with no provider rewrite. Confirm that destructive actions are
explicit, that instance data and persistent home/project data are kept
apart, that snapshots and restores are consistent and recoverable, and that
no unrelated resource is ever removed. Qualify registry v2: atomic locking,
migration, reconciliation, duplicate names and scope, typed errors,
unavailable hosts, partial success, and backup/restore. Never treat an
inaccessible resource as a gone one.

## Clarifications

### Session 2026-12-15

Answered unattended: each answer is the recommended option, accepted on
the user's behalf.

- Q: When teardown fails, is interrupted or cannot reach the provider,
  should destroy keep or remove the registry entry? → A: Keep it, and
  remove the entry only after teardown succeeds. This supersedes Spec 018's
  "registry removal always, best-effort" ordering. The 018 test that pins
  removal after a failed teardown is replaced by one that pins retention.
  This is a deliberate behavior change, not a weakened gate.
- Q: What form should the explicit "forget a provider-managed entry" path
  take? → A: Extend the existing provider-neutral `remo remove NAME` with
  an explicit `--forget` flag. Without `--forget`, a provider-managed entry
  is still refused, as today. With it, the command confirms (or takes
  `--yes`) and warns that the provider resource is untouched and may keep
  billing. It never contacts the provider and needs no descriptor or
  factory change.
- Q: Where do the paid qualifications that are not on the scheduled lanes
  live (EC2 stop/start and auto-start readiness, EC2 and Hetzner snapshot
  restore, EC2 resize, every Proxmox verb)? → A: Only in a quickstart
  qualification checklist with exact commands and cleanup, recorded NOT
  RUN in the evidence with the approval each needs. The paid smoke lanes
  gain only #96's Hetzner resize and fresh-interpreter phase. The free
  Incus PR lane gains the memory-limit steps.
- Q: Which issues does this change close? → A: It closes #288, #12, #10
  and #19. It references #96 but leaves it open: #96 closes, and Spec 019
  T059 is checked, only after the first `main` paid run passes the new
  Hetzner steps. It references #75 and leaves it open as the Proxmox REST
  follow-up.
- Q: Does secure Proxmox support require the REST migration (#75) now?
  → A: No. Node access uses SSH with verified host identity (Spec 035), and
  the teardown fix (FR-003) stops an unreadable `/etc/pve` from looking like
  "container absent". Proxmox is recorded as limited scope: no CI lane, and
  root (or `/etc/pve`-readable) node SSH is required. The docs state this.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Destroy only what I asked for, and keep track of what survived (Priority: P1)

An operator destroys an instance. remo asks before it destroys anything
unless the operator passed `--yes`. It removes instance storage but keeps
persistent home/project data unless the operator asked for that data to be
removed too. It never touches a resource that does not belong to the named
instance. When the provider cannot be reached, or the teardown fails
partway, remo keeps the registry entry and reports a typed error, so the
operator can re-run `destroy`. A re-run after a partial teardown finishes
the job. If the resource really is gone, a re-run succeeds and removes the
entry.

**Why this priority**: This is the only path where a mistake destroys user
data, or leaves a billable resource running with no record in remo.

**Independent Test**: Use fakes for the provider teardown, snapshot lister
and confirmation. Cover decline, EOF, `--yes`, teardown failure, teardown
interruption, and the resource-already-gone case. Check that teardown
failure leaves the registry entry and that a re-run removes it. Check
teardown role logic with disposable fixtures: a container that does not
exist is "nothing to do", and an unreadable host state is a failure, not
"nothing to do".

**Acceptance Scenarios**:

1. **Given** a registered instance, **When** the operator runs `destroy`
   without `--yes` and declines (or stdin hits EOF), **Then** nothing is torn
   down, the registry is unchanged, and the exit code is 3.
2. **Given** a registered instance whose teardown fails, or whose provider
   is unreachable, **When** `destroy` runs, **Then** the registry entry is
   kept, the error names the instance and says to re-run `destroy`, and the
   exit code is 1. **Given** teardown is interrupted (Ctrl-C), **Then** the
   entry is kept and the interrupt propagates unchanged.
3. **Given** a registered instance whose provider resource was already
   deleted outside remo, **When** `destroy` runs, **Then** the teardown
   reports "nothing to tear down", the entry is removed, and the exit code
   is 0.
4. **Given** a host-scoped provider whose host state cannot be read
   (permission denied, daemon error), **When** teardown runs, **Then** it
   fails rather than reporting the container as absent.
5. **Given** an entry whose provider host is permanently gone, so neither
   `destroy` nor `sync` can reach it, **When** the operator explicitly asks
   to forget it from the local registry, **Then** remo confirms with a
   warning that any surviving resource keeps running and is not touched,
   and removes only that registry entry.
6. **Given** an instance with a persistent home/project volume or host
   mount, **When** `destroy` runs without the storage-removal flag, **Then**
   that persistent data is kept. The provider documentation states where
   each provider keeps it and which flag removes it.

---

### User Story 2 - Trust the registry under failure, concurrency and migration (Priority: P1)

The registry is remo's only record of what an operator owns. Two remo
processes can update it at the same time without losing a write. A corrupt,
truncated or newer-format file causes a typed error and is never
overwritten. A legacy store migrates once, keeps a backup, and can be
restored from that backup. Sync never removes an entry because a provider
or host could not be asked, or answered only in part. Duplicate names stay
apart in their own scope. No registry, backup or evidence file holds a
secret.

**Why this priority**: Losing or corrupting the registry orphans billable
resources and breaks every other command.

**Independent Test**: Run each guarantee against a scratch `REMO_HOME`.
Cover concurrent writers, a corrupt file, a newer-version file, legacy
migration and backup, duplicate names across scopes, and probes that fail
before or after the first page. Run the probe conformance check for every
installed provider.

**Acceptance Scenarios**:

1. **Given** N concurrent processes each adding a distinct entry, **When**
   they finish, **Then** all N entries are present and the file parses.
2. **Given** a corrupt or newer-version registry, **When** any command
   reads it, **Then** it fails with a typed, actionable error, and the file
   bytes are unchanged.
3. **Given** a provider whose listing fails before any result, **When**
   `sync` runs, **Then** it exits 1 and changes nothing. **Given** a listing
   that fails partway, **Then** additions and updates apply, removals are
   suppressed, and a warning says why.
4. **Given** the registry changed between plan and write, **When** `sync`
   applies, **Then** it refuses with a conflict error and writes nothing.
5. **Given** the same short name on two hosts, regions or providers,
   **When** commands resolve, sync, or destroy one of them, **Then** the
   other is never matched, updated or removed.
6. **Given** a migrated legacy store, **When** the operator restores the
   backup as documented, **Then** remo reads it again and migrates without
   loss.

---

### User Story 3 - Know which provider lifecycles are proven, and how (Priority: P2)

A maintainer can see, for every advertised provider verb, whether it has
real end-to-end evidence (a named CI lane or a recorded run), or a
documented limited/preview scope with the reason. Every paid or
account-changing qualification is scripted so that an approved person can
run it, and stays recorded as NOT RUN until then. The free Incus
pull-request lane carries everything it can for free.

**Why this priority**: Without it, "supported" means "has unit tests", and
a regression like #96's untested resize ships unnoticed.

**Independent Test**: Read the lifecycle evidence matrix. Each row names a
lane step, a recorded run, or a scope limit. Check that the paid-lane
changes keep the Incus-on-PR versus paid main/scheduled split. The
existing smoke-scope test pins that split.

**Acceptance Scenarios**:

1. **Given** the Hetzner paid lane, **When** it runs on `main`, **Then** it
   resizes the server, checks the new type with `info`, and then runs
   `resize` and `destroy` from a fresh interpreter in which `create` never
   ran (#96).
2. **Given** a pull request, **When** the smoke workflow runs, **Then** only
   the Incus job provisions anything, and it also qualifies the create-time
   memory limit and a resize of the limit (#19).
3. **Given** a paid qualification step that is not on a scheduled lane
   (EC2 stop/start and auto-start readiness, EC2 and Hetzner snapshot
   restore, EC2 resize, every Proxmox verb), **When** a maintainer reads the
   evidence, **Then** it is scripted, marked NOT RUN, and names the approval
   it needs.

---

### User Story 4 - Provider fixes that keep the paid lanes green (Priority: P2)

The known provider defects do not recur. The deacon install no longer
depends on a temp directory surviving between tasks (#288a). EC2 snapshot
commands survive a transient read in which the root volume mapping is
missing, and still never resolve a terminated instance (#288b, after #325).
The Hetzner role reads volume results defensively (#12). An EC2 instance
that remo auto-starts accepts SSH before remo connects to it directly (#10).
`remo incus create --memory` and `remo incus resize --memory` limit a
container's memory, and the docs recommend a limit (#19).

**Why this priority**: These fixes keep the paid lanes green and the
qualification evidence trustworthy.

**Independent Test**: Run unit and plugin tests with injected clocks and
fakes. These cover the retry budget and its exhaustion, readiness success
and timeout, and the defensive Ansible expressions. Run a disposable
Ansible check for the deacon staging directory.

**Acceptance Scenarios**:

1. **Given** a live EC2 instance whose first describe has no root mapping,
   **When** `snapshot list` runs, **Then** it retries within a bounded
   budget and succeeds. When the budget runs out, it fails with a typed
   error that names the instance.
2. **Given** an auto-started EC2 instance on direct access, **When**
   `remo shell` connects, **Then** remo waits for port 22 up to a bounded
   timeout. On timeout, it warns and still attempts the connection.
3. **Given** the deacon install runs, **When** the temp directory would
   have vanished, **Then** the role recreates its fixed staging directory
   before extraction and cleans it up afterwards.

### Edge Cases

- Teardown interrupted by Ctrl-C: the entry is kept, and a re-run destroys
  what is left.
- Destroy of an entry whose resource is already gone: the operation is
  idempotent and succeeds (VII).
- A provider responds, but the response says the operator is not
  authorized. remo reports it as a failure, never as "absent".
- A name is reused within an hour of a terminated EC2 instance: lookups
  exclude terminated and shutting-down instances (#325).
- A snapshot is still pending when destroy or delete runs: the operation
  refuses with a status hint and never orphans the snapshot silently.
- A crash-consistent snapshot of a running instance: the documentation
  says what consistency each provider gives.
- The registry lock is unavailable (ENOLCK on network filesystems): the
  one-time degraded-lock warning applies, as it does today.
- A plugin is uninstalled: its entries are kept verbatim and warned about,
  never dropped.

## Requirements *(mandatory)*

### Functional Requirements

**Destroy and data safety**

- **FR-001**: Destroy MUST require explicit confirmation unless `--yes` is
  given. EOF or decline MUST abort with exit 3 before any snapshot cleanup
  or teardown changes anything.
- **FR-002**: When teardown raises, is interrupted, or the provider cannot
  be reached, destroy MUST keep the registry entry and surface a typed
  error that tells the operator to re-run `destroy`. Registry removal MUST
  happen only after teardown succeeds (supersedes Spec 018's "registry
  removal always, best-effort").
- **FR-003**: Each provider's teardown MUST be idempotent. It MUST report
  success when the resource is definitively absent, and MUST fail when it
  cannot determine existence (unreadable host state, daemon or
  authorization error). It MUST never treat "could not ask" as "not found".
- **FR-004**: `remo remove NAME --forget` MUST deregister a
  provider-managed entry from the local registry without contacting the
  provider. It requires confirmation or `--yes`, and its prompt MUST warn
  that any surviving resource is untouched and may keep billing. Without
  `--forget`, provider-managed entries are refused as today.
- **FR-005**: Destroy MUST keep persistent home/project storage unless the
  provider's storage-removal flag is given, and MUST NOT remove resources
  outside the named instance's scope (owner tag or name scope).

**Registry and reconciliation**

- **FR-006**: Registry writes MUST stay atomic and serialized through
  `core/registry.py`. Concurrent writers MUST NOT lose updates.
- **FR-007**: A corrupt, unparsable or newer-version registry MUST cause a
  typed error and MUST leave the file unchanged.
- **FR-008**: Legacy migration MUST keep a non-clobbering backup. The
  documented restore of that backup MUST round-trip.
- **FR-009**: Sync MUST NOT remove an entry unless that provider's probe
  completed. A probe that fails before its first result MUST raise the
  probe error. A partial probe MUST report itself incomplete. Every
  installed provider MUST pass one generic conformance check for this.
  Core MUST NOT name any provider type.
- **FR-010**: Same-named entries in different scopes (host, region,
  provider) MUST NOT match, update or remove each other.
- **FR-011**: The registry, its backups and the qualification evidence MUST
  NOT contain secrets or credentials.

**Lifecycle qualification**

- **FR-012**: The spec MUST ship a lifecycle evidence matrix. It covers
  every advertised verb for each provider, with real evidence (lane step or
  run reference), a NOT RUN entry with the approval it needs, or a
  documented limited/preview scope.
- **FR-013**: The Hetzner paid lane MUST add a resize step verified with
  `info`, and a phase that runs `resize`/`destroy` from a fresh interpreter
  in which `create` never ran (#96).
- **FR-014**: The free Incus pull-request lane MUST qualify the create-time
  memory limit and its resize (#19). The PR/paid trigger split MUST remain
  as pinned.
- **FR-015**: Paid qualifications not on a scheduled lane MUST be scripted
  as a quickstart checklist (exact commands, assertions and cleanup) and
  recorded as NOT RUN, with the approval each one needs. Nothing in this feature may
  create, modify or delete real cloud resources or dispatch a paid run.
- **FR-016**: Proxmox root SSH (#75) MUST be assessed for secure support.
  If node access with verified host identity is sufficient, record Proxmox
  as limited scope (no CI lane, root/node SSH required) and keep #75 open as
  the REST follow-up. There is no provider rewrite.

**Provider fixes**

- **FR-017**: The deacon role MUST download and extract into a fixed
  staging directory that it ensures exists immediately before extraction,
  and MUST remove that directory afterwards (#288a).
- **FR-018**: EC2 root-volume lookup MUST retry within a bounded,
  injectable budget while a live instance has no root mapping, then fail
  with a typed error naming the instance (#288b).
- **FR-019**: Every Hetzner role access to a registered result's nested
  attributes MUST use `| default()` (#12, Principle V).
- **FR-020**: After auto-starting an EC2 instance with direct access, remo
  MUST wait for the SSH port up to a bounded timeout, warn on timeout, and
  then connect (#10). The wait helper MUST be provider-neutral.
- **FR-021**: The documentation MUST describe the Incus memory limit at
  create and resize, each provider's snapshot consistency, destroy's
  storage semantics, and the forget path.

### Key Entities

- **Registry entry**: the local record of one host (type, name, host, user,
  instance id, access mode, region, host user). It holds no secrets.
- **Probe result**: discovered hosts plus a completeness flag. Only a
  complete probe may drive removal.
- **Lifecycle evidence row**: provider × verb → evidence kind (lane step,
  recorded run, NOT RUN with approval, limited scope) plus a reference.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In 100% of tested failure modes (teardown error, interrupt,
  unreachable provider, unreadable host state), destroy keeps the registry
  entry. A re-run after recovery completes.
- **SC-002**: Every installed provider passes the probe conformance check.
  Zero removals occur on an incomplete or failed probe.
- **SC-003**: Concurrent-writer tests finish with zero lost entries. Corrupt
  and newer-version files stay byte-identical.
- **SC-004**: Every advertised provider verb has a row in the evidence
  matrix. No row claims a pass without a reference.
- **SC-005**: The Incus PR lane gains the memory-limit steps at zero cloud
  cost. The paid lane changes are limited to #96's resize and fresh
  interpreter phase.
- **SC-006**: #288's two failure modes, #12 and #10 each have a test that
  fails before the fix and passes after it.

## Assumptions

- PR #325 already fixes #288's snapshot failure on re-run (the terminated
  instance with the same name). FR-018 hardens the remaining transient
  case. The intermittent SSM `TargetNotConnected` drop (PR #328's
  diagnostic step) is out of scope and stays untouched.
- Spec 037 qualifies the SSM connector, transport, SSH forwarding and
  copy. This spec does not edit connector code or spec 025.
- No registry schema change is needed.
- The local registry stays authoritative for the forget path. The provider
  may still hold the resource, which `sync --all` can re-adopt later.
- Specs 033 and 032 own host-session and browser IDE lifecycle. This spec
  does not touch them.
- Issue disposition: the change closes #288, #12, #10 and #19. #96 stays
  open until the first `main` paid run passes its new steps. #75 stays open
  as the REST follow-up.
- Remote CI (the full Python matrix plus the Incus PR smoke) is the
  authority. Paid lanes run after merge, under the existing cost policy.
