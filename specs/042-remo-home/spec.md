# Feature Specification: Local remo home launcher for projects across hosts

**Feature Branch**: `042-remo-home`

**Created**: 2026-12-20

**Status**: Draft

**Input**: Spec prompt "Local remo home launcher for projects across hosts". Add `remo home`, an optional, account-free browser launcher that runs in the foreground on the developer's workstation. A developer who remembers the project they want but not which machine it lives on runs one command, finds the project in one list that spans every registered host (this machine and remote hosts), and opens that project's existing Dev Container IDE — the browser editor of spec 032, whose terminals are the shared tmux terminals of spec 033 — in its own browser tab. It extends the host and project inventory of spec 039 (`remo list`) to the browser and reuses the IDE and lifecycle contracts and the host and workspace trust safeguards (spec 035) already shipped.

## Clarifications

### Session 2026-12-20

Answered unattended with the recommended option (the owner was not available). Verified against `main` at `e4ca9a3`.

- Q: How does Home learn each project's dev container state and IDE opt-in without one extra host call per project? → A: `remo-host projects list --json` gains two additive fields under host protocol 1 — `container` (`running`, `stopped`, `absent`, `none`, `unknown`) and `ide` (whether the project carries the IDE marker) — from values the verb already computes; a host whose tools predate them shows both as unknown. No new verb and no per-project call during discovery.
- Q: How can Home tell a stopped provider instance from an unreachable host, without starting anything? → A: A provider MAY declare an optional read-only state query on its descriptor (additive to the provider API; it never starts anything). Discovery calls it, inside the host's budget, only for a host that did not answer; a provider without one leaves that host "unreachable". The `ec2` plugin declares it; providers that cannot start a host through remo need none.
- Q: How does a developer sign in when Home cannot open the browser itself (`--no-open`, no default browser, or a different browser)? → A: Home prints a single-use sign-in link to its own terminal (never to a log or a file), valid for five minutes or until first use, and prints a fresh one each time Enter is pressed in that terminal. Nothing else accepts a sign-in.
- Q: What happens when a second `remo home` is started while one is running? → A: It runs independently on its own port with its own sign-in, target identifiers and forwards; there is no single-instance lock and no shared state file, and neither instance touches the other's forwards.
- Q: How does Home recover when its forward to a remote host drops while project tabs are open? → A: It re-establishes the forward automatically, non-interactively, on the same local port, up to three attempts with increasing delay (about 1, 3 and 9 seconds); after that the host is shown as disconnected and the next Open of a project on it tries again.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Find a project without remembering its host (Priority: P1)

A developer runs `remo home`. A browser tab opens on a page served by their own workstation. It lists every project on every registered host — this machine and their remote hosts — in one searchable list. They type part of the project's name; the list narrows to the matching projects, each labelled with its host. Two projects with the same name on different hosts appear as two rows that are told apart by host. A host that is slow or unreachable does not hold up the list: its row shows that it is still being asked, then that it did not answer, with the projects last seen there marked with the time they were seen.

**Why this priority**: Finding the project is the reason the launcher exists. Without it nothing else in the feature has value, and on its own it already answers "where does my project live?".

**Independent Test**: Register this machine, one reachable SSH host carrying a project with the same name as a local one, and one unreachable host. Run `remo home --no-open`, sign in with the printed link and check that both reachable projects appear before the unreachable host's timeout ends, are distinguishable by host, and that the unreachable host is labelled as such. Press refresh and confirm that no host, container or editor changed state.

**Acceptance Scenarios**:

1. **Given** a local project `api` and a project `api` on SSH host `box`, **When** the developer opens Home and searches `api`, **Then** two rows appear, one labelled with this machine (local) and one labelled `box` (remote), each with its IDE availability, container state and terminal count when known.
2. **Given** a third registered host that does not answer, **When** Home loads, **Then** the two reachable projects are listed and actionable before that host's discovery budget ends, and the third host is then shown as unreachable with its last observed projects (if any) labelled stale with their observation time.
3. **Given** no registered hosts or no projects anywhere, **When** Home loads, **Then** it shows an empty state that names the commands that add a host or a project (`remo local setup`, `remo add`, `remo projects add`).
4. **Given** any inventory state, **When** the developer presses Refresh, **Then** discovery runs again with the same bounds and no host, instance, container or editor is started, stopped, configured or charged for.
5. **Given** port 8765 is busy, **When** the developer runs `remo home --port 8765`, **Then** Home refuses to start and names the port and how to choose another; **When** they run `remo home` without `--port`, **Then** Home picks a free port by itself.

