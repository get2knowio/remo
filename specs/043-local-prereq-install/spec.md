# Feature Specification: Offer to install missing local prerequisites, with consent

**Feature Branch**: `043-local-prereq-install`

**Created**: 2026-12-21

**Status**: Draft

**Input**: Notion queue page "Remo — Before We Announce 08b". On a local host (the user's own workstation), `remo local setup` and `remo local check` detect prerequisites and never install them: a missing required tool stops setup with the install command for the platform, and the user copies it, runs it, and re-runs setup. Caddy (needed only for the browser editor, `remo ide local`) is the most visible case: remote hosts get a pinned Caddy installed by remo, local hosts make the user install it. The owner decided (2026-12-21) that remo should offer to install what is missing, always asking first. Supersedes spec 030's local-host rule "remo detects these; it never installs them" (now "detects and offers to install with consent") and spec 032 FR-062 (Caddy detected, never installed on local hosts: Caddy becomes an offered install like the rest). Remote hosts are unchanged.

## Clarifications

### Session 2026-12-21

Answered unattended with the recommended option (the owner was not available). Verified against `main` at `c5d4ff5`.

- Q: A Linux workstation can have both Homebrew and its distribution's package manager. Which one does remo offer? → A: One package manager per machine, so the batch is one command: Homebrew when `brew` is on `PATH` (macOS, and Linux when it is there), otherwise the distribution's own (`apt` for Debian/Ubuntu, `dnf` for Fedora/RHEL, `pacman` for Arch, chosen from `/etc/os-release` and used only when its program is on `PATH`). Homebrew wins on Linux because it needs no `sudo` and carries what the distributions lack (deacon, a current tmux). With no usable package manager nothing is offered and every row is advice.
- Q: In an interactive run the person already answered remo's question; the package manager may ask again (apt's "Do you want to continue?"). Should remo suppress that second question? → A: No. After an interactive yes remo runs exactly the documented command it showed, so the package manager's own confirmation (which lists the extra dependencies it will pull in) is the person's to answer. Only `--yes`, the explicit unattended opt-in, adds the package manager's own assume-yes flag (`-y` for apt and dnf, `--noconfirm` for pacman; Homebrew does not ask), and the command shown is then the one with that flag. Whatever runs is exactly what was shown.
- Q: What exit status does `remo local setup` give when the person declines the install and a required tool is therefore still missing? → A: 3 (declined), as every other declined confirmation (spec 039, docs/automation.md); the message names the missing tools and the command. Without a terminal (nobody was asked) it stays 1 with today's message, unchanged. `remo local check` keeps its meaning (0 when every required tool is present at the end, 1 otherwise) whatever was answered.
- Q: Should `remo local setup` re-offer a missing optional tool (caddy, gh) on every run, or remember a "no"? → A: Offer it on every run that finds it missing, defaulting to no; remo keeps no new state for it (nothing on disk records a refusal). Without a terminal, and with `--json` but no `--yes`, nothing is asked. The automatic upgrade run that `remo shell` starts on an older local host does not count as consent to install anything: it only ever asks.
- Q: Debian's and Ubuntu's own Caddy package is older than the 2.11 remo needs. Offer it anyway? → A: No. Through apt, Caddy is advice only (the official Caddy packages, which need a repository remo does not add). The same applies to tmux on releases whose package is older than 3.4 (Debian 12 and earlier, Ubuntu 22.04 and earlier, and derivatives built on them). Elsewhere remo offers what the table lists, and after installing it detects again: a tool that is still missing or too old is reported as such rather than counted as fixed.
- Q: Does `--json` apply to both commands? → A: Yes, `remo local check --json` and `remo local setup --json`. A `--json` run never prompts (as `remo projects move --json`): it installs only with `--yes`; stdout carries exactly one document; the package manager's and the setup play's output go to stderr; `--json` with `--verbose` on setup is a usage error because the verbose play writes straight to stdout.
- Q: What if remo itself runs as root (a container, a CI image)? → A: The command drops its leading `sudo` (root needs none, and minimal images often have no `sudo`); otherwise it is unchanged. Homebrew refuses to run as root by itself; remo does not work around that.

### Session 2026-12-21 (review)

- Q: Can remo offer `brew install deacon`? → A: No, not yet. homebrew-core has no `deacon` formula and deacon's own tap is unpublished (deacon README, "Other installation methods"), so the name would fail the whole batch or match an unrelated formula. The devcontainer runtime is advice only on every package manager until the tap is published; it then needs a tap-qualified name, which the package-name check must be widened to allow. This amends FR-003 and research R1 (which assumed Homebrew carries deacon); everything else stands.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Install what is missing in one step during setup (Priority: P1)

