# Feature Specification: Move a Project Between Hosts

**Feature Branch**: `041-project-move`

**Created**: 2026-12-17

**Status**: Draft

**Input**: Spec prompt "Move a project between hosts — local ↔ remote, without losing uncommitted work" (tracks #277). Add one command that moves a project from the host it lives on to another registered host — this machine to a server, a server back to this machine, or one server to another — carrying the whole checkout as it is on disk (uncommitted and untracked changes, local branches, stashes, the repository's own settings), rebuilding the dev container on the destination, keeping the project's name so that resuming a terminal tab follows it, and retiring the source copy only after the destination copy has been verified, keeping a backup of the source until the user removes it.

## Clarifications

### Session 2026-12-17 (reconciliation with shipped work)

The prompt was written against `main` at an earlier commit. Specs 029–039 have shipped since. Verified against `main` at `2609694` on 2026-12-17.

**What shipped underneath**

| Change | Where | Effect on this feature |
|---|---|---|
| Project terminals moved from Zellij to remo's own tmux (spec 033) | `ansible/roles/user_setup/templates/remo-lib.sh.j2` (`remo_project_terminal_info`, `remo_end_host_terminals`, `remo_stop_rule_check`) | "Live session" means: the project has open terminals or a running dev container. There is no per-project Zellij session to stop; ending the project's terminals and stopping its container is the stop. |
| `remo projects {list,add,remove} HOST` exists (spec 030) | `src/remo_cli/cli/projects.py`, `src/remo_cli/providers/projects.py` | The new command joins the existing `projects` group (`remo projects move`) instead of creating a second, singular `project` group that would collide in meaning. |
| Host-to-host reachability of a local host from a third machine (spec 030) | `core/host_access.py`, `host_kind` in capabilities | Moves started from a third machine need nothing new: a local host registered on that machine is reached over SSH like any other. |
| Workspace trust for Dev Container host hooks (spec 035) | `remo_prepare_runtime` in `remo-lib.sh.j2`, `docs/workspace-trust.md` | Approval is per host and per canonical path. A move does **not** carry an approval to the destination; a project that needs a host hook must be reviewed and approved there. The source path's remo-owned approval is revoked when the checkout leaves it, so a future, different checkout at that path does not inherit it. |
| Registry and destroy safety (spec 036) | `core/registry.py`, `core/lifecycle.py` | The move never writes the host registry; project placement lives in each host's own project index. |
| Detached jobs, `--json` documents, end-of-input confirmations (spec 039) | `cli/_json.py`, `core/output.confirm`, `remo-host jobs list` | A running detached job is work in progress on the source: the move refuses while one runs and names how to cancel it. `--json` prints exactly one document; confirmations decline on end of input, say so, name `--yes`, and exit 3. |
| `remo cp` still refuses the local host and has no host-to-host mode (spec 037) | `src/remo_cli/cli/cp.py` | The move does not build on `remo cp`; it streams the checkout through the initiating machine using the host scripts on both ends. |

**Rulings**

- R1 (amends prompt Requirement 1): the command is `remo projects move NAME --to HOST [--from HOST]`, and backups are `remo projects backups {list,remove}`.
- R2 (amends prompt "Sessions and containers"): "stop the session" = end the project's terminals and stop its dev container(s) on the source; containers are stopped, not removed.
- R3 (amends prompt Requirement 2): a running detached job of the project on the source blocks the move with a message naming `remo jobs cancel`.
- R4 (new, from spec 035): workspace approvals never travel with a move; the source path's remo-owned approval is revoked at retirement.
- R5 (new, from spec 032; amended 2026-12-20, #371): retirement forgets the project's browser-editor data on the source exactly as `projects delete` does (`remo-ide forget`: any running editor stopped, its door registration dropped, its run and data folders and log removed), best effort and only while NAME names no other project there. The `.remo-ide` marker is part of the checkout and stays in the backup, so restoring a backup (`remo projects add HOST PATH`) restores the enablement and starts from fresh editor data; the backup's recoverability (FR-013, FR-019) is unchanged.
- R6 (new, amended 2026-12-22, #369): the manifest compares every path and symlink target in Unicode NFC, component by component; a component that is not valid UTF-8 is compared byte for byte, and contents, executable bits and the bytes of link targets that are ASCII are compared exactly as before. A Mac's tar writes the names it extracts in NFD, so a byte-exact comparison refused every move to a Mac of a project with an accented file name. A tree holding two names that differ only in their Unicode form is refused before anything stops (a Mac cannot hold both, and the manifest could not tell them apart). An ASCII tree, and any tree whose names are already NFC, hashes exactly as before, so hosts with and without this change agree on it; a manifest now carries `"names": "nfc"`, and when the digests differ and only one side says so, the client names that host and its upgrade command.
- R7 (new, amended 2026-12-23, #368): listing and verifying a copy runs no command the repository's configuration names. The destination checks the copy before the project is approved there (R4, spec 035), with the `.git/config` the source had, so every git command the move verbs run (`move state --estimate`, `pack`, `manifest`, `retire`) runs with every filter driver named in any configuration scope given empty `clean`/`smudge`/`process` commands and `required=false`, `core.fsmonitor` empty, `core.hooksPath=/dev/null`, no pager, no external diff, `protocol.allow=never`, no split index or untracked cache, `GIT_DIR`/`GIT_WORK_TREE` fixed to the checkout, and no optional locks. A filter name containing `=` (which `git -c` cannot carry) is refused with its name, never run. Because filters no longer run, the working-tree status is computed against a scratch index holding the repository's entries without stat data, so both ends hash every tracked file as it is on disk (the source's stat cache would otherwise call a filtered file clean while the copy re-reads it as modified); submodules are compared by commit only (`--ignore-submodules=dirty`), their files being in the content digest. A project that uses Git LFS moving to a host without `git-lfs` is no longer refused by a failing filter: `move state` reports `lfs` (from `.gitattributes`, `.git/info/attributes` or a `.git/lfs` folder, never by running git) and `git_lfs`, and the client warns that Git on the destination will show the LFS files as modified until `git-lfs` is installed. The status digest differs from older host tools' only for a repository with filters, submodule changes or index flags (assume-unchanged, skip-worktree); such a move between a current and an older host fails verification safely, and the stale-host-tools warning names the upgrade.
- No architectural conflicts were found; there are no OPEN architectural items from reconciliation.

**Dependencies still verified good** (2026-12-17, `main` @ `2609694`): per-host project index and `remo-host projects add/remove/list` (029); host access seam `get_host_access` with SSH and local implementations (029); workstation tab records `{host, project}` keyed by tab (028) and host-side tab records `~/.local/state/remo/tabs/<key>` (028); host-tools upgrade command per host (`upgrade_command_for`); protocol version 1 with additive operations in `capabilities`.

### Session 2026-12-17 (clarify, answered unattended with the recommended option)

- Q: How is the destination copy verified? → A: Both. A content manifest (every copied file's path, executable bit and SHA-256; symlinks by their target) must match between source and destination, **and** for a Git checkout the repository summary (every ref and its commit, HEAD, and the working-tree status) must match.
- Q: How does a remote → remote move copy data? → A: Streamed through the machine that runs the command. Hosts never need to reach or trust each other; the cost is that the data crosses the initiating machine's network twice. A direct host-to-host mode is deferred to a tracked issue.
- Q: Where does "the state of an interrupted move" live, so a second run can finish it from any machine? → A: On the hosts themselves (a staging folder and an incoming-move record on the destination, the backup record on the source), never only on the initiating machine. The rerun inspects both hosts and continues from what it finds.
- Q: When the command runs with `--json`, how are confirmations handled? → A: It never prompts in JSON mode. A move that would need a confirmation and was not given `--yes` declines exactly as an unanswered prompt does (exit 3, error document naming `--yes`).
- Q: What happens to the source dev container at retirement? → A: It stays stopped and is not removed; its images and named volumes stay on the source. The docs say so.
- Q: What about the source's host-side tab records for the project? → A: They are cleared on the source when the project retires. The workstation's tab records are re-pointed to the destination, which is what routes `remo resume` there; records are not copied host to host.
- Q: How much free space is "enough"? → A: The estimated size of what will be copied plus 10%, checked against the free space of the destination's filesystem; both numbers are shown.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Move a project from this machine to a server and keep every change (Priority: P1)

A developer works on project X on their own machine. They have uncommitted edits, an untracked new file, a local branch and a stash. The project needs more compute, so they move it to a registered server. Afterwards they open X on the server and find every one of those changes there, and their own machine keeps a backup of X until they remove it.

**Why this priority**: This is the core promise: moving without losing work. Every other story builds on it.

**Independent Test**: With two hosts (this machine and a server), create X with an uncommitted change, an untracked file, a local branch and a stash; run the move; check on the server that all four are present and that the source keeps a backup and no longer lists X.

**Acceptance Scenarios**:

1. **Given** X exists only on this machine with uncommitted and untracked changes, a stash and a local branch, **When** the user runs `remo projects move X --to server`, **Then** X is listed on the server under the same name with the same changes, stash and branch, X is no longer listed on this machine, and the command prints where the backup is and how to open X on the server.
2. **Given** X's terminals are open on the source, **When** the user runs the move, **Then** the command says X is live and asks to stop it; on "no" or end of input nothing changes on either host and it exits 3 naming `--yes`; with `--yes` it stops X and continues.
3. **Given** a successful move, **When** the user opens X on the server, **Then** the dev container is rebuilt there on first start and the session opens in X.

---

### User Story 2 - Nothing is retired unless the copy is proven complete (Priority: P1)

Whatever goes wrong — a refused precondition, a broken connection, a corrupted copy, an interruption — the project stays fully usable on at least one host, the source is never retired before the destination copy is verified, and the command says which state it stopped in and how to finish or roll back.

**Why this priority**: The feature moves user data; losing it is the one unacceptable outcome.

**Independent Test**: Inject a failure at each stage of a move (preflight, stop, copy, verification, install, retire) and check that the source is intact whenever the destination is not verified and installed, that the report names the stage and the next step, and that re-running the same command finishes the move or reports that it already happened.

**Acceptance Scenarios**:

1. **Given** any preflight check fails, **When** the user runs the move, **Then** nothing changes on either host and the message names the fix.
2. **Given** the destination copy differs from the source, **When** verification runs, **Then** the staging copy is discarded, the source is not retired, and the command fails naming what differed.
3. **Given** a move was interrupted after the destination copy was installed but before the source was retired, **When** the user runs the same command again, **Then** it re-checks that both copies are identical and then retires the source; if they differ it retires nothing and explains.
4. **Given** a move already completed, **When** the user runs the same command again, **Then** it reports that X already moved, changes nothing on either host, and makes sure resume points at the destination.

---

### User Story 3 - Move back, and between servers (Priority: P2)

The same command moves X from a server back to this machine, or from one server to another, with the same guarantees.

**Why this priority**: The prompt's round trip (local → server → local) and server → server are the remaining directions; they reuse US1/US2's machinery.

**Independent Test**: Move X local → server → local and server → server; after each move the changes from US1 survive.

**Acceptance Scenarios**:

1. **Given** X lives on a server, **When** the user runs `remo projects move X --to local`, **Then** X arrives in this machine's projects folder with its changes and the server keeps a backup.
2. **Given** X lives on server A, **When** the user runs `remo projects move X --to B` on a third machine, **Then** X is copied through that machine and verified, and A keeps a backup.

---

### User Story 4 - Resume follows the project (Priority: P2)

A terminal tab that was last in X on the source resumes X on the destination after the move.

**Why this priority**: The name is the project's identity everywhere; resume must not send the user back to a host where X no longer lives.

**Independent Test**: Record a tab as `{source, X}`, move X, check the tab now records `{destination, X}` and that the source has no host-side record naming X.

**Acceptance Scenarios**:

1. **Given** this machine's tab records point tabs at `{source, X}`, **When** the move completes, **Then** those records point at `{destination, X}`, and records for other projects or hosts are untouched.

---

### User Story 5 - Backups are visible and removed only on request (Priority: P3)

The user lists the backups a host keeps and removes one when they no longer need it.

**Why this priority**: Backups are the safety net; they must be findable and must never disappear on their own.

**Independent Test**: After a move, list the source's backups, remove one with confirmation, and check end of input declines.

**Acceptance Scenarios**:

1. **Given** a source kept a backup, **When** the user runs `remo projects backups list HOST`, **Then** the backup is shown with its project, path, destination and date.
2. **Given** a backup, **When** the user runs `remo projects backups remove HOST ID`, **Then** the command asks first; end of input declines (exit 3, naming `--yes`); "yes" or `--yes` removes the folder and its record.

### Edge Cases

- The destination already has a project named X, or something already occupies the destination folder → refused before anything changes.
- X's folder is missing on the source (index record points nowhere) → refused, naming `remo projects add`.
- The destination has too little free space → refused, showing needed and free bytes.
- X has a dev container configuration but the destination's container engine is not running or its dev container runtime is missing → refused, naming the fix. A project without one does not need them.
- Either host's tools are too old to move projects → refused, naming that host's upgrade command.
- A detached job of X is running on the source → refused, naming `remo jobs cancel`.
- `--from` omitted and X exists on more than one host (other than the destination) → refused, asking for `--from`; on none → refused (or, if the destination already holds X from an earlier move, "already moved").
- Source and destination are the same host → refused.
- The source changes after it was copied (someone opened it) → the pre-retirement re-check sees the difference and retires nothing.
- X becomes live again on the source between copy and retirement → retirement refuses.
- Files whose names differ only in letter case moving to a case-insensitive filesystem → verification fails; nothing retired.
- A Git checkout's ignored build outputs are not copied unless `--include-ignored`; a folder that is not a Git checkout is copied whole.
- Named container volumes and images are never copied.
- `--delete-source` removes the source checkout instead of keeping a backup, only after verification, and asks first unless `--yes`.

## Requirements *(mandatory)*

### Functional Requirements

**Command**

- **FR-001**: Users MUST be able to run `remo projects move NAME --to HOST [--from HOST] [--path PATH] [--include-ignored] [--delete-source] [--yes] [--json]`. HOST values resolve exactly as `remo shell HOST` does, including the `local` host.
- **FR-002**: When `--from` is omitted, the source MUST be the one registered host (other than the destination) that lists NAME among the hosts that answered; if none or more than one does, the command MUST refuse and say which hosts hold NAME and which did not answer. Moving to the host the project is already on MUST be refused.
- **FR-003**: Every direction MUST work: this machine → remote, remote → this machine, remote → remote, including moves started from a third machine.

**Preflight (before anything changes)**

- **FR-004**: The command MUST check, before changing anything on either host: NAME exists on the source and its folder is present; both hosts are reachable and their host tools support moving; the destination has no project named NAME and nothing occupies the destination folder; the destination has room for the estimated copy plus 10% (both numbers shown); and, when the project has a dev container configuration, the destination's container engine answers and its dev container runtime is installed.
- **FR-005**: A failed check MUST abort with a typed error naming what failed and the fix, with nothing changed on either host.
- **FR-006**: If the project is live on the source (open terminals or a running dev container), the command MUST say so and ask to stop it; `--yes` confirms. It MUST never stop a project the user was not told about: if the project became live after the check, the stop MUST refuse. A running detached job of the project MUST block the move with the cancel command named.
- **FR-007**: Confirmations MUST decline on end of input, say so on stderr, name `--yes`, and exit 3, with nothing changed. In `--json` mode the command MUST never prompt; a needed confirmation without `--yes` declines the same way.

**What is copied**

- **FR-008**: The copy MUST include the working tree, untracked files and the whole repository folder (branches, stashes, hooks, configuration). For a Git checkout, files Git ignores MUST be excluded unless `--include-ignored` is given; a folder that is not a Git checkout MUST be copied whole.
- **FR-009**: The dev container MUST be rebuilt on the destination, not copied. Container volumes and images MUST NOT be copied, and the docs MUST say so.

**Order and safety**

- **FR-010**: The move MUST run in this order: stop the project on the source; copy into a hidden staging folder on the destination; verify; move the staging folder into place and register NAME on the destination (in its projects folder, or at `--path`); retire the source.
- **FR-011**: Verification MUST compare a content manifest of the source (after the copy) with one of the staging copy — same files, same executable bits, same contents, same symlink targets — and, for a Git checkout, the same refs, HEAD and working-tree status. Any difference MUST discard the staging copy and leave the source untouched.
- **FR-012**: The source MUST NOT be retired until the destination copy is verified and installed, and retirement MUST re-check that the source still matches the verified copy and is not live; otherwise it retires nothing.
- **FR-013**: Retirement MUST remove NAME from the source's project list and keep the checkout as a dated backup on the source, unless `--delete-source` is given (which asks first unless `--yes`). The command MUST print the backup's location.
- **FR-014**: An interruption at any point MUST leave the project fully usable on at least one host. The command MUST report the stage it stopped in and how to finish (re-run the same command) or roll back.
- **FR-015**: Re-running the same move MUST complete an interrupted one or report that it already happened, from any machine that can reach both hosts. The state used for this MUST live on the hosts.

**Resume**

- **FR-016**: After the move, this machine's tab records that pointed at `{source, NAME}` MUST point at `{destination, NAME}`; host-side tab records naming NAME on the source MUST be cleared.

**After the move**

- **FR-017**: The command MUST print how to open the project on the destination (`remo shell HOST -p NAME`) and that the first start rebuilds the dev container; when workspace approval may be needed there it MUST point to the approval docs.
- **FR-018**: Retirement MUST revoke the source path's remo-owned reference-runtime workspace approval, if present, and say so; workspace approvals MUST NOT be copied to the destination.

**Backups**

- **FR-019**: Users MUST be able to list a host's backups (`remo projects backups list HOST [--json]`) and remove one (`remo projects backups remove HOST ID [--yes]`, confirmation as FR-007). Backups MUST never be removed silently.

**Output and compatibility**

- **FR-020**: With `--json`, the move and backup listing MUST print exactly one document on stdout (`"schema": 1`), progress on stderr, and the spec 039 error document on failure with the error's exit code.
- **FR-021**: The host-script protocol MUST stay at version 1; new host verbs MUST be additive and advertised in `capabilities`.

**Docs and gates**

- **FR-022**: `docs/moving-projects.md` MUST describe the three directions, what moves and what is rebuilt, the safety order, backups, interrupted moves, and the limits (volumes, images, live sessions, workspace approval). `docs/automation.md` MUST list the new JSON documents.
- **FR-023**: Tests MUST cover each direction's flow through the host-access seam, every preflight refusal, every confirmation decline, interruption at every stage and the rerun outcomes, verification failure (nothing retired), tab-record re-pointing, and name collision; and a real two-host run MUST prove an uncommitted file and a stash survive. The real-host check in the incus smoke job MUST move a project from the runner to the container and back.

### Key Entities

- **Move**: one transfer of project NAME from a source host to a destination host; identified by a move id; stages: preflight, stopped, copied, verified, installed, retired, done.
- **Staging copy**: a hidden folder beside the destination folder holding the copy until it is verified.
- **Manifest**: the per-file record (path, executable bit, content digest, symlink target) and its overall digest, plus the Git summary for a checkout.
- **Incoming-move record**: on the destination, notes that NAME arrived by a move (move id, source, mode); used by reruns.
- **Backup**: the retired source checkout kept under a hidden, dated name on the source, with a record (id, project, path, destination, date).
- **Tab record**: a workstation record mapping a terminal tab to `{host, project}`; a host-side record mapping a tab to a project.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In 100% of tested moves in every direction, an uncommitted change, an untracked file, a local branch and a stash are present on the destination after the move.
- **SC-002**: In 100% of injected failures (each preflight refusal, a decline, a verification mismatch, an interruption at each stage), the project is complete on at least one host and the source is never retired without a verified destination copy.
- **SC-003**: A second run of any completed or interrupted move ends with the project on exactly the destination and the source retired, or with an explicit "already moved", with no data loss.
- **SC-004**: After a move, resuming a tab that was in the project reaches the destination host on the first attempt.
- **SC-005**: Backups stay until the user removes them; zero backups are removed without a confirmation or `--yes`.
- **SC-006**: Every `--json` invocation prints exactly one parseable document on stdout, including on failure.

## Assumptions

- Both hosts run remo host tools that include the new move verbs; older hosts are refused with their upgrade command.
- The machine running the command can reach both hosts (directly for itself, over SSH for others).
- The destination folder is chosen by the destination's rules: its projects folder (or `~/projects` when it has none), or `--path`.
- Git is available on hosts where the project is a Git checkout (remo's host setup already requires it).
- Data volume is that of a source checkout; no resumable partial transfer is needed — an interrupted copy restarts.
- Project names are unchanged by a move; renaming on move is out of scope.
- Out of scope: copying container volumes or images, live migration of a running session or container, keeping a project on two hosts in sync, and a direct host-to-host transfer (tracked as follow-up).