---

### User Story 2 - Open the project's IDE with the same terminals as over SSH (Priority: P1)

From the list, the developer chooses Open on a project. A new browser tab opens on that project's IDE (the editor of spec 032), on that project's own isolated address. The terminals inside it are the same running terminals they would reach with `remo shell HOST -p PROJECT`: the same processes, the same working directories. Opening the same project again, or reloading its tab, reuses what is already running: no new terminals appear, and Home does not stack up connections.

**Why this priority**: Opening is the second half of the core promise. With User Story 1 it is the minimum viable launcher.

**Independent Test**: Start a terminal over SSH (`remo shell box -p api`) and run a long-lived process in a known directory. From Home, Open `api` on `box`; in the IDE's terminal list, find the same process and directory. Press Open again and reload the tab: the terminal count is unchanged and Home holds a single connection to `box`.

**Acceptance Scenarios**:

1. **Given** a reachable remote project whose IDE is enabled, **When** the developer presses Open, **Then** a new tab opens the project's IDE through an authenticated forward that Home owns, on the project's own isolated address, and the Home tab stays where it was.
2. **Given** a local project whose IDE is enabled, **When** the developer presses Open, **Then** the IDE opens through this machine's own loopback access, with no SSH forward.
3. **Given** an SSH terminal running a process in directory D, **When** the IDE is opened from Home, **Then** the IDE's terminals include that same running process in D.
4. **Given** a project already opened from Home, **When** the developer presses Open again or reloads the project tab, **Then** no duplicate terminal, editor or forward is created and the tab keeps working.
5. **Given** a stopped dev container on a reachable host, **When** the row is shown, **Then** its action reads "Start and open"; pressing it starts the container and editor exactly as `remo ide HOST -p PROJECT` would.

---

### User Story 3 - Every blocked case gives a safe next step (Priority: P2)

Not every project can be opened at once. The IDE may be disabled for the project, the host's tools may be too old, the inventory may be stale, or the host itself may be a stopped instance that costs money to start. In every such case Home explains, in plain words, why the project cannot be opened right now and offers the CLI command that fixes it — or, for a stopped billable host, asks for explicit consent before starting it. Home never enables a project, never upgrades a host and never starts a billable host on its own.

**Why this priority**: The launcher must be safe before it is convenient. These paths prevent surprise charges and silent changes, but the core find-and-open flow works without them for the common case.

**Independent Test**: Prepare one project with the IDE disabled, one host with outdated tools, one stale (unreachable) host, one stopped billable host, and decline the start for that host. Each case shows a reason and a next step; nothing on any host changes. Remove a host from the registry and press Open on its row from the old page: the launch is refused.

**Acceptance Scenarios**:

1. **Given** a project whose IDE is not enabled, **When** the developer presses its action, **Then** Home explains that the IDE is not enabled for this project and shows `remo ide HOST -p PROJECT` as the step that enables it; the project is not changed.
2. **Given** a host whose tools are too old for the IDE, **When** its project is chosen, **Then** Home names the host's upgrade command and does not run it.
3. **Given** a project whose dev container must be recreated to carry the editor, or whose host runs a devcontainer runtime the IDE does not support, **When** it is chosen, **Then** Home explains why and names the CLI step; it never recreates a container.
4. **Given** a stopped instance on a billable provider, **When** the developer chooses "Start and open", **Then** Home shows the provider's cost notice and asks for explicit confirmation; **When** they decline, **Then** nothing is started and Home says how to start it later; **When** they confirm, **Then** the host is started, then the project is opened.
5. **Given** stale inventory for a host, **When** the developer chooses a project from it, **Then** Home re-checks the host and the project before launching and refuses with a reason if they no longer match.
6. **Given** a page loaded before a host was removed from, or reassigned in, the registry (or before Home restarted), **When** the developer presses Open on a row from that page, **Then** the launch is refused and the page is told to refresh.
7. **Given** a host whose key is not yet trusted, or a workspace the host has not approved, **When** a project on it is chosen, **Then** Home names the CLI step that establishes trust (`remo shell HOST`, the workspace-trust approval) and does not prompt or change trust settings.

---

### User Story 4 - Home stays local, private and disposable (Priority: P2)