A developer on a Mac with Homebrew runs `remo local setup`. caddy and fzf are missing. remo shows the prerequisites table, then one command — `brew install fzf caddy` (in the table's order) — and asks once: "Install these now? [y/N]". They answer yes; the command runs in their terminal; remo checks again, finds both, and finishes setup in the same run.

**Why this priority**: It removes the copy-run-rerun loop for the most common first-run case and is the reason for the feature.

**Independent Test**: With a fake package manager on `PATH` and fzf and caddy absent, run setup on a terminal and answer yes: the fake records exactly one call with both packages, detection runs again, and the local host is registered. With the same setup answer no: nothing is installed and nothing is registered (fzf is required).

**Acceptance Scenarios**:

1. **Given** fzf (required) and caddy (optional) are missing and Homebrew is present, **When** the developer runs `remo local setup` on a terminal, **Then** remo shows one command naming both packages and asks once, defaulting to no.
2. **Given** the developer answers yes, **When** the command succeeds, **Then** remo detects again and, with every required tool present, continues setup and registers the local host in the same run.
3. **Given** the developer answers no (or the terminal sends end of input), **When** a required tool is still missing, **Then** remo installs nothing, registers nothing, and stops with exit status 3 naming the missing tools and the command; **When** only optional tools were offered, **Then** setup continues and says what was skipped.
4. **Given** the install command fails, **When** it exits non-zero, **Then** remo reports the command and its exit status and stops with a typed error before registering anything.
5. **Given** the install command succeeds but a required tool is still missing or too old afterwards, **When** remo detects again, **Then** setup stops as today, naming that tool and what was found.

---

### User Story 2 - `remo local check` offers the same install (Priority: P1)

A developer runs `remo local check` to see what is missing. The table shows each tool; for those remo can install, it shows the one batch command and asks once. On yes it installs and shows the table again. On no it changes nothing.

**Why this priority**: `check` is the documented first step; offering there means the developer is never told to copy a command remo could run for them.

**Independent Test**: With a fake package manager and gh missing, run check on a terminal: yes installs and re-detects, no changes nothing; the exit status is 0 when every required tool is present at the end.

**Acceptance Scenarios**:

1. **Given** missing tools remo can install, **When** check runs on a terminal, **Then** it shows the table, the batch command, and asks once.
2. **Given** yes and a successful install, **Then** check shows the table again from a fresh detection and exits 0 only when every required tool is present.
3. **Given** nothing is missing, or nothing missing can be installed by remo, **Then** check asks nothing and behaves exactly as before.

---

### User Story 3 - No terminal, scripts and JSON (Priority: P1)

A script or CI job runs `remo local setup` or `check` with no terminal. remo prints the table and the command and changes nothing, as today. A script that wants the install passes `--yes`. A tool that reads the result passes `--json` and gets one document saying, per prerequisite, whether it was present, installed, offered, declined, failed, or left as advice.

**Why this priority**: Installing without a person's explicit yes would be a security and trust regression; the non-interactive contract (spec 039) must hold.

**Independent Test**: Run both commands with stdin closed and no `--yes`: the fake package manager is never called, the command is printed, and the exit statuses match today's. With `--yes` and no terminal: the fake is called once with the assume-yes form. With `--json`: stdout parses as exactly one JSON document in every case, including failures.

**Acceptance Scenarios**:

1. **Given** no terminal and no `--yes`, **When** either command finds installable tools missing, **Then** it prints the command, installs nothing, and setup with a required tool missing fails as today (exit 1).
2. **Given** `--yes`, **When** installable tools are missing, **Then** remo runs the command without asking, and the command shown is the one that runs.
3. **Given** `--json` without `--yes`, **Then** nothing is asked or installed and the document marks those tools `offered`; **Given** `--json --yes`, **Then** the package manager's output goes to stderr and stdout holds only the document.
4. **Given** `--json`, **When** setup stops (missing required tool, failed install), **Then** stdout holds one document carrying the error together with the prerequisite report, and the exit status is non-zero.

---

### User Story 4 - Advice for what remo will not install (Priority: P2)

Some prerequisites are never installed by remo: the container engine (Docker Desktop, OrbStack, Colima, Docker Engine), Homebrew or any package manager itself, tmux where the distribution's package is too old, Caddy through apt, and anything the detected package manager does not carry (deacon on every platform: it has no Homebrew formula yet, see Clarifications 2026-12-21). For those remo keeps today's behavior: it names how to get them and does not offer to run anything.

**Why this priority**: The boundary of what remo installs must be clear and safe, but it reuses today's advice text.

**Independent Test**: For each advice-only case, check that the row has advice, no package is offered, and the fake package manager is never called for it.

**Acceptance Scenarios**:

1. **Given** a Mac without Homebrew, **Then** every missing row is advice (`brew install …`, with where to get Homebrew) and nothing is asked.
2. **Given** Debian 12 with apt and tmux missing, **Then** tmux is advice (a newer build) while other missing tools are offered through apt.
3. **Given** a missing container engine, **Then** it is advice on every platform and never part of the batch.

---

### User Story 5 - One table, in the code and the docs (Priority: P2)

The table of install commands per platform in `docs/local.md` is the same table the code uses, and a test fails when they differ.

**Why this priority**: The docs table was the old source of truth; moving it into code must not let the two drift.

**Independent Test**: Change one package name in the code: the docs test fails and prints the table to paste.

**Acceptance Scenarios**:

1. **Given** the code's catalog, **When** the docs test renders it, **Then** it equals the table between the markers in `docs/local.md` byte for byte.

---

### Edge Cases

- **Homebrew and a distribution package manager both present on Linux**: Homebrew is used (clarification 1).
- **Distribution identified but its program not on `PATH`** (a container without `apt`): nothing is offered; the hint still names the distribution's command as advice.
- **Unknown distribution, or native Windows**: no package manager; rows keep their URL advice. WSL is Linux and follows `/etc/os-release`.
- **Running as root**: the command has no `sudo` (clarification 7).
- **`sudo` asks for a password**: the command runs in the foreground with the person's own terminal, so `sudo` prompts there; remo never reads, stores, passes or forwards a password and never uses `sudo -S` or an askpass helper.
- **`--yes` without a terminal and `sudo` needs a password**: `sudo` fails by itself; remo reports the command and its exit status and stops.
- **Ctrl-C while the package manager runs**: remo stops, reports that the install was interrupted, and registers nothing (exit 3).
- **The package manager program disappears between detection and the run**: reported as a failed install naming the command.
- **A tool installed but still not first on `PATH`** (an old system tmux ahead of Homebrew's): the re-detection reports what it found; a required tool stops setup as today.
- **Partial success** (one package of the batch fails): the package manager exits non-zero; remo stops; a re-run offers only what is still missing.
- **The automatic local upgrade from `remo shell`** calls setup with its own consent for the upgrade only; any install still asks (or, without a terminal, is only printed).
- **`--allow-ssh-resume` with `--yes`**: unchanged; `--yes` continues to cover it.
- **Nothing installable missing**: no question, no new output; both commands behave exactly as before.

## Requirements *(mandatory)*

### Functional Requirements

**Detecting and planning**

- **FR-001**: `remo local check` and `remo local setup` MUST detect the same prerequisites as today (bash >= 4, git, tmux >= 3.4, fzf, a devcontainer runtime, a container engine, and optional gh and caddy >= 2.11) and list each missing or too-old one.
- **FR-002**: remo MUST choose at most one package manager per run: Homebrew when `brew` is on `PATH`, otherwise on Linux the distribution's (`apt`, `dnf` or `pacman`, from `/etc/os-release` `ID`/`ID_LIKE`) when its program is on `PATH`; otherwise none.
- **FR-003**: For each missing or too-old prerequisite, remo MUST classify it as **offered** (the chosen package manager carries a suitable package) or **advice** (remo will not install it). Advice-only, always: the container engine; Homebrew or any package manager; the devcontainer runtime except through Homebrew; tmux through apt on Debian 12 and earlier, Ubuntu 22.04 and earlier and their derivatives; Caddy through apt; anything when no package manager was chosen.
- **FR-004**: The package names and commands per package manager MUST live in one catalog in the code, which is the single source of truth for both the offered command and the per-row install hint, and the prerequisites table in `docs/local.md` MUST be generated from it and checked equal by a test.
- **FR-005**: The offered command MUST be exactly the documented one for the package manager — `brew install P…`, `sudo apt install P…`, `sudo dnf install P…`, `sudo pacman -S P…` — with every offered package in one invocation, in the order of the `remo local check` table, without duplicates. Under `--yes` it MUST add only the package manager's own assume-yes flag (`-y`, `-y`, `--noconfirm`; none for Homebrew). When remo runs as root the leading `sudo` MUST be omitted.

**Consent**

- **FR-010**: remo MUST NOT run any install command without an explicit yes at its prompt or `--yes` on the command line. Any other consent — including the automatic upgrade run started by `remo shell` — MUST NOT count.
- **FR-011**: On a terminal, without `--yes` and without `--json`, remo MUST show the command and ask once for the whole batch: "Install these now? [y/N]". The default MUST be no; end of input MUST decline (spec 039's shared confirmation, naming `--yes`). The call site MUST be pinned in the confirmation audit.
- **FR-012**: Without a terminal (stdin is not a terminal) and without `--yes`, remo MUST print the command and change nothing, as today. With `--json` and without `--yes`, remo MUST NOT ask and MUST NOT install.
- **FR-013**: `--yes` MUST install the offered batch without asking, on `check` and `setup` alike.

**Running the install**

- **FR-020**: The command MUST run in the foreground, attached to the person's terminal, as an argument list (no shell), so `sudo` prompts are the person's own. remo MUST NOT read, store, pass or forward a password, MUST NOT use `sudo -S`, an askpass helper or any privilege escalation other than the package manager's own documented `sudo` command.
- **FR-021**: Package names MUST come only from the catalog; each MUST be a plain package name (lowercase letters, digits and `+._-`, not starting with `-`), checked by a test.
- **FR-022**: After a successful install remo MUST detect again and continue with the new results in the same run. A prerequisite that is still missing or too old MUST be reported as such, not as installed.
- **FR-023**: A failed install (non-zero exit status, or the program not found) MUST raise a typed error from `core/errors.py` naming the command and its exit status; setup MUST stop before registering anything. An interrupted install (Ctrl-C) MUST stop with exit status 3 and register nothing.
- **FR-024**: In JSON mode the package manager's standard output MUST go to stderr, so stdout carries only the document.

**Outcomes**

- **FR-030**: Optional tools (gh, caddy) MUST be offered like required ones but MUST never block setup; declining them MUST NOT be an error.
- **FR-031**: When a required tool is still missing after the offer, setup MUST stop and register nothing: exit status 3 when the person declined the offer, exit status 1 (today's message) when nobody was asked or nothing could be offered.
- **FR-032**: `remo local check` MUST exit 0 when every required tool is present after any install and 1 otherwise; a failed install MUST exit 1 with the typed error; it MUST remain read-only unless the install is accepted.
- **FR-033**: `remo local check --json` and `remo local setup --json` MUST print exactly one JSON document (`schema` 1) reporting the package manager, the offered command, whether it was asked, the outcome (`none`, `installed`, `declined`, `not_asked`, `failed`) and exit status, and per prerequisite its final status and action (`none`, `installed`, `offered`, `declined`, `failed`, `still_missing`, `advice`) with its install command or advice. setup adds its result; a failure adds the error while keeping the report. `setup --json --verbose` MUST be refused as a usage error.
- **FR-034**: Remote hosts MUST be unchanged.

**Documentation**

- **FR-040**: `docs/local.md`, the README, `docs/automation.md`, `docs/support-matrix.md`, `docs/operator-handbook.md`, the command help and CLAUDE.md/AGENTS.md MUST describe the new behavior; statements that remo never installs local prerequisites (Caddy included) MUST be amended. Public output MUST stay product-neutral.
- **FR-041**: Every skip, decline and failure path MUST have an automated test with the package manager faked; no test may touch the network or a real package manager.

### Key Entities

- **Package manager**: the one program remo may run (`brew`, `apt`, `dnf`, `pacman`), with its documented install command and assume-yes flag.
- **Catalog entry**: one prerequisite with its package name per package manager, or the advice used where it has none.
- **Install plan**: the chosen package manager, the offered packages in table order, the command, and the advice-only rows.
- **Install report**: what happened in this run — asked or not, outcome, exit status, and per-prerequisite action and final status.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: On a machine missing caddy and fzf, `remo local setup` shows one command, asks once, installs on yes, detects again and finishes setup in one run (one package-manager invocation, zero re-runs).
- **SC-002**: With no terminal and no `--yes`, 100% of runs of either command invoke the package manager zero times and print the command.
- **SC-003**: Zero code paths reach the install runner without an explicit yes or `--yes` (every path covered by a test with a fake runner).
- **SC-004**: The docs table and the code agree, by test, byte for byte.
- **SC-005**: Every `--json` run, successful or failed, prints exactly one parseable document on stdout.

## Assumptions

- The package names in today's `docs/local.md` table are correct for their platforms; they move into code unchanged except where a clarification above says otherwise (Caddy through apt, deacon on Linux without Homebrew).
- `sudo` is the documented way to run `apt`, `dnf` and `pacman` installs; Homebrew runs as the user.
- Detection is unchanged and remains `PATH`-driven; a newly installed tool is found when the package manager puts it on `PATH` (Homebrew's prefix, `/usr/bin`).
- Real package managers on macOS, Debian/Ubuntu, Fedora and Arch are exercised only by owner checks; automated tests fake them.
