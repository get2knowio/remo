# Feature Specification: Onboarding, Noninteractive CLI and Operational Experience

**Feature Branch**: `039-operational-experience`

**Created**: 2026-12-16

**Status**: Draft

**Input**: Launch-readiness work for first use and day-to-day operation: one
first-run workflow from a clean workstation, a diagnostics command, predictable
output for scripts and agents, a truthful inventory of hosts and projects,
previewable tool upgrades, identifiable detached commands, and clear cost and
idle-resource behavior. Existing issue anchors: #220 (warnings to stderr),
#245 (tab identity collisions), #246 (resume lookup budget), #15 (interactive
shell smoke coverage). #299 (end-of-input accepted a mutating prompt) is closed
by #320 and is not redone here.

## Context

### What already exists (build on it, do not duplicate)

- **Consent** (spec 035, #320): `confirm()` declines on end-of-input; mutating
  commands keep `--yes` and dry-run interfaces. This spec audits the remaining
  prompt sites against that rule; it does not redesign consent.
- **Transports** (spec 037): forwarding (`remo shell -L`), copy (`remo cp`),
  the resume connection warm-up that fixed #246, and a real-sshd test fixture.
- **Provider lifecycle** (spec 036): destroy keeps the registry entry on failed
  teardown; `remo remove --forget`.
- **Terminals** (spec 033): one tmux session per project, terminal counts via
  `remo-host`, and the stop rule that never stops a container with a live
  terminal, editor or registered detached command.
- **Browser IDE** (spec 032): slice 1 (host role) only. `remo ide` is not built
  (#335). This spec reports IDE state only from what a host advertises.
- **Local and SSH hosts** (specs 014, 022, 029, 030): `remo local setup`,
  `remo add`, `remo configure`, `remo projects list|add|remove`.
- **Host jobs**: `remo-host` already runs clone/rebuild as detached jobs with an
  id, a log and an exit file, polled with `jobs status`.

### What a later spec builds on this one

A separate, later spec adds a workstation-local launcher that finds a project
across hosts and opens its IDE. It needs from this spec: a bounded, read-only,
per-host inventory with observation times and distinct stopped / stale /
unreachable / unknown states, reusable from code other than the CLI. This spec
MUST NOT build that launcher and MUST NOT preclude it.

### Out of scope

Release packaging, installer and plugin distribution changes (a sibling spec);
the browser IDE itself; a job orchestration service; any automatic idle stop or
destroy of hosts; new providers; the frozen web console.

## Clarifications

### Session 2026-12-16

Answers chosen by the pipeline (owner not available interactively); each is
the recommended option. Owner decisions are listed separately as OPEN.

- Q: Is moving warnings and post-command hints from stdout to stderr an
  acceptable behavior change? → A: Yes. #220 proposes exactly this; it is
  behavior-visible but not a CLI-surface break (no command, flag or exit code
  changes). It is called out in the release notes and docs/automation.md.
- Q: What does a `--json` command print on failure? → A: One error document on
  stdout, `{"error": {"kind": "<error class>", "message": "<text>"}}`, the
  human message on stderr, and a nonzero exit code (FR-004).
- Q: Does `remo list` contact hosts by default? → A: Yes, bounded at 5 s per
  host and concurrent; `--offline` reads only the registry and the cache.
  `remo doctor` checks hosts only when named or with `--all` (FR-011, FR-022).
- Q: Is the one-time loss of resume records caused by adding emulator-process
  and nested-multiplexer discriminators to the tab identity acceptable (#245)?
  → A: Yes. Affected tabs fall back to the project menu once (a safe outcome
  the resume table already handles); documented in docs and release notes.
- Q: Does cancelling a detached job need confirmation? → A: Yes; it ends work.
  `--yes` skips it; end-of-input declines (FR-053).

### Open owner decisions (not decided here)

- **OPEN-1 — Opt-in idle handling for billable hosts.** Options: (a) never —
  documentation only (what this spec ships); (b) an opt-in, per-host idle
  *notice* that suggests stop; (c) an opt-in idle *stop* that refuses while any
  terminal, editor or detached job is live. Blast radius: (c) acts on paid
  resources and needs live-work detection across hosts and providers; (b) is
  advisory only. Nothing in this spec depends on the answer; it ships (a) and
  states that remo takes no autonomous stop or destroy action. Tracked as #349.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Scripts and agents get predictable output (Priority: P1)

A script or coding agent runs remo commands without a terminal. Machine output
arrives on stdout as exactly one JSON document where JSON was asked for;
warnings, hints and progress go to stderr; exit codes are documented and
stable; no prompt can authorize a change without an affirmative answer; every
network wait is bounded.

**Why this priority**: Every other story's automation value depends on it, and
it is the most common failure mode reported by unattended use (#220, #299).

**Independent Test**: Run each JSON-capable command with stdin closed and
stdout/stderr captured separately; parse stdout as JSON; confirm warnings only
on stderr; confirm exit codes; feed end-of-input to every confirmation site and
confirm nothing changes.

**Acceptance Scenarios**:

1. **Given** a provider plugin that fails to load, **When** any command runs,
   **Then** the plugin warning is written to stderr and stdout carries only the
   command's own output.
2. **Given** an update is available or a completion script is stale, **When** a
   command runs, **Then** the post-command hint is written to stderr, never to
   stdout.
3. **Given** stdout is not a terminal or `NO_COLOR` is set, **When** remo prints
   messages, **Then** no ANSI color sequences are emitted.
4. **Given** any command that asks for confirmation before a change, **When**
   stdin is at end-of-input, **Then** the change does not happen and stderr
   says no answer was received (naming `--yes` where the command offers it).
5. **Given** the documented exit-code table, **When** a command succeeds,
   fails, is misused, or is declined, **Then** it exits 0, 1, 2 or 3
   respectively.

---

### User Story 2 - Diagnose a workstation and a host in one command (Priority: P1)

A new or returning user runs `remo doctor` and gets one report of what is
ready and what is not, each problem paired with the exact next step. With a
host name it also checks that host: reachability, host-key trust, host tools
version and protocol, terminal support, container runtime, IDE availability
and free disk. It never changes anything and never prints a secret.

**Why this priority**: It is the preflight step of the first-run workflow and
the first thing support asks for.

**Independent Test**: Induce each fault (missing tool, missing collection,
broken plugin, unreadable registry, unknown host key, unreachable host,
outdated host tools, unsupported protocol) in a scratch environment and confirm
the report names it with a remedy; scan the output for secret material.

**Acceptance Scenarios**:

1. **Given** a workstation missing a required tool, **When** `remo doctor` runs,
   **Then** that check fails with the install hint and the command exits 1.
2. **Given** a registered host whose tools are older than the workstation,
   **When** `remo doctor NAME` runs, **Then** the report shows both versions and
   the exact upgrade command, and nothing is run on the host.
3. **Given** an unreachable or stopped host, **When** `remo doctor NAME` runs,
   **Then** the host checks report unreachable within the timeout, without
   starting the host or prompting.
4. **Given** `--json`, **When** doctor runs, **Then** stdout is one JSON report
   whose checks each carry an id, status, summary and remedy.
5. **Given** environment variables, keys or tokens on the workstation, **When**
   doctor runs, **Then** no secret value appears in its output.

---

### User Story 3 - See every host and project, truthfully (Priority: P1)

A user runs `remo list` and sees every registered host (local, SSH and
provider-managed) with its type and transport, and, per reachable host, its
projects with terminal counts and IDE availability. A slow or unreachable host
never blocks the others; it is labelled unreachable, and the last observed data
for it is shown labelled with its observation time. Project names complete on
the command line for commands that take `-p`.

**Why this priority**: Task 30 and the foundation for the later launcher.

**Independent Test**: Register a reachable host, an unreachable host and a host
with outdated tools; run `remo list` and `remo list --json`; confirm the
reachable host's projects appear while the unreachable one times out within its
bound, the states are distinct, and no host was started or configured.

**Acceptance Scenarios**:

1. **Given** three hosts where one never answers, **When** `remo list` runs,
   **Then** it finishes within the per-host timeout plus a small margin and
   reports the third host as unreachable.
2. **Given** a host observed earlier and unreachable now, **When** `remo list`
   runs, **Then** its earlier projects are shown marked stale with the time
   they were observed.
3. **Given** `--offline`, **When** `remo list` runs, **Then** no network
   connection is made and every project row is marked cached with its time.
4. **Given** a host whose tools cannot report projects, **When** `remo list`
   runs, **Then** the host is marked as needing an upgrade with the exact
   command.
5. **Given** an earlier `remo list`, **When** the user types
   `remo shell NAME -p <TAB>`, **Then** the host's known project names
   complete without a network call.

---

### User Story 4 - First run from a clean workstation (Priority: P2)

A user follows one guide from install to an open project: install, run
`remo doctor`, set up this machine (`remo local setup`) or register an existing
SSH host (`remo add` + `remo configure`), optionally provision a provider host,
add or clone a project, open a shell, detach, resume, and (where available)
open the IDE. Local and SSH paths need no cloud account. Provider plugins are
chosen explicitly, and creating a billable host shows what it will cost to keep.

**Why this priority**: Task 27; it is mostly documentation plus the cost notice,
and it depends on Stories 1–3.

**Independent Test**: Follow the guide verbatim on a clean workstation with a
local host and an SSH host; every command in it exists with the documented
flags (checked by a docs test).

**Acceptance Scenarios**:

1. **Given** the guide, **When** each command in it is checked against the CLI,
   **Then** every command and flag exists.
2. **Given** a provider that declares ongoing charges, **When** the user runs
   its `create`, **Then** a notice on stderr says what keeps billing while the
   host runs, while it is stopped, and for snapshots, and how to stop or
   destroy it — without adding a prompt.
3. **Given** a provider that declares no charges, **When** `create` runs,
   **Then** no notice is shown.

---

### User Story 5 - Preview a tool upgrade before running it (Priority: P2)

Before refreshing a host's tools, a user can see the plan: which host, the host
tools version now and after, which tool groups will run, and that a re-run is
safe. Nothing runs on attach without consent; an interrupted upgrade is
recovered by running the same command again.

**Why this priority**: Task 31; prevents surprising configuration runs.

**Independent Test**: Run `remo configure NAME --dry-run` and
`remo <provider> upgrade NAME --dry-run` against a reachable, an unreachable and
an outdated host; confirm the plan is printed and no configuration process is
started.

**Acceptance Scenarios**:

1. **Given** `--dry-run`, **When** configure or upgrade runs, **Then** the plan
   is printed and no configuration run is started.
2. **Given** an unreachable host, **When** a dry run runs, **Then** the plan
   reports the current version as unknown and still exits 0.
3. **Given** `--json` with `--dry-run`, **Then** stdout is one JSON plan.

---

### User Story 6 - Know what a detached command did (Priority: P2)

A user or agent that launches `remo shell NAME -p P --detach --exec CMD` gets a
job id back, and can later list jobs, read a job's status, exit code and log,
and cancel a running job after confirmation. Jobs never overwrite each other's
output, running jobs are never pruned, and a container with a running job is
never stopped.

**Why this priority**: Task 32; today every detached run appends to one shared
log with no status or cancel.

**Independent Test**: On a host-scripts harness, launch two detached commands in
one project, list them, read each status and log, cancel one, and confirm the
other finishes with its own exit code and log.

**Acceptance Scenarios**:

1. **Given** a detached launch, **When** it starts, **Then** the job id is
   printed and its output goes to its own log.
2. **Given** a finished job, **When** `remo jobs show HOST ID` runs, **Then**
   the state (running, succeeded, failed, cancelled), exit code and log tail are
   shown.
3. **Given** a running job, **When** `remo jobs cancel HOST ID` is confirmed,
   **Then** the job's processes are terminated and its state becomes
   cancelled; on end-of-input nothing is cancelled.
4. **Given** a host whose tools predate job support, **When** a detached launch
   runs, **Then** it behaves as before and `remo jobs` names the upgrade
   command.
5. **Given** a running job older than the retention window, **When** pruning
   runs, **Then** the running job is kept.

---

### User Story 7 - Understand cost and idle behavior (Priority: P3)

A user can read what keeps costing money for each provider (running compute,
stopped-instance storage, snapshots), the difference between stop and destroy,
and the guarantee that remo never stops or destroys a host on its own. The
inventory marks hosts whose provider declares ongoing charges.

**Why this priority**: Task 35; documentation plus the inventory marker.

**Independent Test**: Docs test that the cost guide exists and names each
built-in and first-party provider; `remo list --json` carries the billing
marker for providers that declare it.

**Acceptance Scenarios**:

1. **Given** a billable provider host, **When** `remo list` runs, **Then** the
   host is marked as billable.
2. **Given** the cost guide, **When** read, **Then** it states that remo takes
   no autonomous stop or destroy action and how idle containers are stopped
   only by the existing stop rule.

---

### User Story 8 - Resume and shell edge cases are qualified (Priority: P3)

Two terminal windows of different terminal-emulator processes, or two panes of a
local multiplexer inside one tab, never share a resume record (#245). The resume
lookup budget excludes connection setup (#246, verified, already fixed in spec
037). The interactive shell is exercised end to end on the free per-PR host
lane (#15).

**Why this priority**: Correctness polish on paths already shipped.

**Independent Test**: Unit-test tab identity with colliding window ids from
different emulator processes and nested multiplexers; run the PTY-driven shell
smoke on the per-PR lane.

**Acceptance Scenarios**:

1. **Given** two emulator processes reporting the same window id, **When** tab
   keys are derived, **Then** the keys differ.
2. **Given** two panes of a local multiplexer in one tab, **When** tab keys are
   derived, **Then** the keys differ.
3. **Given** the per-PR host lane, **When** the shell smoke runs, **Then** a
   real interactive session runs a command, shows the expected environment,
   detaches, and a forwarded port reaches a service on the host.

### Edge Cases

- A JSON command fails: stdout carries one error document (FR-004) and the
  exit code is nonzero; it never mixes text and JSON.
- A host is registered with a type whose provider plugin is not installed: it
  is listed as `unknown` with the install hint, never dropped.
- A provider pre-connect hook would start a stopped host: inventory and doctor
  never run it.
- A project name repeats on two hosts: rows are distinguished by host.
- The inventory cache is corrupt or from a newer remo: it is ignored with a
  stderr warning and rebuilt; it is never treated as the registry.
- Two `remo list` runs overlap: cache writes are atomic; neither corrupts it.
- A job id from the browser or another host is malformed: rejected without
  touching the filesystem.
- A detached job's command ignores TERM: cancel escalates after a grace period.
- Doctor runs with no hosts registered: workstation checks only, with the
  "register a host" hint.

## Requirements *(mandatory)*

### Functional Requirements

**Output and automation contract (Story 1)**

- **FR-001**: Warnings MUST be written to stderr (#220), including provider
  plugin discovery warnings.
- **FR-002**: Post-command hints (update available, stale completion) MUST be
  written to stderr.
- **FR-003**: Color sequences MUST be emitted only when the destination stream
  is a terminal and `NO_COLOR` is not set.
- **FR-004**: Every command offering `--json` MUST write exactly one JSON
  document to stdout and nothing else. On failure that document is
  `{"error": {"kind": "<error class>", "message": "<text>"}}`, the human
  message also goes to stderr, and the exit code is nonzero.
- **FR-005**: Exit codes MUST follow one documented table: 0 success, 1 failure,
  2 usage error, 3 declined/aborted; `remo doctor` exits 1 when any check fails.
- **FR-006**: Every confirmation that guards a change MUST decline on
  end-of-input, and the shared confirmation MUST say on stderr that no answer
  was received and that it was treated as no, naming `--yes` where the caller
  offers it. An automated audit MUST enumerate every confirmation call site so
  a new one fails the audit until it is reviewed.
- **FR-007**: Every network operation added by this spec MUST be bounded by a
  timeout, use noninteractive SSH (no password or host-key prompts), and never
  run a provider pre-connect hook.

**Diagnostics (Story 2)**

- **FR-010**: `remo doctor` MUST check the workstation: platform, Python
  version, remo version and install origin, required external tools (ssh,
  rsync, git, ansible-playbook) and their versions, required configuration
  collections, provider plugin load status, registry readability and
  validity, state-directory permissions, and completion staleness.
- **FR-011**: `remo doctor NAME...` and `remo doctor --all` MUST additionally
  check each named host: host-key trust present, reachability, host tools
  present, protocol version supported, tools version drift with the exact
  upgrade command, terminal support, container runtime availability, IDE
  availability as advertised, and free disk.
- **FR-012**: Each check MUST report an id, a status (ok, warn, fail, skip), a
  one-line summary and, unless ok, a remedy naming an exact command or
  document.
- **FR-013**: Doctor MUST be read-only: it never configures, upgrades, starts,
  stops or registers anything and never writes the registry.
- **FR-014**: Doctor output MUST never include secret values (keys, tokens,
  passwords, environment variable values, activation codes); a test MUST
  plant secrets and assert their absence.

**Inventory (Story 3)**

- **FR-020**: `remo list` MUST show every registered host with name, type,
  transport (local, ssh, or provider-specific proxy), and reachability.
- **FR-021**: For reachable hosts it MUST show projects with terminal counts
  and IDE availability when the host reports them.
- **FR-022**: Discovery MUST be per-host, concurrent, read-only and bounded by a
  per-host timeout (default 5 s, configurable); one host's failure never
  affects another's result.
- **FR-023**: Host state MUST be one of: reachable, unreachable, needs-upgrade,
  unknown-type, or not-probed (offline); project data MUST be marked live,
  stale (from cache, host unreachable now) or cached (offline), with its
  observation time.
- **FR-024**: The last successful observation per host MUST be stored in a
  workstation cache that is separate from the registry, written atomically,
  ignored with a warning when unreadable, and never required.
- **FR-025**: `--offline` MUST make no network connection.
- **FR-026**: The inventory MUST be produced by a reusable core function with no
  CLI dependency, returning typed results (for the later launcher).
- **FR-027**: `-p/--project` options on host commands MUST complete project
  names from the cache without a network call.

**First run and cost (Stories 4 and 7)**

- **FR-030**: A getting-started guide MUST describe the workflow install →
  doctor → local setup or add SSH host → optional provider host → add/clone
  project → shell → detach → resume → IDE (where available), with explicit
  prerequisites per path and plugin selection; local and SSH paths MUST not
  require a cloud account.
- **FR-031**: A provider MUST be able to declare an ongoing-cost notice;
  `create` for such a provider MUST print it to stderr before provisioning
  without adding a prompt; providers without one show nothing.
  *Amended 2026-12-21 (owner decision):* `remo shell`, `remo ide` and
  `remo resume` MUST also print it to stderr, once and without a prompt, before
  they start a stopped host — only when the provider is startable and its
  read-only state query reports the host stopped (none for a running or
  unknown state). See spec 042 `contracts/provider-state-hook.md`.
- **FR-032**: The first-party paid provider plugins MUST declare their notices;
  the built-in local-hypervisor providers MUST NOT.
- **FR-033**: The inventory MUST mark hosts whose provider declares an ongoing
  cost.
- **FR-034**: A cost and idle guide MUST explain stop vs destroy, storage and
  snapshot charges, and state that remo performs no autonomous stop or destroy
  of a host; container stops happen only under the existing stop rule.
- **FR-035**: A docs test MUST verify that every `remo` command and flag in the
  getting-started guide exists.

**Upgrade preview (Story 5)**

- **FR-040**: `remo configure NAME` and every provider's `upgrade` MUST accept
  `--dry-run`, printing the plan (host, current host tools version or unknown,
  target version, tool selection from `--only/--skip`, recovery note) and
  starting no configuration run.
- **FR-041**: `--dry-run` with `--json` MUST print the plan as one JSON
  document.
- **FR-042**: The upgrade/recovery behavior (idempotent re-run, interruption
  recovery, no configuration on attach without consent) MUST be documented.

**Detached jobs (Story 6)**

- **FR-050**: A detached launch on a host that supports jobs MUST create a job
  with a unique id, its own log, its exit code, its start/finish times, and its
  project, and print the id.
- **FR-051**: `remo jobs list HOST [-p PROJECT]`, `remo jobs show HOST ID` and
  `remo jobs cancel HOST ID [--yes]` MUST exist, with `--json` on list and show.
- **FR-052**: Job state MUST be one of running, succeeded, failed, cancelled,
  or interrupted (process gone, no exit code).
- **FR-053**: Cancel MUST require confirmation (declining on end-of-input),
  terminate the job's process group — inside the container for container
  jobs — escalate after a grace period, and record the cancelled state.
- **FR-054**: Retention pruning MUST never remove a running job; finished jobs
  are pruned after the retention window.
- **FR-055**: A running detached job MUST keep counting as live work for the
  stop rule (unchanged guarantee, re-tested).
- **FR-056**: Hosts without job support MUST keep the previous detached
  behavior; `remo jobs` on them MUST name the upgrade command. The host
  protocol change MUST be additive (new advertised operations).
- **FR-057**: Job ids from callers MUST be validated against the id format
  before any path is built.

**Edge-case fixes (Story 8)**

- **FR-060**: Tab identity MUST include a per-emulator-process discriminator
  where the emulator exposes one, and MUST distinguish panes of a local nested
  multiplexer (#245). The one-time loss of existing resume records for affected
  tabs MUST be documented.
- **FR-061**: The #246 fix from spec 037 MUST be verified by an existing or new
  test, and the issue recorded as resolved.
- **FR-062**: The per-PR host smoke lane MUST drive an interactive shell
  through a pseudo-terminal: run a command, check environment, detach, and
  verify a forwarded port (#15). Scenarios it cannot cover MUST be tracked as
  an issue.

**Evidence**

- **FR-070**: `specs/039-operational-experience/evidence.md` MUST record the
  exact refs, commands, environments, pass/fail/skip results and NOT RUN items
  (any real provider, platform or paid check) with issue links.

### Key Entities

- **DoctorCheck**: id, scope (workstation or host name), status, summary,
  remedy, optional details (sanitized).
- **InventoryHost**: name, type, transport, billable flag, state, observed_at,
  error hint, projects.
- **InventoryProject**: name, host, terminal count, IDE availability, freshness
  (live, stale, cached), observed_at.
- **InventoryCache**: schema version, per-host last successful observation.
- **UpgradePlan**: host, current version (or unknown), target version, tool
  selection, command that would run, recovery note.
- **DetachedJob**: id, kind, project, command summary, state, exit code,
  started/finished times, log location.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: For every JSON-capable command, 100% of test runs with captured
  streams parse stdout as exactly one JSON document, and no warning text
  appears on stdout.
- **SC-002**: Every confirmation site in the CLI is covered by an end-of-input
  test that shows no change occurred.
- **SC-003**: Doctor identifies each of at least eight induced faults with a
  remedy, and a planted-secret scan finds zero secrets in its output.
- **SC-004**: With one host that never answers, `remo list` completes within
  the per-host timeout plus 2 seconds and still shows the other hosts'
  projects.
- **SC-005**: Inventory, doctor and dry-run produce zero lifecycle or
  configuration actions in tests (asserted by spies on every mutating seam).
- **SC-006**: Two detached jobs in one project keep separate logs and exit
  codes; a cancelled job reaches the cancelled state; a running job survives
  pruning.
- **SC-007**: Every command in the getting-started guide is verified to exist
  by an automated test.
- **SC-008**: The per-PR host lane runs the interactive shell smoke; its result
  is recorded in the evidence ledger (NOT RUN locally where no host lane
  exists).

## Assumptions

- Exit code 2 for usage errors is Click's existing behavior and is documented,
  not changed.
- Info and success messages stay on stdout for human-readable commands; only
  warnings and hints move (the issue's proposal).
- The inventory timeout default (5 s) matches the existing resume lookup budget.
- IDE availability is reported from host capabilities only; `remo ide` is
  out of scope (#335).
- Job retention is 7 days for finished jobs.
- The cost notice is static text declared by each provider; remo does not
  query prices.
- Paid provider, Proxmox, macOS and real-terminal qualification are NOT RUN in
  this change and are recorded as such.