Home listens only on this machine's loopback interface and answers only a browser that has signed in to it. A page from anywhere else — another website, or one of the developer's own project IDE tabs — cannot read Home's list or make it launch anything. When the developer closes Home, it ends only what it started: their SSH sessions, terminals, running jobs, IDEs on hosts and `remo ide` forwards started from the CLI carry on.

**Why this priority**: A local control page that can start things is a security boundary. It must hold before the feature ships, but it protects the flows of User Stories 1–3 rather than adding a user-visible capability.

**Independent Test**: With Home running, confirm it listens only on loopback; request its list and its launch action without signing in, with a foreign `Origin`, with a project IDE's origin, with a made-up target identifier and with GET instead of the required method: every request is refused. Inspect Home's output and the files it writes for secrets. Close Home while an SSH terminal, a detached job and a CLI `remo ide` forward are running: all three survive, and Home names the tabs that lost their connection.

**Acceptance Scenarios**:

1. **Given** Home is running, **When** its listening sockets are inspected, **Then** it listens only on the loopback address.
2. **Given** a request without Home's sign-in, or with a `Host` other than Home's own, or with a foreign or project `Origin`, **When** it reaches Home, **Then** it is refused and nothing is listed or launched.
3. **Given** a launch request by GET, or without Home's anti-forgery token, or naming an identifier Home did not issue, or carrying a command, path, URL or SSH option, **When** it reaches Home, **Then** it is refused.
4. **Given** Home has run and launched projects, **When** its terminal output, logs and the files it wrote are inspected, **Then** no login secret, sign-in code or credential appears in them.
5. **Given** an SSH terminal, a detached job, a CLI `remo ide` forward and Home-opened project tabs, **When** Home is closed, **Then** the SSH terminal, the job, the CLI forward and every IDE and terminal on the hosts keep running; Home ends only the forwards it started and says which project tabs lost their connection and how to reopen them.
6. **Given** Home is not installed, never run or disabled, **When** any existing CLI command runs, **Then** it behaves exactly as before.

---

### User Story 5 - A documented, demonstrated workflow (Priority: P3)

A developer installs remo from a release wheel and follows the documentation to start Home, refresh it, open projects on a local and an SSH host, shut it down and recover from the common failures. The record of what was actually demonstrated, and on which platforms, is kept with the feature.

**Why this priority**: It qualifies the feature for release but adds no behavior.

**Independent Test**: From a clean install of the built wheel, follow the guide end to end on a Linux workstation with a local host and an SSH host; record the outcome and every platform not tested.

**Acceptance Scenarios**:

1. **Given** a clean install of the release wheel, **When** the developer follows the guide, **Then** startup, refresh, opening a local and a remote project, and shutdown behave as documented.
2. **Given** the support matrix, **When** it is read, **Then** it carries a row for Home per workstation platform with its status and evidence, and untested platforms are marked as such.

---

### Edge Cases

