# Feature Specification: Optional SSM Connectivity and Supported Transport Qualification

**Feature Branch**: `037-transport-qualification`

**Created**: 2026-12-15

**Status**: Draft

**Input**: User description: "Optional SSM connectivity and supported transport qualification. SSM is an optional transport, not a mandatory account or product. Continue spec 025 and its manual gates; verify the connector install pin uses an actual release that carries the connector with no frozen PyPI fallback; prove attach/resize/Unicode/reconnect/errors or preview-label the connector and remove any general-availability claim. Separate the SSM shell from any browser IDE transport. Qualify ordinary SSH local port forwarding (loopback bind, target, collision, cleanup) and file-copy paths/permissions/errors; no host migration. Document reachability, authentication and limits." (Issues #207, #224, #208, #210, #223, #246.)

## Context

Remo reaches a host in one of four ways today:

| Transport | What dials what | Built by |
|-----------|-----------------|----------|
| **Direct SSH** | the workstation dials the host's sshd | every provider and `remo add` |
| **SSH over SSM** (EC2) | the workstation's SSH runs through an AWS Session Manager port session; the instance dials out to AWS | the EC2 provider plugin's proxy hook |
| **SSM connector** | a caller opens an AWS Session Manager *shell* session on an enrolled connector, which then dials the target over SSH | spec 025 |
| **Local host** | no network at all | spec 029 |

On top of the first two sit three everyday capabilities: an interactive shell or
project attach (`remo shell`, `remo resume`), **local port forwarding**
(`remo shell -L`, `remo resume -L`), and **file copy** (`remo cp`). The connector
offers only the first of these.

This feature does two things, and adds no new transport:

1. **It makes the optional SSM connector honest.** Spec 025 is fully built, but its
   live gate (SC-008, issue #207) is still open. One live lab run (2026-09-29,
   recorded on #207) proved a single shape — an unprivileged Ubuntu 24.04 LXC on
   Proxmox exposing itself — *before* remo switched its session multiplexer from
   Zellij to tmux (spec 033). Everything else that the docs present as a property
   of the connector (attach to the same tmux session, resize, Unicode, reconnect,
   reaching another host, the Hetzner self-target shape, registration surviving a
   restart, clean re-enrollment) is unproven. This change cannot run the live gate
   (it needs an authorized AWS test account and real hosts, and no cloud spend or
   account change is permitted here), so the connector is labelled **preview** and
   every claim about it is scoped to what was actually tested. Two enrollment
   defects found by that lab run (issue #224) are fixed. SSM stays optional:
   nothing in ordinary SSH use requires an AWS account.
2. **It qualifies the transports remo already depends on.** Port forwarding and
   file copy were never tested against a real SSH server. Measured against one
   (OpenSSH 9.6), both have defects — a forward that can listen on every network
   interface and outlives the session that opened it, a forward that fails
   silently, a copy that recurses when the user did not ask it to, a copy that
   breaks on a path containing a space — and `remo resume` gives up on slow
   transports because its 5-second budget includes connection setup (issue #246).

### Relationship to spec 025

This spec **references and extends** spec 025; it does not compete with or replace
it. Spec 025's contract (the `remo-attach` document v1, the encoded target, the
error-line codes, the exposure gate, the run-as backstop) is unchanged. Spec 025's
documents are amended only where a claim must change, and each amendment is
marked as such and points here. SC-008 stays spec 025's gate; this spec redesigns
how it is executed and records its status.

## Clarifications

### Session 2026-12-15

- Q: Is this new work or a continuation of spec 025? → A: New, separately scoped
  work (transport qualification across SSH, SSH-over-SSM, the connector and the
  local host) that extends spec 025. Spec 025's tasks are complete; only its live
  gate remains, and that gate is redesigned and tracked here without reopening
  spec 025's implementation.
- Q: How long may resume spend establishing the connection before the lookup? →
  A: A fixed 30-second connection allowance (enough for SSH over SSM, which
  commonly takes 5–15 s), separate from the unchanged 5-second lookup budget; not
  a user setting.
- Q: When a download names several sources and one is a directory but `-r` is
  absent, what happens to the other sources? → A: Same as POSIX `cp` without
  `-r`: the regular files are copied, each directory is refused by name, and the
  command exits non-zero. Uploads keep their existing behavior of refusing before
  any transfer (the check is local and free).
- Q: Besides help text and docs, should `remo connector enroll` itself say the
  connector is a preview? → A: Yes — one line on standard error at the start of
  enrollment. `remo connector attach` prints nothing extra (its output is the
  caller's PTY and the error-line contract must stay unchanged).
- Q: If enrollment cannot reach the connector to find out whether it is already
  registered, what does it do? → A: Refuse with an actionable message naming
  the host and the reason, before prompting for a code or running automation —
  never guess either way.
- Q: How does enrollment decide that the enrolling CLI "is an installed
  release"? → A: From the install origin remo already records (spec 031): a
  release install made by the installer, or an installed (non-editable, non-VCS)
  distribution whose version is an exact final or release-candidate version. A
  source/editable checkout or a VCS install is never treated as a release, even
  when its version string equals a published one.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Port forwarding that stays private and ends with the session (Priority: P1)

A developer runs `remo shell myhost -p app -L 3000` to reach a dev server
running on the host. The forward listens only on their own machine's loopback
interface, even if their personal SSH configuration says otherwise. If port 3000
is already taken on their machine — by another program, or because they named it
twice — they are told so before any connection is made. If the forward cannot be
established, the command fails with a clear message instead of opening a session
that silently has no tunnel. When they leave the session, the forward is gone: a
second `remo shell -L 3000` a moment later succeeds, and nothing is left
listening.

**Why this priority**: A forward that listens on every interface exposes a
development server to the developer's whole network. A forward that outlives its
session holds the port and makes the next attempt fail with a misleading "port in
use". Both were measured against a real SSH server.

**Independent Test**: Against a real SSH server started for the test, open a
session with a forward; confirm the forward reaches the remote service, listens
only on loopback even when the user's SSH configuration requests gateway ports,
and stops listening once the session ends — including when a shared connection
to the same host already existed before the session started.

**Acceptance Scenarios**:

1. **Given** a user SSH configuration with gateway ports enabled, **When** the
   user forwards a port, **Then** the forward listens on the loopback address
   only.
2. **Given** an existing shared (multiplexed) connection to the host, **When**
   the user opens a session with a forward and then exits it, **Then** the
   forwarded port is no longer listening after the session ends.
3. **Given** no shared connection, **When** the user opens a session with a
   forward and exits it, **Then** the forwarded port is no longer listening
   after the session ends.
4. **Given** a local port already in use by another program, **When** the user
   asks to forward it, **Then** the command refuses before connecting, names the
   port, and exits non-zero — on every supported workstation operating system.
5. **Given** the same local port named twice in one command, **Then** the
   command refuses before connecting and names the port.
6. **Given** a forward that the SSH client cannot establish (for example the
   port is taken between the check and the connection), **Then** the connection
   fails with a non-zero exit and an actionable message; no session runs without
   its tunnel.
7. **Given** a malformed forward (`abc`, `0`, `70000`, `1:2:3`, empty), **Then**
   the command refuses with the same typed, actionable error style as every other
   remo refusal, and exits non-zero.
8. **Given** the local host (no SSH), **When** the user asks for a forward,
   **Then** the existing refusal is unchanged.
9. **Given** an EC2 host reached through SSH over SSM, **Then** the forward
   behaves exactly as for direct SSH (same bind address, same cleanup, same
   failure handling).

---

### User Story 2 - File copy that does what was asked and fails loudly (Priority: P1)

A developer copies files to and from a host with `remo cp`. Copying a directory
requires `-r` in both directions; without it, the directory is refused by name
and none of it is copied, instead of silently recursing on a download. Paths with spaces or quote
characters work, and so do connection settings whose values contain them. File
modes are preserved. Every failure — a missing source, an unknown host, the local
host, rsync missing on either side, a missing remote path, a permission error —
ends with a message that says what went wrong and what to do, and a non-zero
exit.

**Why this priority**: Copy is the other everyday transport path. A copy that
recurses unasked can pull a huge tree onto a laptop; a copy that breaks on a
path with a space breaks for any user whose trust-store path or file has one.

**Independent Test**: Against a real SSH server with rsync, upload and download
files and directories (with and without `-r`), paths with spaces and quotes, a
known-hosts path with a space, multiple sources, and trailing-slash forms; check
contents and modes; drive each error path and check the message and exit code.

**Acceptance Scenarios**:

1. **Given** a remote directory, **When** the user downloads it without `-r`,
   **Then** the command refuses with a message naming the directory and the
   `-r` flag, copies no part of that directory, and exits non-zero.
2. **Given** a local directory, **When** the user uploads it without `-r`,
   **Then** the existing refusal is unchanged.
3. **Given** `-r`, **When** the user copies a directory either way, **Then** the
   tree arrives intact with file modes preserved.
4. **Given** a source or destination path containing spaces or a double quote,
   **Then** the copy succeeds and the file lands at exactly that path.
5. **Given** a connection setting whose value contains a space or a quote (for
   example a trust-store file in a directory with a space in its name), **Then**
   the copy succeeds.
6. **Given** each error path (missing local source, unknown host name, local
   host, rsync absent locally, rsync absent on the host, missing remote path,
   permission denied at the destination), **Then** the command prints an
   actionable message and exits non-zero.
7. **Given** a receiving side that is not root, **Then** the copy succeeds
   without attempting to change ownership, and modes are preserved.

---

### User Story 3 - An honest, optional SSM connector (Priority: P1)

An operator evaluating remo reads about the SSM connector. Everywhere it is
presented — the command's help, the README, the connector guide, the transport
guide — it is marked **preview**. The guide states exactly which shape was
proven live, on what date and before which remo change, and lists everything
that has not been proven. Nothing claims general availability, and the "no
inbound ports" property is stated only for the path that was tested. The guide
explains how the connector is reached, how callers and the connector
authenticate, and its limits: it is a shell/attach transport only — no port
forwarding, no file copy, no editor or browser IDE path. An operator who never
uses AWS is not asked for an AWS account anywhere in ordinary SSH use.

**Why this priority**: A security-relevant transport must not be presented as
proven when it is not. The acceptance criteria require an explicit preview
status when the live gate cannot be run, and it cannot be run in this change.

**Independent Test**: Read every surface that presents the connector; each
carries the preview marker and no unqualified availability or "no inbound ports"
claim about the connector remains. Automated documentation checks enforce the
marker and the absence of the unqualified claims.

**Acceptance Scenarios**:

1. **Given** `remo connector --help`, **Then** the group description says the
   connector is a preview.
2. **Given** the README and the connector guide, **Then** each states the
   preview status, the scope of the live evidence (shape, date, and that it
   predates the tmux switch), and the list of unproven items.
3. **Given** any statement that the connector needs "no inbound ports", **Then**
   it is qualified by the tested path.
4. **Given** the connector guide, **Then** it states that the session document
   is a shell transport usable from the AWS command-line Session Manager plugin,
   that no browser-direct path or editor transport exists or is assumed, and
   that using an IDE over SSH through SSM is not supported or tested.
5. **Given** a user who only uses SSH, **Then** no command, install step or
   doc requires an AWS account or SSM.

---

### User Story 4 - Connector enrollment that installs the right remo and re-runs without a spent secret (Priority: P2)

An operator enrolls a connector. The remo installed on the connector is always an
actual GitHub release that carries the connector, verified by checksum — never a
package index release. If the operator is running remo from a source checkout or
a development build, enrollment does not silently install some other version: it
tells them to choose a release (`--remo-version X.Y.Z`) or an explicit source
(`--remo-source <ref>`). A release too old to carry the connector is refused by
name. Later, the operator re-runs enrollment on the already-registered connector
— to converge exposure or refresh the install — without an activation code, which
was single-use and is long gone. If the connector has been unenrolled, a fresh
activation is required; an old one is never reused.

**Why this priority**: Both defects were found by the only live enrollment and
make the connector impractical to operate, but they matter only to connector
operators.

**Independent Test**: With the AWS and release lookups replaced by fakes,
enroll from a simulated source checkout, a development version, a pre-connector
release and a valid release; check each refusal or pin. Enroll against a
simulated already-registered connector with no code and check that no prompt
appears and no code reaches the automation; enroll against an unregistered one
with no code and check the refusal.

**Acceptance Scenarios**:

1. **Given** an enrolling CLI installed from a release, **When** the operator
   enrolls without `--remo-version`/`--remo-source`, **Then** the connector is
   pinned to that same release, resolved from GitHub Releases and checked by
   checksum.
2. **Given** an enrolling CLI running from a source checkout or a development
   version, **When** the operator enrolls without either flag, **Then**
   enrollment refuses before any automation runs, with a message naming both
   flags.
3. **Given** `--remo-version` naming a release older than the first release that
   carries the connector, **Then** enrollment refuses before any automation runs
   and names the minimum release.
4. **Given** the connector installation step, **Then** no code path installs
   remo from a package index, and an unavailable release is an error, never a
   fallback to some other source.
5. **Given** a connector that is already registered, **When** the operator
   re-runs enrollment, **Then** no activation code is requested, none is read
   from standard input, and none is written to the automation's variables.
6. **Given** a connector that is not registered, **When** the operator enrolls
   without a code, **Then** enrollment refuses before any automation runs with a
   message that a fresh activation code is needed.
7. **Given** a connector that was unenrolled, **When** the operator enrolls it
   again, **Then** a new activation code is required and the old registration
   material is not reused.

---

### User Story 5 - Resume that tolerates a slow connection (Priority: P2)

A developer uses `remo resume` against an EC2 host reached through SSM, where
just setting up the connection takes several seconds. Resume first establishes
the connection with its own, separately bounded time allowance, then asks the
host which project the tab used within the existing 5-second budget. The lookup
no longer times out merely because the connection was slow; if the host cannot
be reached at all, resume still falls back exactly as before.

**Why this priority**: Without it, resume routinely degrades to the project menu
on the slowest supported transport — but it only costs convenience, never
correctness.

**Independent Test**: Against a real SSH server whose connection setup is
artificially delayed beyond 5 seconds, a resume lookup succeeds; against an
unreachable host it reports "unreachable" within the connection allowance.

**Acceptance Scenarios**:

1. **Given** a host whose connection setup takes longer than 5 seconds but
   less than the connection allowance, **When** resume runs its lookup,
   **Then** the lookup succeeds and resume attaches to the recorded project.
2. **Given** an unreachable host, **Then** resume reports it as unreachable
   and falls back as today, within the connection allowance.
3. **Given** a connected host whose lookup itself exceeds 5 seconds, **Then**
   the lookup still times out at 5 seconds as today.

---

### User Story 6 - One place that says how each transport is reached, authenticated and limited (Priority: P3)

An operator choosing how to reach a host opens one transport guide. A matrix lists
each transport (direct SSH, SSH over SSM, SSM connector, local host) against each
capability (interactive shell/attach, resume, port forwarding, file copy,
connector attach) and for each cell says whether it is supported and how that was
proven: automated test, real local SSH server test, paid provider smoke test, a
dated live lab run, or **not run**. It explains who dials whom and which inbound
ports each needs, how authentication works (SSH keys, host-key trust, AWS
identity plus Run As), and known open issues — including the intermittent
"target not connected" drop seen on the EC2 SSH-over-SSM path right after Docker
installs, which is under investigation.

**Why this priority**: Documentation of what is already true; it depends on
Stories 1–5 settling first.

**Independent Test**: The documentation structure gate passes; each matrix cell
names its evidence; every command and file the guide names exists.

**Acceptance Scenarios**:

1. **Given** the transport guide, **Then** every supported cell names its
   evidence and every unproven cell says "not run" and what running it needs.
2. **Given** the EC2 SSH-over-SSM row, **Then** the intermittent connectivity
   drop is listed as a known open issue without a claimed cause.

---

### User Story 7 - The live connector gate, ready to run (Priority: P3)

When an account owner grants access to an authorized AWS test account and real
hosts, a maintainer follows one scripted checklist to run spec 025's live gate
(SC-008): a real hybrid activation; least-privilege Run As; exact document and
target validation; an exposed and an unexposed target; the LXC and Hetzner
self-target shapes; registration and machine identity surviving a restart;
cleanup and re-enrollment with a fresh activation; attach to the same tmux
session; resize, Unicode, a full-screen program, reconnect and every error line.
Each step names what it needs and how to record the result. Until it is run,
every step reads **not run**.

**Why this priority**: The checklist is what lets the preview label be lifted
later; it changes nothing a user sees today.

**Independent Test**: Every command and file the checklist names exists; every
step has a recorded status and the access it requires.

**Acceptance Scenarios**:

1. **Given** the checklist, **Then** every step names the approval or account
   access it needs and has a status of "not run" (or the dated result of an
   earlier live run, where one exists and is still valid).

---

### Edge Cases

- **Forward to a remote port nothing listens on**: the session opens; a
  connection to the forwarded local port fails the way SSH reports it. Remo
  does not probe the remote port first.
- **Forward requested while another remo session to the same host is open and
  shares its connection**: the new session's forward is its own and ends with
  it; the other session is unaffected.
- **Workstation without any port-inspection tool installed**: the collision
  check still works (it does not depend on an external tool).
- **Port above 1023 vs privileged ports**: forwarding a privileged local port
  as a normal user fails at the bind check with a clear message rather than
  inside SSH.
- **Copy with a trailing slash** (`:dir/` vs `:dir`): follows rsync's
  documented semantics (contents vs the directory itself), documented with an
  example.
- **Copy of several sources where one is a directory and `-r` is absent**: an
  upload refuses before transferring anything; a download copies the regular
  files, refuses each directory by name and exits non-zero (POSIX `cp`
  semantics).
- **Copy to a remote destination directory that does not exist**: rsync's own
  behavior for a single-level missing directory applies; a deeper missing path
  fails with an actionable message.
- **Enrollment re-run where the registration marker exists but is unreadable**:
  treated as "cannot determine" — enrollment refuses with a message rather than
  guessing either way.
- **Enrollment re-run where the operator pipes a code anyway**: the code is
  discarded unread-into-automation and the operator is told it was not needed.
- **Resume where the connection succeeds but the shared connection is not
  reusable** (multiplexing disabled by user configuration): the lookup opens its
  own connection; the lookup budget then again includes setup, which is the
  pre-existing behavior and is documented as such.

## Requirements *(mandatory)*

### Functional Requirements

**Port forwarding (`remo shell -L`, `remo resume -L`)**

- **FR-001**: Every local forward MUST bind the loopback address explicitly,
  regardless of the user's SSH configuration.
- **FR-002**: A forward MUST stop listening when the session that requested it
  ends, whether or not a shared connection to the same host existed before or
  persists after the session.
- **FR-003**: A forward that the SSH client cannot establish MUST fail the
  connection (non-zero exit, actionable message); a session MUST NOT run
  without a tunnel the user asked for.
- **FR-004**: The local-port availability check MUST work on every supported
  workstation operating system without relying on an external tool, and MUST
  refuse before connecting when the port is in use.
- **FR-005**: The same local port named more than once in one invocation MUST
  be refused before connecting.
- **FR-006**: Malformed forward specifications MUST be refused through the
  typed error taxonomy with an actionable message and the standard exit code,
  not by terminating the process from shared code.
- **FR-007**: The forward target MUST remain the remote host's own loopback,
  and the local host's existing refusal of forwards MUST be unchanged.
- **FR-008**: Port forwarding over SSH-over-SSM (a proxy hook) MUST follow the
  same rules; no provider-specific branch is introduced.
- **FR-009**: A session without forwards MUST keep using the shared connection
  exactly as today (its connection behavior is unchanged).

**File copy (`remo cp`)**

- **FR-010**: Copying a directory MUST require `-r` in both directions. An
  upload without `-r` that names a directory MUST refuse before transferring
  anything. A download without `-r` MUST NOT copy any directory: each one is
  refused by name with the `-r` hint, regular files named alongside are still
  copied (POSIX `cp` semantics), and the command exits non-zero.
- **FR-011**: Every connection setting passed to the copy tool MUST arrive at
  SSH byte-for-byte, including values containing spaces, single quotes or double
  quotes.
- **FR-012**: Local and remote paths containing spaces or quotes MUST be copied
  to exactly the named path.
- **FR-013**: File modes MUST be preserved; the copy MUST NOT require or attempt
  ownership changes the receiving user cannot make.
- **FR-014**: Each error path — missing local source, unknown host, local host,
  rsync missing locally, rsync missing on the host, missing remote path,
  permission denied — MUST produce an actionable message and a non-zero exit.
- **FR-015**: The documented path forms (`:path`, `name:path`, multiple sources,
  trailing slash) MUST each be covered by a test against a real SSH server.

**SSM connector status and claims (extends spec 025)**

- **FR-016**: The connector MUST be presented as **preview** in the command
  group's help, the README, the connector guide and the transport guide (the
  feature's own Recent Changes / feature-history entry records the preview
  status; earlier history entries are left as written), and `remo connector enroll` MUST print one preview line on
  standard error, until spec 025's live gate (SC-008) passes. The launcher's
  output (`remo connector attach`) is unchanged.
- **FR-017**: No surface may claim general availability of the connector or an
  unqualified "no inbound ports / any host" property for it; each such claim
  MUST name the tested path, date, and remo version range of its evidence.
- **FR-018**: The connector guide MUST state the reachability (outbound-only
  from connector to AWS and from connector to each exposed host over SSH),
  authentication (caller AWS identity and policy, Run As, the connector's own SSH
  identity and host-key pins) and limits (shell/attach only; no port forwarding,
  no file copy, no editor transport; AWS command-line plugin only) of the
  connector.
- **FR-019**: The connector guide MUST state that the session document is a
  shell transport separate from any browser IDE transport, that no
  browser-direct SSM editor path exists or is assumed, and that an IDE over SSH
  through SSM is not supported or tested.
- **FR-020**: Spec 025's documents MUST be amended only where a claim changes,
  each amendment marked and pointing to this spec; spec 025's contract MUST NOT
  change.
- **FR-021**: Ordinary SSH use MUST NOT require an AWS account, AWS tooling, or
  SSM anywhere (commands, install, docs).

**Connector enrollment (issue #224)**

- **FR-022**: The remo installed on a connector MUST come from an actual GitHub
  release that carries the connector, verified by checksum, or from the
  operator's explicit `--remo-source`; no path may install from a package index
  or fall back to another source when a release is unavailable.
- **FR-023**: Without `--remo-version`/`--remo-source`, enrollment MUST pin the
  enrolling CLI's own version only when that CLI is an installed release —
  decided from the recorded install origin (an installer-made release install,
  or an installed non-editable, non-VCS distribution with an exact final or
  release-candidate version). For a source/editable checkout, a VCS install or a
  development version it MUST refuse before any automation runs and name both
  flags, even when the version string equals a published release.
- **FR-024**: Enrollment MUST refuse, before any automation runs, a requested
  release older than the first release that carries the connector, naming that
  minimum.
- **FR-025**: Enrollment MUST determine, before asking for a code, whether the
  connector is already registered; when it is, no activation code is requested,
  read or passed to the automation, and the automation MUST NOT require one.
- **FR-026**: When the connector is not registered, a missing code MUST be
  refused before any automation runs. When registration status cannot be
  determined (the connector is unreachable, or the probe fails), enrollment MUST
  refuse before prompting, naming the host and the reason, rather than guess.
- **FR-027**: After unenrollment, re-enrollment MUST require a fresh activation;
  no earlier secret or registration material is reused.
- **FR-028**: Spec 025's secret-handling rules (prompt/stdin only, owner-only
  temporary file deleted on every path, suppressed logging) MUST be unchanged
  for the case where a code is used, and enrollment MUST stay idempotent.

**Resume over slow transports (issue #246)**

- **FR-029**: Resume MUST establish the connection to the host under its own
  30-second connection allowance before the lookup, and the 5-second lookup
  budget MUST cover only the lookup.
- **FR-030**: A connection failure or a connection allowance exceeded MUST
  degrade exactly as an unreachable lookup does today.

**Transport documentation and live gate**

- **FR-031**: A transport guide MUST give the transport × capability matrix with
  reachability, authentication, limits and per-cell evidence status (automated
  test, real local SSH server test, provider smoke test, dated live run, or not
  run).
- **FR-032**: The guide MUST list the intermittent SSM "target not connected"
  drop on the EC2 SSH-over-SSM path as a known open issue, without a claimed
  cause, and this change MUST NOT alter the smoke job's diagnosis step.
- **FR-033**: Spec 025's live gate MUST be published as a step-by-step
  checklist covering every item in Story 7, each step naming the access it
  needs and recording its status (not run, or the dated earlier result).
- **FR-034**: Deferred work MUST be tracked as issues, never inline notes;
  existing follow-ups (#208 connector in Docker, #223 non-SSH connection seam,
  #210 expose/unexpose) stay open as optional follow-ups.

**Constraints and non-regression**

- **FR-035**: No change to the session document contract, the registry schema,
  or the host tooling protocol version.
- **FR-036**: One-way layering, no provider type literals in shared code,
  typed errors with one exit boundary, defensive automation variable access,
  and structure diagrams/docs updated in the same change.
- **FR-037**: The forwarding and copy qualification tests MUST run against a
  real SSH server in continuous integration (the required tools are installed
  there), and MUST NOT silently skip there.

### Key Entities

- **Transport**: a way remo reaches a host (direct SSH, SSH over SSM, SSM
  connector, local host), with its reachability and authentication model.
- **Capability**: something a user does over a transport (shell/attach,
  resume, port forward, file copy, connector attach).
- **Evidence record**: for a transport × capability cell, how support was
  proven (automated test, real local SSH server test, provider smoke test,
  dated live run) or "not run" with the access it needs.
- **Forward**: a local loopback port bound for the duration of one session,
  carrying connections to a port on the host's own loopback.
- **Connector release pin**: the exact GitHub release (or explicit source)
  installed on a connector, plus the minimum release that carries the
  connector.
- **Registration state**: whether a connector is already registered with AWS,
  which decides whether an activation code is needed.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 100% of the forwarding scenarios in Story 1 and the copy scenarios
  in Story 2 pass against a real SSH server, on every run of the continuous
  integration test job, with zero skips there.
- **SC-002**: After a session with a forward ends, the forwarded port is free
  within 2 seconds in 100% of runs, with and without a pre-existing shared
  connection.
- **SC-003**: With a gateway-ports SSH configuration, 0 forwards listen on a
  non-loopback address.
- **SC-004**: 0 surfaces present the connector without the preview marker, and
  0 unqualified "no inbound ports" or availability claims about the connector
  remain (enforced by an automated documentation check).
- **SC-005**: Spec 025's SC-008 is recorded as blocked, with each of its steps
  naming the access it needs; 0 steps are reported as passed without dated
  evidence.
- **SC-006**: Re-running enrollment on a registered connector completes with 0
  activation-code prompts and 0 code bytes written to any file.
- **SC-007**: 0 connector install paths reference a package index; 100% of
  pinned installs resolve to a checksum-verified GitHub release or an explicit
  source.
- **SC-008**: A resume lookup succeeds against a host whose connection setup
  alone takes longer than 5 seconds (real SSH server, delayed connection).
- **SC-009**: Every malformed forward specification and every copy error path
  exits non-zero with a one-line actionable message and no traceback.

## Assumptions

- The live connector gate cannot be run in this change: no authorized AWS test
  account, hybrid activation, or real network-reachable hosts are available, and
  real cloud spend or external account changes need explicit owner approval.
  Every live item is therefore recorded **not run** with the access it needs.
- The 2026-09-29 live lab evidence on issue #207 is taken as valid for what it
  proved, scoped to its shape and to remo before the tmux switch.
- "Supported workstation operating systems" are Linux and macOS (remo is
  POSIX-only); the forwarding and copy fixture runs on Linux in continuous
  integration. macOS behavior relies on the same portable code path; the
  macOS-specific copy tool variant is not qualified here and is listed as not
  run.
- rsync (3.x) remains the copy engine; no new copy mechanism is introduced.
- The connection allowance for resume is a fixed 30 seconds, generous enough for
  SSH over SSM, not a user setting.
- The first release carrying the connector is determined from the release
  history and recorded as a constant; it is the release that introduced the
  connector's host-key policy check used during installation (spec 035), since
  only those releases can pass enrollment's install verification.
- Connector in Docker (#208), the non-SSH connection seam (#223) and
  `remo connector expose/unexpose` (#210) stay optional follow-ups.
- The web console is frozen; nothing here changes it.
