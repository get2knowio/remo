# Feature Specification: The Remo Session in the Browser (Browser IDE, Step 1)

**Feature Branch**: `032-browser-session`

**Created**: 2026-12-03

**Status**: Draft (amended 2026-12-05)

**Amendment (2026-12-05)**: the owner decided on 2026-12-05 that remo switches
from Zellij to tmux everywhere, and that a project's session can hold several
terminals, each surface showing them natively. That foundation is spec
[033-tmux-terminals](../033-tmux-terminals/spec.md). This spec is amended in
place, because it has no plan and no code yet: the browser no longer shows the
session through Zellij's web client (Zellij is gone), but through a small web
terminal program behind the same front door (open question OQ-6), whose every
connection is one more viewer of the session, exactly like an ssh client. The
front door, its security requirements and the command are unchanged. OQ-1
(Zellij key bindings) is answered by spec 033; OQ-4 and OQ-5 (Zellij's version
and web sharing) no longer apply. The stop-rule story follows spec 033. Text
about Zellij that is kept below is marked as describing `main` before spec 033.


**Input**: User description: "Remo browser IDE: build it session-first, so the browser shows the project's real remo session through one front door per host, with the editor added second and 'a new dev container' as its own command." (Approved direction, owner decision of 2026-12-03. This spec covers the first step only, "the session in the browser". Steps 2 and 3 are outlined under [Later steps](#later-steps-out-of-scope-for-this-spec) and get their own specs.)

## Context

### What this feature is

Today a person reaches a project on a remo host in a terminal: `remo shell
<host> -p <project>` opens an ssh connection and attaches to the project's
**remo session**. After spec 033, a remo session is the set of the project's
**terminals**, kept by tmux (a terminal multiplexer: it keeps programs running
when nobody is attached and lets several clients view them). For a project
with a **dev container** (the container described by the project's
`devcontainer.json`) the terminals live inside the dev container; otherwise
on the host. Several clients can view one terminal at once, and they all see
the same screen.

This feature lets the same person open that same session in a web browser,
from any workstation that can reach the host over ssh, without opening any
new network port on the host and without a password per project. The browser
shows the real session, not a copy: what is typed in the browser appears in
every ssh client attached to the session, and the other way round.

It is the first of three steps toward a browser IDE for remo. The editor
(step 2) and "a new isolated dev container" (step 3) are deliberately later,
separate specs.

It is also the replacement that the deprecation notice of the in-repo web
console points to (`docs/web-session-interface.md`, `README.md`, pull request
#304: "a `remo ide` command is planned"). This spec does not remove that
console; its removal needs step 2 and is announced separately.

### Terms used in this spec

- **Remo host**: any machine remo manages projects on: the machine remo runs
  on (`remo local`, Linux or macOS), a host added over ssh (`remo add`), an
  Incus or Proxmox container or virtual machine, a Hetzner server or an AWS
  EC2 instance. This spec says "the remo host" and never assumes a particular
  kind.
- **Workstation**: the machine the person runs the `remo` command and the
  browser on. For a local host the workstation and the remo host are the same
  machine.
- **Remo user**: the account on the remo host that owns the projects and runs
  their sessions.
- **Front door** (or **door**): one small web server per remo host, run as the
  remo user. Every browser request for every project on that host goes
  through it. It checks that the request comes from a logged-in browser, then
  passes it to the right place.
- **Unix socket**: a file that a server listens on instead of a network port.
  Only accounts that the file's permissions allow can connect to it. Nothing
  on the network can.
- **Port forwarding over ssh**: OpenSSH's `-L` option. The ssh client listens
  on a port on the workstation's loopback address (127.0.0.1) and carries each
  connection through the existing ssh connection to an address, or a unix
  socket, on the remote host.
- **Web terminal program**: a small program on the remo host that shows a
  terminal in a browser page and, for each browser connection, runs one fixed
  command on the host with a terminal attached (OQ-6; ttyd was named, not
  tested). Here that command is the same viewer path `remo shell -p` uses
  (spec 033), so a browser tab is one more viewer of the session.
- **Terminal**, **viewer**, **reserved key**: as defined in spec 033.

- **Login link**: a link that `remo ide` opens in the browser. It carries a
  single-use secret that the door exchanges for its own login cookie.
- **Exec session**: a process started inside a running container from outside
  it (`docker exec`, `deacon exec`). The container engine lists them; remo's
  stop rule counts them.
- **Stop rule**: the "last one out stops it" rule that `remo-session-shell`
  applies when a session shell exits (pull request #303, described below).

### How remo works today, where this feature touches it (read in the code)

*Amendment note:* the Zellij details below describe `main` before spec 033 and
are kept as the record this spec was first written against. Spec 033 replaces
session creation, the key configuration, the Zellij version handling and the
session folders; the session shell, the stop rule (with one added condition),
the transports, the pre-connect checks and the command names still apply.


- **Session creation.** `project-menu` and `project-launch` create a
  project's session with `zellij attach --create <project> options
  --default-shell ~/.local/bin/remo-session-shell --default-cwd <project
  dir>` (`ansible/roles/user_setup/templates/project-menu.sh.j2`, around line
  494; `project-launch.sh.j2`, lines 194 to 210). `remo shell -p` reaches
  `project-launch` over ssh (`src/remo_cli/core/ssh.py`,
  `build_project_launch_remote_cmd` and `shell_connect`); `remo-host sessions
  attach` execs `project-launch` too (`remo-host.sh.j2`).
- **The session shell.** `remo-session-shell.sh.j2` runs as every pane's
  shell. Outside a project session, or for a project with no dev container,
  it hands over to the user's login shell (lines 68 to 85). For a dev
  container project it runs the runtime's `up`, then `exec` into the
  container, and on exit applies the stop rule.
- **The stop rule (pull request #303).** On exit, a session shell stops the
  project's container only if all of these hold: remo started it (recorded id
  and start time match); no other live remo session shell for the project
  remains (one `pid-N` file per live shell under
  `~/.local/state/remo/sessions/<host>-<hash>/`); the container has no open
  exec session (`docker inspect` `.ExecIDs`); neither
  `<project>/.devcontainer-keep-running` nor
  `~/.local/state/remo/keep-running` exists; and the engine could be queried
  (`remo-session-shell.sh.j2`, lines 13 to 36 and 309 to 375; README section
  "When remo stops a project's devcontainer"). Closing a pane, killing the
  session or dropping the connection never stops the container.
- **Zellij configuration on remote hosts.** The `zellij` Ansible role writes
  `~/.config/zellij/config.kdl` (`ansible/roles/zellij/templates/config.kdl.j2`).
  It clears every default key binding and binds only `Ctrl d` to detach, with
  a single borderless pane and no tab or status bar: the outer session is
  meant to be a thin wrapper whose keys pass through to the tools inside it.
  **So on a remote remo host today there is no key that opens a second pane in
  a project session.** On a local host remo does not manage the Zellij
  configuration (spec 029 edits no user configuration files), so the person's
  own key bindings apply.
- **Zellij version.** The role installs the latest GitHub release, or the
  distribution package when it is at least `zellij_min_version`, which is
  0.40.0 (`ansible/roles/zellij/defaults/main.yml`). Zellij keeps its session
  sockets in a folder per Zellij version, so an upgrade hides sessions that
  are still running under the old version; `live_session_guard.yml` defers an
  upgrade while sessions are live.
- **Where sessions live.** On Linux every host script sets `XDG_RUNTIME_DIR`
  to `/run/user/<uid>` when it is unset and that folder exists, so every entry
  point sees the same sessions (`remo-host.sh.j2`, `project-launch.sh.j2`). On
  macOS `remo_pin_session_dir` in `remo-lib.sh.j2` pins `ZELLIJ_SOCKET_DIR` to
  `~/.local/state/remo/zellij` (mode 0700).
- **How the `remo` command reaches a host.** `src/remo_cli/core/host_access.py`
  has two transports: `SshAccess` for every remote host, and `LocalAccess`,
  which runs the host scripts directly and does **not** support port
  forwarding (`supports_tunnels()` returns false). `remo shell -L` already
  forwards TCP ports and opens the browser on the first one
  (`core/ssh.py`, `shell_connect`). remo never changes the ssh server's
  forwarding settings on any host.
- **Pre-connect checks.** `remo shell` and `remo resume` check the host's
  scripts version before connecting and offer the exact upgrade command
  (`cli/shell.py`, `core/ssh.probe_host_tools`); EC2 hosts get a pre-connect
  hook that starts a stopped instance (`descriptor.connection.pre_connect_hook`).
  `remo-host capabilities --json` advertises the operations a host supports.
- **Downloaded binaries.** The `zellij` and `deacon` roles download pinned
  (deacon) or latest (Zellij) release tarballs from GitHub with `get_url` and
  **do not check a digest** (`ansible/roles/deacon/tasks/main.yml`,
  `ansible/roles/zellij/tasks/main.yml`). This feature's new binary must not
  follow that precedent (FR-030).
- **Existing command names.** `remo` has `shell`, `resume`, `cp`, `add`,
  `remove`, `configure`, `local`, `projects`, `web` (the deprecated console),
  `connector`, `providers`, `self-update`, `completion` and one group per
  provider (`src/remo_cli/cli/main.py`). There is no `ide` and no `open`.

### Evidence labels

*Amendment note:* the items about Zellij's web client below were tested and
remain true, but no longer drive the design. The 2026-12-05 exploration's
results are summarised in spec 033's evidence section.


Most of the design was run end to end in a design exploration on 2026-12-03,
in throwaway containers on a single Linux machine (arm64, Docker 29, Zellij
0.46.1, Caddy 2.11.9, deacon 0.5.0, a headless Chromium). Its findings are
used here with one of three labels:

- **Tested**: run in that exploration and the result observed.
- **Read**: taken from documentation, release notes or source code, not run.
- **Inferred**: reasoning only; not tested by anyone yet.

Nothing in the exploration ran on a real remo host, over a real ssh
connection, on Incus, Proxmox, Hetzner, EC2, macOS or rootless Podman.

What the exploration showed for this step:

- A Zellij session whose pane shell ran `deacon exec` was shown by the Zellij
  web client; a command typed in the browser ran in the dev container and the
  ssh-side view of the pane showed the same line. **Tested.**
- A Caddy front door listened on a unix socket with mode 0600 and on a
  loopback port; it returned 401 without its cookie, 403 for a wrong login
  secret, and a redirect plus cookie for the right one; it passed `/z/*` to the
  Zellij web server. **Tested.**
- The Zellij web server has no unix-socket option and must listen on TCP;
  it was bound to 127.0.0.1. **Tested** (`zellij web --help`).
- Zellij web's responses carry `X-Frame-Options: DENY` and a content security
  policy without `frame-ancestors`; the door replaced the first with
  `frame-ancestors 'self'`, and a page served by the door could then frame the
  session. **Tested.**
- A browser reload reattached to the same session. **Tested.**
- Memory: the Zellij web server used about 11 MB and Caddy about 22 MB.
  **Tested.**
- A container given the host's Zellij socket folder could run a command on the
  host as the remo user. **Tested.** A container given the engine's socket
  could list every container through the engine API; the step from there to
  root on the host was not run. **Read.**
- `zellij attach --create-background <name> options --default-shell X`
  started the plain login shell, not X, once, in 0.46.1. **Tested (one try).**
- Visiting a session name that does not exist makes the Zellij web client
  create a session with Zellij's default shell. **Read.**
- Zellij web's "remember me" login lasts four weeks. **Read.**
- OpenSSH forwards a workstation port to a remote unix socket with
  `-L 127.0.0.1:<port>:<socket path>`. **Read; not run** (no ssh server was
  available in the exploration).

## Clarifications

### Session 2026-12-03

Direction approved by the owner: session-first; one front door per host;
editor second; "a new dev container" as its own command; opt-in per project
first, host-wide later; a dev container never holds the Zellij socket or the
engine socket. The open questions below are the ones left for the owner. The
spec is written with each recommendation in place, so it reads as a whole;
`/speckit-clarify` records the answers.

### Session 2026-12-05

Owner decisions that amend this spec (see the amendment note at the top):
remo switches from Zellij to tmux everywhere; a session holds several
terminals, all still running when the person comes back, from any surface;
each surface shows them natively (over ssh and in the plain browser view as
tabs, in the editor as its own terminal panel); a terminal lives until someone
ends it, and the dev container stays up while any terminal exists; the
editor's trash icon ends that terminal everywhere, asking first when something
is running in it; closing a browser tab, the editor or an ssh connection ends
nothing. A dev container still never holds a host multiplexer's socket or the
engine socket, and the host never runs a multiplexer client against a socket a
container controls. The foundation is spec 033.

## Open Questions for the Owner

*Amendment note:* OQ-1 is answered by spec 033 (several terminals, one reserved
key `Ctrl ]`, a tab bar with two or more terminals). OQ-4 and OQ-5 no longer
apply, because Zellij is gone. OQ-2 and OQ-3 stand. OQ-6 is new.

- **OQ-6: Which web terminal program, or none.** With Zellij's web client gone,
  the browser needs another way to show a terminal. *Recommendation:* a small
  web terminal program behind the front door (ttyd was named; **not tested**:
  its unix-socket listening, its licence, its pinned static builds and its
  argument handling are to be checked), started per host by `remo ide`,
  listening only on a unix socket next to the door's, with arguments from the
  URL disabled, running for each connection the fixed viewer command for the
  project the door routed (the door passes only an enabled project's name).
  The alternative is to make the editor (step 2) the only browser view and
  drop this step as a separate deliverable; the cost is about 1.2 GiB of
  memory per project with the editor open (**Tested**), which rules out small
  hosts and phones. Spec 033's OQ-2 asks the same question; one answer settles
  both.
- **OQ-1 (answered by spec 033): Key bindings for a second shell.** remo's managed Zellij
  configuration on remote hosts has no key that opens a new pane (see
  Context). In the browser, "a new terminal" therefore has no key today.
  Should remo's project sessions gain a small set of pane bindings (new pane,
  move focus, close pane), which those keys would then no longer pass through
  to tools inside the session? *Recommendation:* yes, a minimal set chosen to
  avoid the common bindings of tmux, Zellij, helix and neovim run inside the
  container, applied only to project sessions, the same on every remo host
  remo configures. Without it step 1 shows the session but cannot open a
  second shell in it on remote hosts.
- **OQ-2: Local hosts.** On a local host there is no ssh connection to carry
  the browser to a unix socket, and a browser cannot open a unix socket
  itself. Accept a door on a loopback port (127.0.0.1) there, protected by the
  door's cookie and its host-name and origin checks? *Recommendation:* yes,
  for both Linux and macOS local hosts. Other accounts on the same machine can
  reach a loopback port, but not without the door cookie; on a single-user
  desk machine that is acceptable. A local host reached over ssh from another
  workstation (spec 030) uses the socket as any remote host does.
- **OQ-3: Which proxy.** The front door needs a reverse proxy with cookie
  checks, header rewriting and websockets. *Recommendation:* Caddy, as tested,
  pinned to one version with its SHA-512 digests committed in remo and checked
  on download (FR-030). Revisit only if a single-use login link (FR-012) proves
  impractical with a static Caddy configuration; the alternatives are listed
  under [Dependencies](#dependencies-and-known-problems).
- **OQ-4 (no longer applies): Raise remo's minimum Zellij version for every host.** The web
  client needs 0.43, and serving it under a path prefix needs 0.44 (**Read**).
  remo's floor is 0.40. *Recommendation:* raise the floor to 0.44 on every
  host remo configures, not only where the browser is enabled, so every host
  runs one behaviour; the existing live-session guard still defers an upgrade
  while sessions run. Local hosts are detected, not upgraded: `remo ide`
  refuses there with the install hint when Zellij is older.
- **OQ-5 (no longer applies): Which sessions the Zellij web server shares.** Zellij can share
  sessions with its web client host-wide. *Recommendation:* share only the
  sessions of projects that opted in (FR-020), if Zellij allows sharing per
  session; if validation shows it can only share every session on the host,
  share every session, since the door and the Zellij token gate all of them
  equally and the remo user can already open any of them over ssh.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Open a project's session in the browser (Priority: P1)

A person who works on a project over ssh wants the same session in a browser
tab: at a borrowed machine, on a tablet with a keyboard, or beside the editor
on their own desk. They run one command on their workstation. It makes sure
the session, the dev container, the web terminal program and the front door
are running on the host, opens a forwarded port, and opens the browser on a
single-use login link. The browser shows the project's session with the same
content an ssh client shows: the terminal last shown, with the tab bar when
there are two or more terminals.

**Why this priority**: it is the whole point of step 1 and the smallest thing
worth shipping. It also proves the front door that steps 2 and 3 reuse.

**Independent Test**: on a remote Linux remo host with a scratch project that
has a dev container, run the command from the workstation; the browser shows
a shell inside the dev container; an ssh client attached with `remo shell
<host> -p <project>` shows the same screen, and typing in either appears in
both.

**Acceptance Scenarios**:

1. **Given** a host with the scratch project opted in and no session running,
   **When** the person runs `remo ide <host> -p <project>`, **Then** the
   session and the dev container start, and the browser shows a shell inside
   the dev container within the time in SC-002.
2. **Given** the project's session is already attached from an ssh client,
   **When** the person runs the command, **Then** the browser shows the same terminal, and no second session for the project is created.
3. **Given** the browser shows the session, **When** the person reloads the
   page, **Then** it shows the same session again with its history, without a
   new login.
4. **Given** the command is run a second time for the same project, **When**
   the door, the web terminal program and the session are already up, **Then**
   nothing new is started on the host and the browser opens on the same
   session (idempotent, constitution principle VII).
5. **Given** a second project on the same host, **When** the person opens it,
   **Then** it uses the same door and the same browser login; nothing new
   listens on the host.
6. **Given** the person closes the browser and stops the command on the
   workstation, **Then** nothing changes on the host: every terminal and the
   container keep running exactly as after an ssh client detaches.
7. **Given** the session has three terminals, **When** the browser shows it,
   **Then** the tab bar lists all three, and `Ctrl ]` then a digit switches
   between them in the browser as over ssh (if the browser passes `Ctrl ]`,
   validation item 7).

---

### User Story 2 - Nothing new is reachable from another machine (Priority: P1)

The person needs to know that putting a session in the browser has not opened
the host to anyone else. Every new listener is either a unix socket only the
remo user can open, or a loopback port behind a secret.

**Why this priority**: a remo session is a shell on the host. Anything that
exposes it to the network turns a convenience into a breach.

**Independent Test**: with the browser session open, list the host's
listening sockets and probe the host from a second machine; then check the
socket's mode, the cookie, the login link's single use and the headers, as
listed in FR-010 to FR-019.

**Acceptance Scenarios**:

1. **Given** the browser session is open on a remote host, **When** the host's
   TCP listeners are listed, **Then** there is no new one: the door and the
   web terminal program listen only on unix sockets.
2. **Given** a second machine on the host's network, **When** it tries every
   address, **Then** it reaches neither the door, nor the web terminal
   program, nor any terminal.
3. **Given** another account on the host, **When** it tries to connect to the
   door's socket, **Then** the connection is refused by the file's
   permissions.
4. **Given** a login link that has already been used once, **When** it is
   opened again (in any browser), **Then** the door refuses it.
5. **Given** a page from another origin open in the same browser, **When** it
   tries to frame the session or open its websocket, **Then** the browser or
   the door refuses.

---

### User Story 3 - The browser follows spec 033's stop rule (Priority: P1)

The person relies on spec 033's rule: a container remo started stays up while
any terminal exists, and is stopped under the "last one out" rule of pull
request #303 when the last terminal has ended. The browser must not change it:
a browser connection is one more viewer, exactly like an ssh client, and ends
nothing when it goes.

**Why this priority**: pull request #303 fixed sessions killing each other's
containers. A browser client that silently kept containers alive, or stopped
them, would undo that.

**Independent Test**: the scenarios below, on a real host, comparing the
container's state and the exit message with and without a browser attached.

**Acceptance Scenarios**:

1. **Given** a container remo started and one terminal, viewed both from ssh
   and from the browser, **When** both viewers go away (the ssh client
   detaches and the browser tab closes), **Then** the terminal and the
   container keep running.
2. **Given** the same setup, **When** the person types `exit` in the terminal
   from the browser, **Then** the container stops when, and only when, it
   would have stopped had the same `exit` been typed from ssh (spec 033,
   FR-040), and the message is the same.
3. **Given** two terminals (one opened from ssh, one from the browser with
   `Ctrl ]` then `c`), **When** the browser's terminal ends, **Then** the
   container keeps running; **When** the other then ends, **Then** the
   container stops under spec 033's rule.
4. **Given** any of the above, **When** the browser is attached, reloaded and
   closed any number of times, **Then** no terminal is created or ended, and
   the stop rule's decision is the same as with no browser at all.
5. **Given** `remo ide` found no terminal, **Then** it created terminal 1 the
   same way `remo shell -p` does, and nothing else.
6. **Given** either keep-running marker exists, **Then** the result is the
   same as today: the container is left running and the exit says why.

---

### User Story 4 - Turn the browser on for one project (Priority: P2)

The browser session is opt-in per project at first. A project is enabled by a
marker file in its folder, like `.devcontainer-keep-running`. The first
`remo ide` for a project asks before creating the marker.

**Why this priority**: it keeps the exposure small while the feature is new,
and matches the owner's direction (per project first, host-wide later).

**Independent Test**: on a host with two projects, enable one; the door
serves the enabled one and refuses the other.

**Acceptance Scenarios**:

1. **Given** a project without the marker, **When** the person runs `remo ide`
   in a terminal, **Then** it asks whether to enable the browser for that
   project, creates the marker only on "yes", and otherwise stops without
   changing anything.
2. **Given** a project without the marker and no terminal to ask in, **When**
   the command runs without `--yes`, **Then** it stops with a message naming
   the exact command that enables it.
3. **Given** one project enabled and one not, **When** the browser asks the
   door for the other project's session, **Then** the door refuses it.
4. **Given** the marker is removed, **When** the browser next asks for that
   project, **Then** the door refuses it; sessions already running are not
   stopped.

---

### User Story 5 - Stop the browser parts on a host (Priority: P3)

The person can stop the door and the web terminal program on a host with one
command, and can invalidate every browser login on that host.

**Why this priority**: everything else starts on demand; a person also needs
a way to turn it off and to revoke access, for example after using a borrowed
machine.

**Independent Test**: run the stop command; the door's socket and the web
terminal program's socket are gone, terminals and containers are untouched, and
a browser that was logged in must log in again after the next `remo ide`.

**Acceptance Scenarios**:

1. **Given** the door and the web terminal program run, **When** the person
   runs `remo ide <host> --stop`, **Then** both stop, open browser views
   close, and no terminal or container changes state.
2. **Given** a browser that holds a door cookie, **When** the person runs
   `remo ide <host> --logout`, **Then** that cookie no longer opens anything on
   that host, and the next `remo ide` issues a new one.

---

### Edge Cases

- **The ssh server forbids forwarding.** A host whose ssh server sets
  `AllowStreamLocalForwarding no`, `AllowTcpForwarding no` or
  `DisableForwarding yes` cannot carry the browser. remo never changes those
  settings; `remo ide` must detect the refused forward and say which setting
  blocks it.
- **The workstation's port is taken.** `remo ide` picks a free loopback port,
  or uses `--port` and refuses a port in use, as `remo shell -L` does.
- **Two remo hosts open in one browser.** Browsers scope cookies by host name,
  not by port, so two doors on `127.0.0.1:<p1>` and `127.0.0.1:<p2>` see each
  other's cookies. The door's
  cookie name must be distinct per host, every door must reject requests whose
  `Origin` is not exactly its own (FR-016), and the plan must decide whether
  each host gets its own loopback host name (for example
  `<host-id>.localhost`, which current browsers resolve to the loopback
  address; **Inferred**, to be validated).
- **A project name the door does not know.** The door refuses names that are
  not enabled projects (FR-021) before anything runs; the web terminal program
  never takes a name from the browser, only the fixed command for the project
  the door routed (FR-022), so a crafted URL cannot start a shell on the host
  where a dev container shell was expected.
- **tmux upgraded under running terminals.** Spec 033 keeps each tmux version
  until its servers end and attaches with the right one (spec 033, FR-063);
  the browser uses the same viewer path, so it inherits that.
- **`/run/user/<uid>` removed at logout.** On hosts using systemd-logind
  without "linger", that folder is removed when the remo user's last login
  ends (**Inferred**). The door's socket must not live there; FR-011 puts it
  under the remo user's home.
- **Keys the browser keeps.** Browsers do not pass some key combinations to a
  page (for example `Ctrl W`, `Ctrl T`, `Ctrl N` in common browsers), so they
  cannot reach a program in a browser tab (**Inferred**). remo's reserved key
  `Ctrl ]` (spec 033) must reach the session from the browser; whether it does
  was not tested. The documentation must list the keys that do not reach the
  session and the work-around (for example, an installed web app window), once
  validated.
- **Detach in the browser.** `Ctrl ]` then `d` in the browser ends that
  browser view only; every terminal keeps running, as for ssh.
- **The dev container fails to start.** The browser shows the same message the
  session shell prints over ssh, because it runs the same viewer path.
- **No container engine running.** As today, the session shell falls back to a
  plain host shell with the engine's start hint; the browser shows it.
- **Plain projects.** A project without a dev container works the same way:
  the browser shows its session, whose terminals run on the host (spec 033).
- **The marker created from inside the container.** The marker lives in the
  project folder, which the container can write to, so a process in the
  container can enable the browser for its own project. This exposes nothing
  beyond the door, which still gates every request.
- **A project that mounts the engine socket itself.** Some dev containers
  mount the engine's socket on purpose. That is the project's choice and
  predates this feature; `remo ide` should warn when the running container
  holds the engine socket or a host multiplexer's socket folder (FR-018).
- **EC2 hosts reached through AWS Systems Manager.** Port forwarding rides the
  same ssh connection, which uses a proxy command there; expected to work
  (**Inferred**). The separate SSM connector (`remo connector`) is not a way in
  for this feature.

## Requirements *(mandatory)*

### Functional Requirements

**The command**

- **FR-001**: remo MUST provide `remo ide [HOST] [-p PROJECT]`. HOST resolves
  exactly as in `remo shell` (registry names, short names, the picker when
  omitted); without `-p` it lists the host's projects and asks which one.
- **FR-002**: Before connecting, `remo ide` MUST run the same pre-connect steps
  as `remo shell`: the provider's pre-connect hook (for example starting a
  stopped EC2 instance) and the host-scripts version check, with the same
  upgrade offer naming the exact command. A host whose scripts do not
  advertise the new operation in `remo-host capabilities` MUST be treated as
  needing an upgrade.
- **FR-003**: `remo ide` MUST, in one call to the host, make sure each of these
  is running, starting only what is not: the dev container and the project's
  session with at least one terminal (exactly as `remo shell -p` would, spec
  033), the web terminal program and the front door. A second run with
  everything up MUST start nothing (principle VII).
- **FR-004**: `remo ide` MUST then forward a free workstation loopback port to
  the door (FR-010) and open the default browser on a login link (FR-012). It
  MUST print the link's address without the secret, so a person can open the
  door again in another browser after a fresh `remo ide`.
- **FR-005**: `remo ide` MUST keep the forward open in the foreground until
  interrupted, saying so, and MUST support `--no-open` (print, do not open a
  browser) and `--port PORT`.
- **FR-006**: `remo ide HOST --stop` MUST stop the door and the web terminal
  program on that host and nothing else. `remo ide HOST --logout` MUST
  invalidate every door cookie issued on that host (US5).
- **FR-007**: Every failure MUST raise remo's typed errors with an actionable
  message (principle III): forwarding refused (naming the ssh server setting),
  host scripts too old (naming the upgrade command), door or web terminal
  program failed to start (naming the log file on the host), project not enabled
  (naming the enabling command).

**The front door**

- **FR-010**: On every remote host the door MUST listen only on a unix socket.
  It MUST NOT listen on any TCP port. On a local host it MUST listen only on a
  loopback port (127.0.0.1), and never on another address (see OQ-2).
- **FR-011**: The socket MUST be mode 0600, owned by the remo user, in a folder
  of mode 0700 owned by the remo user, under the remo user's home (not under
  `/run/user/<uid>`). The door MUST refuse to start if the folder exists with
  another owner or wider permissions, as `remo_pin_session_dir` does.
- **FR-012**: The login link's secret MUST be random (at least 128 bits),
  issued for one `remo ide` run, accepted at most once, and refused after 120
  seconds even if unused. It MUST NOT be written to the host's logs, to remo's
  output, or to the workstation's disk.
- **FR-013**: The door cookie MUST be `HttpOnly` and `SameSite=Strict`, MUST
  carry a name unique to the host, and MUST last at most 30 days. Its secret
  MUST be stored on the host only in a file of mode 0600 under the folder of
  FR-011. `--logout` replaces it.
- **FR-014**: Every request without a valid cookie MUST get 401, except the
  login path. A wrong or used login secret MUST get 403.
- **FR-015**: The door MUST reject any request whose `Host` header is not the
  loopback address and port (or loopback host name) it was opened on, so a web
  page that points its own domain at 127.0.0.1 cannot use the door.
- **FR-016**: The door MUST reject every websocket upgrade, and every request
  that changes state, whose `Origin` header is not exactly the door's own
  origin.
- **FR-017**: Pages served through the door MUST be framable only by pages of
  the door's own origin (`frame-ancestors 'self'`); the door MUST NOT remove
  framing protection beyond that.
- **FR-018**: remo MUST NOT give any dev container a host multiplexer's socket
  or socket folder, or the container engine's socket, by any mount, variable or
  configuration it adds, and MUST NOT run a multiplexer client on the host
  against a socket a container controls (spec 033, FR-021 and FR-022). The
  explorations showed that each of these gives the container a shell on the
  host. `remo ide` SHOULD warn when the project's running container has the
  engine socket or a host socket folder mounted by the project's own
  configuration.
- **FR-019**: The door MUST log each refused request (status and path, never a
  secret or cookie) to a file on the host readable only by the remo user.

**The web terminal program and sessions**

- **FR-020**: The browser session MUST be enabled per project by a marker file
  `<project>/.remo-ide`. `remo ide` MUST ask before creating it in a terminal,
  accept `--yes`, and otherwise refuse with the enabling command. remo SHOULD
  add the marker's name to the repository's local exclude file so it is not
  committed by accident. A host-wide switch is a later change.
- **FR-021**: The door MUST serve only the sessions of enabled projects; a
  request for any other project name MUST be refused with 404 before it
  reaches the web terminal program.
- **FR-022**: The web terminal program MUST listen only on a unix socket with
  the same mode and folder rules as the door's (FR-011), or on 127.0.0.1 where
  it cannot (then FR-023 applies), and MUST run, for each connection, only the
  fixed viewer command for the project the door routed. It MUST NOT accept a
  command, arguments or environment from the browser or the URL.
- **FR-023**: The web terminal program MUST NOT have a login of its own beyond
  the door (the door's cookie and checks gate every request); if it can only
  listen on TCP, it MUST require a secret that only the door sends.
- **FR-024**: Every browser connection MUST be a viewer exactly as defined in
  spec 033: it attaches to the terminal last shown (or creates terminal 1),
  shows the tab bar when there are two or more terminals, and ends nothing
  when it closes.
- **FR-025**: The web terminal program MUST be pinned, digest-checked (FR-030)
  and run as the remo user.
- **FR-026**: Neither the door nor the web terminal program may call the
  container engine. The only container access is the viewer command, which
  runs the devcontainer runtime's `exec` with fixed arguments, as `remo shell`
  does (spec 033, FR-021).

**The stop rule**

- **FR-027**: The stop rule MUST be spec 033's (today's rule plus "no terminal
  exists", spec 033 FR-040 to FR-044), with no browser-specific change. Every
  scenario of User Story 3 MUST hold.

**Installing the parts**

- **FR-030**: On hosts remo configures, the proxy binary and the web terminal
  program MUST each be downloaded at
  a pinned version, checked against a digest committed in remo's repository
  (not one fetched beside the download), and installed only on a match; a
  mismatch MUST fail the run with a message naming the expected and actual
  digests. The same play MUST be idempotent.
- **FR-031**: (Withdrawn by the 2026-12-05 amendment: there is no Zellij
  version to require; tmux is pinned by spec 033.)
- **FR-032**: On local hosts the proxy and the web terminal program are
  detected prerequisites, as tmux is (spec 033, OQ-3): `remo local check`
  reports them and `remo ide` refuses with an install hint when one is
  missing or older than the minimum version remo supports.
- **FR-033**: Everything new on the host MUST be rendered from the shared
  host-scripts tasks (`roles/user_setup/tasks/host_scripts.yml`), so remote
  and local hosts get the same scripts (spec 029), and MUST work with the
  host's bash 4 or later and BSD userland on macOS.

**Host types**

- **FR-040**: Nothing in this feature may depend on the provider type
  (principle II). The only difference between hosts is the transport: ssh
  forwarding to a socket for every remote host, a loopback port for a local
  host (`HostAccess`).

**Documentation**

- **FR-050**: `README.md`, `docs/local.md` and the per-provider docs MUST
  describe `remo ide`, the marker, what it exposes and what it does not, the
  keys the browser keeps, and how to stop and log out, in the same change as
  the code (principle VIII). `docs/web-session-interface.md` MUST point to it.

### Expected support by host type

| Remo host | Expected to work | Not tested yet |
| --- | --- | --- |
| Hetzner server, EC2 instance, host added over ssh (Linux) | Yes: door on a socket, ssh forwarding (**Inferred**) | ssh forwarding to a socket on any real host; EC2 through the Systems Manager proxy command |
| Incus or Proxmox container or virtual machine | Yes; spec 033 puts a read-only tool folder into dev containers, so nested Docker matters for that mount (**Inferred**) | everything on a real Incus or Proxmox host |
| Local Linux host | Yes, with a loopback door (OQ-2) (**Inferred**) | the loopback door |
| Local macOS host | Yes, with a loopback door (**Inferred**) | everything: no macOS run so far |
| Local host reached over ssh from another workstation (spec 030) | As a remote host (**Inferred**) | as above |
| Hosts whose container engine is rootless Podman | As spec 033 (**Inferred**) | not run |

### Key Entities

- **Front door**: one per remo host. Socket (remote) or loopback port (local),
  routes per enabled project, a cookie secret, a log of refusals.
- **Login link**: one per `remo ide` run; single use; expires in 120 seconds.
- **Door cookie**: one per browser per host; at most 30 days; revoked by
  `--logout`.
- **Web terminal program**: one per remo host; unix socket; runs the fixed
  viewer command per connection (OQ-6).

- **Enable marker**: `<project>/.remo-ide`; its presence enables the browser
  for that project.

## Success Criteria *(mandatory)*

These are checked by a person on real remo hosts, once on a virtual machine
type (Hetzner or EC2) and once on an Incus or Proxmox container, with a scratch
project named `ide-scratch` that has a dev container, never a project in daily
use.

### Measurable Outcomes

- **SC-001**: From `remo ide <host> -p ide-scratch`, the browser shows a shell
  inside the dev container, whose `hostname` is the container's.
- **SC-002**: With the container already running, the browser shows the
  session within 5 seconds of the command starting (the exploration opened
  the session in under 1 second without ssh).
- **SC-003**: The browser and an ssh client showing the same terminal show the
  same screen; text typed in either appears in both within 1 second.
- **SC-004**: A browser reload brings back the same session with its history,
  without a new login.
- **SC-005**: With the browser open on a remote host, the host's TCP listeners
  are the same as before; from a second machine neither the door, nor the web
  terminal program, nor a terminal can be reached; both sockets are mode 0600
  in a 0700 folder.
- **SC-006**: A used or 120-second-old login link is refused; a request
  without the cookie gets 401; a websocket from another origin is refused.
- **SC-007**: Every scenario of User Story 3 gives the same container state
  and the same exit message as the same steps without a browser, under spec
  033's rule.
- **SC-008**: Running `remo ide` a second time starts no new process on the
  host.
- **SC-009**: The door and the web terminal program together add no more than
  64 MB of memory on the host (the exploration measured about 22 MB for the
  door; the web terminal program is not measured yet).
- **SC-010**: `remo ide <host> --stop` leaves no door socket and no web
  terminal program, and every terminal and container is in the state it was
  before.
- **SC-011**: remo's reserved key (`Ctrl ]`, spec 033) and its follow-up keys
  reach the session from a browser tab; the keys the browser keeps are listed
  in the documentation.

## Validation Before Planning Commits

The exploration could not test these. The plan's first task runs them on real
hosts, with the scratch project, and records each result in `research.md`;
any failure goes back to the owner before implementation goes further. Spec
033's validation on a real host comes first; this list builds on it.

1. ssh forwarding from a workstation port to the door's socket on a real host
   (`ssh -N -L 127.0.0.1:<port>:<socket path> <host>`), including EC2 through
   its proxy command.
2. The chosen web terminal program (OQ-6) on a unix socket behind the door,
   under a path prefix, with routes limited to enabled projects, including
   its websocket paths, and with no way to pass a command or arguments from
   the browser.
3. (Withdrawn by the amendment: Zellij web sharing.)
4. A single-use, 120-second login link with the chosen proxy (decides OQ-3).
5. A browser connection runs spec 033's viewer path: the same terminal as ssh,
   the tab bar with two or more terminals, nothing ended when the tab closes.
6. Per-host loopback host names (`<host-id>.localhost`) for cookie isolation
   in Chrome, Firefox and Safari.
7. Which keys reach the session in a browser tab and in an installed web app
   window.
8. The same flow on an Incus or Proxmox container host, a local Linux host, a
   local macOS host, and a host using rootless Podman.

## Dependencies and Known Problems

- **Spec 033** (tmux sessions and terminals) must ship first; this spec builds
  on its viewer path, keys and stop rule.
- **A web terminal program** (OQ-6), pinned and digest-checked. ttyd was named
  and is not tested.
- *Withdrawn by the amendment:* Zellij 0.43 or later for the web client (0.44
  for a path prefix), and the following item, which no longer arise.
- *(Withdrawn, kept for the record)* **`--create-background` ignored
  `--default-shell`** once in Zellij 0.46.1 (**Tested, one try**); see also
  issue #307. Proposed handling: give project sessions their shell
  through a Zellij configuration remo owns rather than the command-line
  option. Setting `default_shell` globally on remote hosts is safe for
  sessions that are not projects, because `remo-session-shell` already hands
  over to the login shell when the session's name is not a project, when the
  project has no dev container, or inside a dev container (template lines 68
  to 85, **Read**); the same fallback already runs today for plain projects
  under the per-session option. Two cautions: a session the person creates by
  hand with a project's name would now start that project's dev container;
  and on local hosts remo must not change the person's own configuration, so
  there it passes a remo-owned configuration file only to the sessions and
  the web server it starts (validation item 5).
- **The proxy.** Caddy 2.11.9 was used and worked (**Tested**). remo would
  install it like deacon but stricter: a pinned version per architecture with
  its SHA-512 digests committed in remo's defaults, checked by the download
  task before install (FR-030). Smaller options, none tested: the
  distribution's nginx package (signed by the distribution, so no digest to
  maintain, but a different configuration on every distribution and a
  separate install on macOS); a purpose-built door shipped with remo's host
  scripts (smallest, but remo would then own security-critical code for
  cookies, headers and websockets). A static Caddy configuration cannot by
  itself make a login link single-use; that needs a reload after use or a
  small helper (validation item 4).
- **OpenSSH** forwarding to a unix socket (OpenSSH 6.7 and later, **Read**),
  allowed by the host's ssh server (default allowed).
- **remo-host protocol**: a new operation advertised in `remo-host
  capabilities` (additive; protocol version 1 unchanged).
- **The deprecated web console** stays as it is; this feature does not depend
  on it.

## Assumptions

- The person can already reach the host with `remo shell`; `remo ide` adds no
  new way to authenticate to the host.
- One remo user per host runs the sessions; the door serves that user only.
- The workstation's browser is a current Chrome, Firefox or Safari.
- The door and the web terminal program may keep running when no browser is
  attached; they are small (SC-009) and `--stop` ends them.
- Terminals of a dev-container project already run inside the dev container
  (spec 033); this feature adds no new way into the container.

## Later Steps (out of scope for this spec)

Each becomes its own spec after this one ships. What the exploration already
established is recorded here so it is not lost.

### Step 2: the editor beside the session

- **Shape**: code-server (4.146.0 was used, MIT licence, Open VSX extension
  marketplace) runs **inside** the project's dev container, so its language
  servers see the container's toolchain. It is not baked into the image: a
  host copy is mounted read-only into every opted-in container through
  deacon's host-wide configuration fragment (`~/.deacon/settings.json`
  `mergeConfig`, or `--merge-config`), and started with `deacon exec`. It
  listens on a unix socket in a per-project host folder that is mounted into
  the container, and the door routes `/p/<project>/code/` to it. All of this
  ran end to end (**Tested**). The remo session opens as an editor tab
  (the built-in Simple Browser on the session's door address), which also ran
  (**Tested**), and is why FR-017 allows framing from the door's own origin.
- **One kind of terminal (amended 2026-12-05, owner decision)**: the editor's
  own terminal panel IS the list of the session's terminals (spec 033). A
  small remo editor extension (about 80 lines, no build step; its mechanics
  **Tested** with zmx as the terminal keeper, to be repeated with tmux) does
  this:
  - on open, it shows one native terminal per live terminal, named by number
    (and name), each a viewer attached with `remo-term attach N` and tmux's
    status area off (the editor has its own status bar);
  - its "+" creates the next session terminal, which appears on the ssh tab
    bar too;
  - its trash icon ends that terminal **everywhere**, asking first when a
    program other than the shell is running in it (owner decision); closing
    the editor or the browser tab ends nothing;
  - a terminal ended elsewhere closes in the editor within about 2 seconds;
  - its terminals are transient (`isTransient`), so the editor's own terminal
    revival cannot multiply them (without this it ran away to 128 terminals in
    under a minute, **Tested**); `terminal.integrated.hideOnStartup:
    "whenEmpty"` prevents a stray new terminal on reload (**Tested**); on
    deactivation it ends its own viewers (**Tested**: stale viewers otherwise
    piled up).
  - Scroll-back in the editor is tmux's history, not the editor's native
    scroll-back (**Tested**); native scroll-back would need zmx (spec 033,
    OQ-1).
- **Stop rule**: the running editor is an exec session (**Tested**:
  `ExecIDs` went from 0 to 1). It needs code-server's idle timeout
  (`--idle-timeout-seconds`, present in 4.146, **Tested**) and a launcher that
  stops the whole process group (killing code-server's main process left its
  terminal host running as an orphan, **Tested**) and then runs spec 033's
  check (today's rule plus "no terminal exists").
- **Known bug**: in deacon 0.5.0, with the fragment applied through
  `settings.json`, `deacon exec --workspace-folder` reported that no running
  container was found; it worked with `--merge-config` or `--container-id`
  (**Tested**). deacon pull request #802 (merged after 0.5.0) may fix it
  (**Unverified**). deacon also wrote `~/.deacon/cache/audit.jsonl` even with
  `--user-data-folder` set (**Tested**).
- **Other findings**: code-server 4.146 opens an AI chat panel that takes
  keyboard focus (disable it in injected settings); about 1.2 GiB of memory
  per project with the editor open (**Tested**); the Claude Code extension
  exists on Open VSX but was not tried in code-server; a local macOS host needs
  a loopback port or an exec bridge, because Docker's file sharing there cannot
  carry a unix socket (**Inferred**).

### Step 3: `remo fork <project> [name]`, a new isolated dev container

- **Shape**: a git worktree created with `--relative-paths`, its own dev
  container (`deacon up --mount-git-worktree-common-dir`), and its own remo
  session `<project>@<name>`, listed in the project index so `remo shell -p`
  and the door see it. `remo fork --done` removes the container and the
  worktree. A new pane is still a shell in the same container; a fork is the
  separate, explicit action for parallel agents or throwaway experiments.
- **Established**: git inside the container worked only with relative-path
  worktrees plus `--mount-git-worktree-common-dir` (**Tested**); each fork's
  container came up in 0.7 to 2.3 seconds from a cached image (**Tested**);
  the session bookkeeping already keys on the project folder, so the stop
  rule works per fork (**Read**).
- **Rules**: share package caches (uv, pnpm, cargo) through the same deacon
  fragment; never clone `.venv` (virtual environments record absolute paths,
  **Inferred**); a fork publishes no fixed ports (two forks would collide),
  using deacon's automatic forwarding or none.

### What this supersedes

An earlier trial, kept on a branch outside this repository, ran code-server
inside the dev container with tmux terminals, a published loopback port and a
password per project. Its terminal was separate from the remo session, and
each project needed its own port and password. This feature and its later
steps replace that approach; it will not be merged.