- **Busy port**: `--port N` is refused before anything else starts when N cannot be bound on loopback; without `--port`, Home picks a free loopback port.
- **Second Home**: a second `remo home` while one runs gets its own port, sign-in, identifiers and forwards; it never shares or takes over the first one's forwards, and there is no lock file.
- **Older host tools**: a host whose `projects list` lacks the `container` and `ide` fields shows both as unknown; its projects can still be opened (the launch re-check asks the host directly).
- **No browser**: when the default browser cannot be opened (or `--no-open` is given), Home prints its address and a single-use sign-in link to the terminal and keeps running.
- **Sign-in link used or expired**: the link works once and expires five minutes after it is issued; pressing Enter in Home's terminal prints a fresh one. An already signed-in tab keeps its session until Home exits, including across reloads.
- **Another server on the loopback address** (for example a project's dev server forwarded to a `127.0.0.1` port): cookies are not scoped by port, so it receives Home's session cookie. The anti-forgery token is therefore in no response a cookie alone can fetch: it is handed to the browser only at sign-in and kept per tab, so a new tab, or Home's page reopened from history, shows how to get a fresh link instead of a working page (#383).
- **Home restarted**: every sign-in, anti-forgery token and target identifier of the previous run is invalid; an old tab is told to sign in again.
- **Same name on two hosts**: rows are keyed by host and project, never by name alone; search shows both.
- **Host listed twice under different names** (two registry entries for one machine): each entry is its own row, as `remo list` does.
- **Project moved (spec 041) or removed since the page loaded**: the launch re-check finds it missing on that host and refuses with a refresh hint.
- **Registry entry reassigned** (same name now points elsewhere, or was re-created): the target's recorded identity no longer matches; the launch is refused.
- **Registry unreadable, newer format or busy**: Home shows the registry error as remo's other commands do and lists nothing it cannot read; it never writes the registry.
- **Provider plugin not installed for a registered entry**: counted as unlisted, as in `remo list`.
- **Connection to a remote host drops while a project tab is open**: Home notices that the forward ended, re-establishes it on the same local port non-interactively (up to three attempts, about 1, 3 and 9 seconds apart), and marks the host disconnected if that fails; the IDE tab recovers on reload once the forward is back.
- **Host key changed or unknown, interactive SSH prompt needed**: discovery and launch use non-interactive access only, so the host is reported unreachable or untrusted with the CLI step; no prompt ever appears.
- **Billable host start declined or interrupted**: nothing further is attempted; the row shows the host as stopped with the CLI start command.
- **Local host IDE door already running on its own port**: Home uses that door's port rather than asking for another, as `remo ide` does.
- **Many hosts**: discovery asks hosts concurrently up to the inventory's limit and reports any host not asked in time as such, exactly as `remo list` does.
- **Home exits while a launch is in progress**: the host-side work continues to completion on the host (as with a CLI `remo ide` interrupted after the host call); Home releases its forward and says the project may need reopening.
- **Ctrl-C, terminal closed, or SIGTERM**: all three end Home the same way, releasing only Home-owned forwards.

## Requirements *(mandatory)*

### Functional Requirements

**Starting and signing in**

- **FR-001**: remo MUST provide `remo home [--port PORT] [--no-open]`. It MUST serve Home on the workstation's loopback address only, on PORT when given and otherwise on a free port chosen by the operating system, and MUST open the default browser on Home's sign-in link unless `--no-open` is given.
- **FR-002**: `--port` MUST be validated (1–65535) and refused, before anything else starts, when it cannot be bound on loopback; the refusal MUST name the port and how to choose another.
- **FR-003**: Home MUST run in the foreground until Ctrl-C, SIGTERM or the loss of its controlling terminal, and MUST print, on stderr, its address, how to stop it, and (when stdin is a terminal) that pressing Enter prints a fresh sign-in link. Its address MUST be the first line on stdout.
- **FR-004**: Access to Home MUST require a sign-in: a random single-use sign-in code (at least 128 bits) carried in the link, valid for at most five minutes and only until first use, exchanged for a session cookie that is `HttpOnly`, `SameSite=Strict`, scoped to Home's origin and valid only for the life of the process. The link MUST be given only to the browser launcher, or printed to Home's own terminal when `--no-open` is given or no browser could be opened; when stdin is a terminal, pressing Enter MUST print a fresh link. No other path accepts a sign-in.
- **FR-004a**: Each `remo home` process MUST be independent: its own port, sign-in, anti-forgery token, identifiers and forwards, with no lock file or shared runtime state between processes.
- **FR-005**: Home MUST be optional and self-contained: it MUST need no account, no hosted service and no new installed component beyond remo itself, and every existing CLI command MUST behave the same whether or not Home is used.

**Finding projects (read-only discovery)**

- **FR-010**: Home MUST list projects from remo's existing local registry of hosts, through each host's existing non-interactive access path, using the same bounded, concurrent, read-only discovery as `remo list`, and MUST share its cache of last observations.
- **FR-010a**: The host's read-only project listing MUST report, additively under host protocol 1, each project's dev container state (`running`, `stopped`, `absent` — configured but never created —, `none` — the project has no dev container configuration —, `unknown`) and whether it carries the IDE marker; a client MUST treat a missing field as unknown. Discovery MUST NOT make a per-project host call.
- **FR-010b**: A provider MAY declare an optional read-only instance state query. Discovery MUST use its answer only for a host that did not answer, MUST call it within that host's budget (alongside the probe, amended 2026-12-22, #381: asked only after a probe that hangs to its timeout, it had too little time left), and MUST NOT call any step that can start an instance; a provider without one MUST leave such a host "unreachable".
- **FR-011**: Each row MUST show the project's name, its host, whether the host is this machine (local) or remote, the IDE's availability for that project, the dev container state, and the terminal count when known. Rows MUST be identified by host and project together.
- **FR-012**: Home MUST offer a search that filters rows by project name and by host name, and a Refresh action that re-runs discovery with the same bounds.
- **FR-013**: Discovery MUST be bounded per host and independent across hosts: rows from hosts that answer MUST appear, and be actionable, while slower hosts are still being asked; a host that exceeds its budget MUST be reported as unreachable without delaying any other.
- **FR-014**: Home MUST distinguish these states, each with a short reason: for hosts — reachable, unreachable, needs upgrade, stopped (only when the host did not answer and its provider's read-only state query, FR-010b, reports the instance stopped), and not asked; for projects — live, stale (last observation of a host that did not answer now), and unknown (a field the host did not report); for dev containers — running, stopped, absent, none (a project without a dev container, which the IDE cannot open), and unknown. Any value not observed in the current discovery MUST carry the time it was observed.
- **FR-015**: Discovery MUST NOT start, stop or configure any host, instance, container or editor; run any provider pre-connect step that can start an instance; run any host configuration or upgrade; run any verb that applies the host's terminal stop rule; change any trust setting; or require an interactive SSH prompt, password or host-key confirmation.
- **FR-016**: When there are no hosts, or no projects on any reachable host, Home MUST show an empty state naming the commands that add a host or a project.

**Opening a project**

- **FR-020**: Home MUST launch only targets it identified itself: each row carries an opaque identifier, issued by the running Home process, that maps to one registry entry (with a fingerprint of that entry) and one project name. Home MUST refuse any identifier it did not issue in this run.
- **FR-021**: Before launching, Home MUST re-resolve the target against the current registry and re-check, on the host, that the project still exists and what its IDE state is. A missing or changed registry entry, a project that is no longer on that host, or a host that now reports another identity MUST refuse the launch with a refresh hint.
- **FR-022**: Opening MUST reuse the launch path of `remo ide HOST -p PROJECT` (spec 032): the same host-side open, the same capability, runtime and mount checks, the same single-use editor login, the same per-project isolated address. Local projects MUST be reached through this machine's own loopback access; remote projects through an authenticated SSH forward bound to workstation loopback.
- **FR-023**: Each project MUST open in its own browser tab, on its own origin, never on Home's origin; the editor's login secret MUST be delivered only to the signed-in Home page, in a response that is not cached, and used once to navigate the new tab.
- **FR-024**: Home MUST label the action per row: "Open" when the project's container and editor can be reached without starting a host; "Start and open" when the dev container is stopped or the host is a stopped instance. Starting a stopped instance whose provider is billable MUST require an explicit confirmation in the page that shows the provider's cost notice; a declined confirmation MUST start nothing.
- **FR-025**: Home MUST preserve every existing safeguard: project opt-in to the IDE (the marker), host trust (host-key enrollment), the host's tool version and capabilities, and the host's workspace authorization. Home MUST NOT enable a project, recreate a container, upgrade a host's tools, enroll a host key or approve a workspace; for each of these it MUST explain why the project cannot be opened and show the CLI command that does it.
- **FR-026**: Every refusal or failure MUST reach the page as a typed, actionable message (what failed, why, the next step) built from remo's error taxonomy; the page MUST never show a stack trace.

**Forwards and lifetime**

- **FR-030**: Home MUST own at most one forward per remote host, created on first Open of a project on that host and reused by every later Open of any project on that host. Repeated Open and browser reload MUST NOT create another forward, editor or terminal.
- **FR-031**: When a Home-owned forward ends while Home runs, Home MUST re-establish it non-interactively on the same local port (so open tabs keep their origin and sign-in), up to three attempts with increasing delay (about 1, 3 and 9 seconds), then report the host as disconnected; the next Open of a project on that host MUST try again.
- **FR-032**: On exit, Home MUST end only the forwards it started, MUST print which hosts' project tabs lose their connection and how to reopen them (`remo ide HOST -p PROJECT` or `remo home`), and MUST NOT stop any editor, door, container, terminal or detached job, nor any forward or session started by another remo process.
- **FR-033**: Home MUST keep no state beyond its process except the shared inventory observation cache; no sign-in code, session, token, editor login secret or credential may be written to disk.

**Keeping Home local**

- **FR-040**: Home MUST reject any request whose `Host` header is not Home's own loopback address and port.
- **FR-041**: Every state-changing request (launch, start, refresh) MUST use a non-GET method, MUST carry Home's per-run anti-forgery token, and MUST come from Home's own `Origin`; a missing or foreign `Origin` — including any project IDE origin — MUST be refused. Read requests MUST require the session cookie and MUST NOT be readable cross-origin. The anti-forgery token MUST NOT appear in any response obtainable with the session cookie alone (#383).
- **FR-042**: Home MUST accept only known target identifiers and a closed set of actions from the browser. It MUST NOT accept commands, paths, URLs, host addresses or SSH options from the browser.
- **FR-043**: Home's pages MUST forbid framing and set a restrictive content policy so no other page can embed or script them.
- **FR-044**: Home's output and logs MUST redact sign-in codes, editor login secrets and credentials, and inventory data shown or cached by Home MUST contain none (on-disk state: FR-033).
- **FR-045**: Home MUST be independent of the frozen `remo web` console: it MUST NOT import, extend or require the console, its extra or its frontend, and MUST work when the console's extra is not installed.
- **FR-046**: Home MUST NOT provide editing, terminals, file transfer, host provisioning, accounts, sync, relays, a listener on any non-loopback address, a custom URL handler, or a background agent that outlives the command.

**Documentation and qualification**

- **FR-050**: The documentation MUST cover starting Home, signing in manually, refresh and states, opening and starting, shutdown and what survives it, limitations, and recovery from each refusal; the support matrix MUST carry Home's rows with status and evidence; the README and CLI reference MUST list the command.
- **FR-051**: Every refusal, skip and failure path in this specification MUST be covered by an automated test; the demonstrations on real hosts and a real browser MUST be recorded as owner checks with their actual results and the platforms not tested.

### Key Entities

- **Home session**: one running `remo home` process — its loopback address and port, its per-run sign-in state, anti-forgery token, issued target identifiers and owned forwards. Nothing of it outlives the process.
- **Sign-in code**: a single-use, short-lived secret that, presented once, gives one browser a session cookie for this Home session.
- **Inventory row**: one project on one host, with host context (local or remote, billable), IDE availability, container state, terminal count, freshness and observation time.
- **Target identifier**: an opaque, per-session handle for one row, bound to a registry entry fingerprint and a project name; the only thing the browser may name in a launch.
- **Owned forward**: a loopback forward Home started to one remote host's IDE door, with its local port, health and the project tabs opened through it.
- **Launch outcome**: what a launch returned to the page — the project tab's address and single-use editor login, or a typed refusal with its next step.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: With one unreachable host among the registered hosts, every reachable project is listed and can be opened within the discovery budget of a single host (5 seconds by default) plus two seconds, regardless of how long the unreachable host takes.
- **SC-002**: Ten consecutive Refresh actions produce zero lifecycle changes on any host (no instance, container or editor started or stopped) and zero provider start calls.
- **SC-003**: Opening a project from Home shows the same running terminals (process and working directory) as `remo shell HOST -p PROJECT`; five repeated Opens and reloads leave the terminal count and the number of Home-owned forwards unchanged (one per remote host).
- **SC-004**: Each of the five blocked cases (IDE disabled, outdated host, stale inventory, stopped billable host, declined start) shows a reason and a next step, and in none of them does any host change state.
- **SC-005**: 100% of requests that are unauthenticated, from a foreign or project origin, with a forged or stale target identifier, or a launch by GET are refused; none lists or launches anything.
- **SC-006**: After Home exits, 100% of independently started SSH terminals, detached jobs, CLI forwards and host-side editors are still running, and no secret appears in Home's output, logs or files.
- **SC-007**: A developer starting from a clean wheel install can find and open a project on a local host and on an SSH host by following the guide alone.

## Assumptions

- The local registry (`core/registry.py`) and the bounded inventory of `remo list` (spec 039) are the only sources of hosts and projects; Home adds no discovery mechanism of its own.
- The IDE of spec 032 (host launcher, door, single-use login, per-project origins) and the shared terminals of spec 033 are what Home opens; Home does not change how either works on the host.
- Host and workspace trust (spec 035) and non-interactive transports (spec 037) are unchanged and are what make discovery and launch prompt-free.
- A default discovery budget of 5 seconds per host, as `remo list`.
- The default browser on the workstation resolves `*.localhost` to loopback, as spec 032 already requires.
- Workstation platforms are the ones remo supports (Linux and macOS; Windows through WSL2); platforms without a live demonstration are recorded as unverified.
- The frozen web console remains available and untouched; Home is not its replacement and does not change its removal policy.
