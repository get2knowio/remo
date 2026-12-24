# Feature Specification: tmux Sessions With Several Terminals

**Feature Branch**: `033-tmux-terminals`

**Created**: 2026-12-05

**Status**: Draft

**Input**: Owner decision of 2026-12-05: "let's make the switch to tmux globally". remo replaces Zellij with tmux everywhere it manages a project's session. A project still has one session, and `remo shell` from anywhere still lands in that same session with work still running. A session can now hold several terminals; however many were open are all still open and running when the person comes back, from any surface. Over ssh the terminals show as tabs (no bar with one terminal, a one-line tab bar with two or more); in the browser editor (a later spec) the editor's own terminal panel is the list of the session's terminals. The design must leave room for a future status bar at the bottom (git information and the like, as in VS Code's status bar), without building it now. Owner addition at approval (decision D159, 2026-12-05): "can we also add help text to our status row to show the key combo to detach? And if it's possible in tmux, can we also make that clickable?" So the status row exists from the start, with a clickable detach hint; only the richer project status stays future.

This spec is the foundation, and is usable on its own over ssh. Spec 032 is rewritten in the same change as the editor in the browser, built second, on top of this one; see [Relation to other specs](#relation-to-other-specs).

## Context

### What this feature is

Today a person reaches a project on a remo host with `remo shell <host> -p
<project>`, or by picking the project in the project menu. Either way they land
in the project's **remo session**: a Zellij session named after the project,
whose single pane runs a shell inside the project's dev container. Zellij is a
**terminal multiplexer**: a program that keeps terminal programs running on the
host when the person disconnects, and lets several clients attach to the same
screen. remo configures Zellij as a thin wrapper: one borderless pane, no tab
bar, and one key binding, `Ctrl d`, which detaches.

This feature does three things:

1. It replaces Zellij with **tmux**, another terminal multiplexer, everywhere
   remo uses one: on every kind of remo host, for projects with and without a
   dev container, and for `remo local`.
2. It lets a project's session hold **several terminals**, each a shell (or any
   program) that keeps running until someone ends it, whether or not anyone is
   looking at it.
3. It shows those terminals on each surface in that surface's own way: over
   ssh as tabs; in the browser editor (spec 032, built after this one) as
   the editor's own terminal panel.

For projects with a dev container, the terminals live **inside the dev
container**, so the dev container stays up while any terminal exists, and stops
(under the existing "last one out" rule) only when the last terminal has ended.

### Stated reading of "tmux globally" (for the owner to correct if wrong)

This spec reads the owner's "switch to tmux globally" as: **tmux replaces
Zellij everywhere in remo**, including

- projects without a dev container (their terminals run in tmux on the remo
  host),
- `remo local` on Linux and macOS (today it deliberately uses the person's own
  Zellij, spec 029), and
- every host type: Incus and Proxmox containers and virtual machines, Hetzner
  servers, AWS EC2 instances, hosts added over ssh, and the machine remo runs on.

After the switch remo installs, configures, starts and checks no Zellij
anywhere. How `remo local` obtains tmux was decided on 2026-12-06
([OQ-3](#open-questions-for-the-owner)): the person's own tmux on the host,
remo's pinned Linux build in dev containers.

### Terms used in this spec

- **Remo host**: any machine remo manages projects on: the machine remo runs on
  (`remo local`, Linux or macOS), a host added over ssh (`remo add`), an Incus
  or Proxmox container or virtual machine, a Hetzner server or an AWS EC2
  instance. This spec says "the remo host" and never assumes a particular kind.
- **Workstation**: the machine the person runs the `remo` command on.
- **Remo user**: the account on the remo host that owns the projects.
- **Dev container**: the container described by a project's
  `devcontainer.json`, started by remo's **devcontainer runtime** (deacon by
  default, or the reference devcontainer command-line tool on hosts that
  recorded it, spec 026).
- **Container engine**: Docker or Podman, the service that runs containers.
- **tmux server**: the background tmux process that owns the terminals. It
  listens on a **socket** (a file that clients connect to).
- **tmux client** (or **viewer**): a tmux process attached to a server that
  shows one of its terminals on a screen and sends keys to it. Detaching or
  killing a client ends nothing in the server.
- **Terminal**: one program (normally a shell) with its own screen, kept by the
  tmux server. In tmux's own words, a window. Each terminal has a number, and
  may have a name.
- **Session** (or **remo session**): the set of a project's terminals. One per
  project. "Attaching to the session" means opening a viewer on one of its
  terminals.
- **Surface**: a way of looking at the session: an ssh client (`remo shell`, the
  project menu), the browser editor (spec 032), the deprecated in-repo web
  console, the SSM connector. There is no separate plain browser terminal
  (OQ-2, decided).
- **Reserved key**: the one key combination that remo's tmux keeps for itself,
  instead of passing it to the program in the terminal.
- **Status row**: the one line remo's tmux shows at the bottom of every ssh
  view. It always carries the detach hint, and, with two or more terminals,
  the tabs.
- **Tabs** (or **tab bar**): the list of the session's terminals in the status
  row, shown when the session has two or more terminals.
- **Project status** (future, not built here): project information (git
  branch, changes and so on) added later to the same status row.
- **Stop rule**: the "last one out stops it" rule that `remo-session-shell`
  applies to a dev container remo started (pull request #303).
- **Exec session**: a process started inside a running container from outside
  it (`docker exec`, `deacon exec`). The container engine lists them.

### Evidence labels

The design rests on two design explorations run on 2026-12-03 and 2026-12-05 in
throwaway containers on a single arm64 Linux machine (Docker 29.10.1, tmux 3.8
built static with musl, Zellij 0.46.1, code-server 4.146.0, zmx 1.0.2, deacon
0.5.0, a headless Chromium). In them, `docker exec` stood in for `deacon exec`,
and a scratch multiplexer session stood in for the remo session. Claims carry one
of these labels:

- **Tested**: run in one of those explorations and the result observed.
- **Read**: taken from documentation, release notes or source code, not run.
  "Read in the code" means remo's own code on `main`, read for this spec.
- **Inferred**: reasoning only; not tested by anyone yet.

**Nothing in either exploration ran on a real remo host, over a real ssh
connection, through `deacon exec`, on x64, on macOS, with Podman, with nested
Docker inside Incus or Proxmox, or with Claude Code running in a terminal.**
That is why the build order starts with a validation on a real host
([Build order](#build-order)).

What the explorations showed that this spec relies on:

- tmux alone as the terminal keeper (the explorations' "A2" variant): several
  viewers on one terminal, the visible screen restored on attach, a native tab
  bar for ssh, and no reserved key when the prefix is set to none. **Tested.**
- In the browser editor, a terminal viewed through tmux has an **empty native
  scroll-back**, because tmux draws in the terminal's alternate screen; with
  the `smcup@` override the editor kept 61 of 500 new lines and nothing from
  before it attached. Scrolling there goes to tmux's own history instead.
  **Tested.** (zmx, a newer tool, gives native scroll-back; see OQ-1.)
- A static tmux 3.8 built with musl for arm64 is 1.7 MB and ran in a Debian dev
  container from a read-only mount; it found the image's terminal descriptions
  in the standard folders. **Tested.** The same recipe for x64: **Inferred.**
- Writing to that read-only mount from inside the container failed. **Tested.**
- **A multiplexer client on the host attached to a server inside the container
  lets the container run commands on the host**: with a tmux server inside the
  container on a socket in a mounted folder and a tmux client on the host,
  `tmux detach-client -E "<command>"` typed inside the container made the
  host's client run the command, as the host user. **Tested.** A container
  given the host's Zellij socket folder could also run a command on the host.
  **Tested.** A container given the engine's socket could list every container
  through the engine API; the step from there to root on the host was not run.
  **Read.**
- Keys: through tmux with its bindings cleared, `Ctrl b`, `Ctrl a`, `Ctrl d`,
  `Ctrl \`, `Ctrl Space`, `Ctrl z`, `Ctrl c`, `Alt x`, `Alt Left`, `F1` and a
  mouse click all reached a raw reader in the terminal. With `Ctrl ]` as tmux's
  leader key, pressing it twice delivered one `Ctrl ]`. **Tested.** Through the
  full ssh-like chain with Zellij in front, everything except `Ctrl d`
  arrived. **Tested.**
- Two viewers of different sizes on one terminal: the terminal's size follows
  **the viewer that typed last**; attaching alone does not resize it; with tmux
  the other viewer sees a clean crop with filler. **Tested.**
- Terminals kept running with no viewer and no exec session open: the engine
  reported `ExecIDs=0` while three busy terminals ran. Under today's stop rule,
  those inputs mean "stop", which would have killed all three. **Tested**
  (with zmx keeping the terminals; with tmux keeping them: **Inferred**, same
  mechanism).
- Killing a `docker exec -it` client does not end the process it started in the
  container; it stays as an exec session, so the exec count over-counts
  afterwards. **Tested.** With `deacon exec`: not tested.
- Containers without an init process leave zombie processes behind daemonizing
  tools; they are harmless, and `init: true` reaps them. **Tested.**
- A tmux tab view used about 5 MiB of memory. **Tested.**
- Editor findings that apply to any terminal keeper (restoring one native
  terminal per live terminal on open, "+" creating the next terminal, ending a
  terminal everywhere from the editor, avoiding a runaway of revived
  terminals): **Tested** with zmx; they are carried by the editor spec
  (spec 032).
- tmux manual (development version of 2026-12-04): up to five status lines
  (`status` 2 to 5) with one `status-format[N]` per line; one
  `status-position`, top or bottom; `#()` commands in the status line run in
  the background, tmux does not wait for them and shows their last output;
  `window-size latest`; grouped sessions (`new-session -t`) share windows but
  keep their own current window and options; `destroy-unattached`;
  `prefix None`; `send-prefix`; `extended-keys`, `set-clipboard`,
  `allow-passthrough`, `focus-events`; sockets under `TMUX_TMPDIR` or `/tmp`
  in a `tmux-<uid>` folder that must not be readable by others, or at a full
  path with `-S`; hooks `window-linked`, `window-unlinked`,
  `session-window-changed`, `window-created`, `window-closed`. **Read.** The
  manual does not say what happens when a tmux client and server of different
  versions meet, nor whether a pane border status line shows when a window has
  one pane. **Not found.**

### How remo works today, where this feature touches it (read in the code)

Everything below is **Read in the code** on `main` at commit 79e9f41. The
[inventory](#every-place-zellij-appears-in-remo-today-and-what-happens-to-it)
lists every Zellij reference and what this feature does with it.

- **Session creation.** `project-menu` (`launch_session`) and `project-launch`
  run `zellij attach --create <project> options --default-shell
  ~/.local/bin/remo-session-shell --default-cwd <project dir>`. `remo shell -p`
  reaches `project-launch` over ssh (`core/ssh.py`,
  `build_project_launch_remote_cmd`); `remo-host sessions attach` (the web
  console and the SSM connector) execs `project-launch` too. Exited sessions
  of the same name are deleted first; a failed attach is retried after
  deleting the session and its cache folder.
- **The session shell.** `remo-session-shell` is every pane's shell. Outside a
  project session (no `ZELLIJ_SESSION_NAME`), inside a dev container, for an
  unknown name, or for a project without a dev container, it hands over to the
  person's login shell. Otherwise it checks the container engine, rebuilds the
  container when its configuration hash changed or `.devcontainer-rebuild`
  exists, runs the runtime's `up`, then `exec`s a shell (or `--exec`'s
  command) inside the container, and applies the stop rule on exit.
- **The stop rule (pull request #303).** On exit the session shell stops the
  project's container only when all of these hold: remo started it (recorded
  id and start time match); no other live remo session shell for the project
  remains (`pid-N` files under `~/.local/state/remo/sessions/<host>-<hash>/`);
  the container has no open exec session (`.ExecIDs`); neither
  `<project>/.devcontainer-keep-running` nor `~/.local/state/remo/keep-running`
  exists; and the engine could be queried.
- **Keys.** The `zellij` role's `config.kdl` clears every default binding and
  binds only `Ctrl d` to detach, with a borderless single-pane layout and no
  tab or status bar. So over remo's ssh today **`Ctrl d` never reaches a
  shell, an editor or a program**: it always detaches. On a local host remo
  does not touch the person's Zellij configuration (spec 029), so their own
  bindings apply there (issue #298).
- **Installing Zellij.** `ansible/roles/zellij` installs the distribution
  package when it is at least `zellij_min_version` (0.40.0), otherwise the
  latest GitHub release (resolved through the `/releases/latest` redirect, with
  a pinned fallback, 0.44.3), downloaded **without a digest check** (issue
  #306). `live_session_guard.yml` defers a Zellij upgrade while sessions are
  live, because Zellij keeps sessions in a folder per version and an upgrade
  would hide them. The role is included by `tasks/configure_dev_tools.yml`
  under the `configure_zellij` switch, and `zellij` is one of the tool names
  of `--only` (`core/validation.py`, `ALL_TOOLS`).
- **Where sessions live.** Every host script sets `XDG_RUNTIME_DIR` to
  `/run/user/<uid>` on Linux when it is unset, so ssh logins and ssh commands
  see the same Zellij sessions; on macOS `remo_pin_session_dir` pins
  `ZELLIJ_SOCKET_DIR` to `~/.local/state/remo/zellij` (mode 0700).
- **Login hooks.** `.bashrc` starts `project-menu` for interactive ssh logins
  that are not already inside Zellij (`-z "$ZELLIJ"`), and a second block
  hands sessions created before `remo-session-shell` existed over to it
  (`ZELLIJ_SESSION_NAME`).
- **Reporting.** `remo-host capabilities` reports `"zellij": true|false`;
  `remo-host sessions list` and `sessions lookup` report a project's
  `zellij_state` (`active`, `exited`, `absent`), which `remo resume`
  (`core/resume.py`), the models (`ZellijState`, `RemoteCapability.zellij`)
  and the deprecated web console use. `remo-host projects delete` and
  `projects rebuild` kill the project's Zellij session.
- **`remo local`.** `remo local check` and `setup` detect Zellij as a required
  prerequisite and never install it (spec 029, FR-016); `remo local setup`
  warns on macOS about sessions started before the session folder was pinned.
- **Pass-through commands.** `remo shell -p X --exec CMD` runs CMD in the
  session's pane and returns its exit status through a per-launch status file;
  `--detach --exec` runs it in the background with no session at all.
- **Tests and CI.** `tests/ansible/test_zellij_live_session_guard.py`,
  `tests/unit/test_zellij_socket_dir.py`, `test_session_dir_pin.py`, and
  Zellij expectations in about thirty more test modules (36 files in all; corrected 2026-12-06); the
  `host-scripts-macos` CI job installs Zellij with Homebrew; the provider
  smoke tests print `zellij --version` and drive `--exec` through Zellij.

### Relation to other specs

- **Spec 032** is rewritten in the same pull request as **the editor in the
  browser**: the front door, the editor running inside the project's dev
  container, and the editor's own terminal panel as the list of this spec's
  terminals. Its former first step (a terminal page through Zellij's web
  client) no longer exists. Spec 032 had no plan and no code, so it is
  rewritten in place, with a revision note at its top. Build order: this spec
  first, usable on its own over ssh; spec 032 second; `remo fork` later.
- **Spec 029 (local host)** said remo never touches the person's Zellij
  configuration and never installs software on the local machine. This spec
  replaces the first statement (remo no longer uses Zellij), keeps the
  principle behind it (remo never edits the person's own multiplexer
  configuration) and **amends the second** (OQ-3, decided 2026-12-06): on a
  local machine remo still installs no system software and detects the
  host-side tmux, but it downloads its own pinned, digest-checked Linux tmux
  for dev containers into `~/.local/share/remo/` (FR-065). Spec 029's FR-016
  ("detect, never install") is amended to that extent; `docs/local.md` says so.
- **Spec 030 (local host reached over ssh)** is unchanged in shape: a local host
  reached from another workstation behaves as a remote host.
- **Pull request #303 (stop rule)** gains one condition (FR-040).

## Clarifications

### Session 2026-12-05

Settled by the owner (requirements, not questions):

- Switch to tmux globally (see the stated reading above).
- One project, one session; `remo shell` from anywhere lands in that same
  session with work still running. The project list stays a list of projects;
  a person moves between terminals after picking a project.
- A session can hold several terminals; however many were open are all still
  open and running when the person comes back, from any surface; each surface
  shows them natively (ssh: tabs; the browser editor: its own terminal panel).
- Over ssh: one status row at the bottom, always, carrying a hint of the
  detach key; with two or more terminals the tabs appear in that same row
  (decision D159, 2026-12-05, replacing the earlier "with one terminal
  nothing changes"). The detach hint and each tab are clickable where the
  pinned tmux supports it.
- **Detach key** (decided 2026-12-05): `Ctrl ]` then `d`; `Ctrl d` now reaches
  the program.
- **Release** (updated 2026-12-14): the installer, host trust, and both tmux
  slices ship together in the next stable release. Choose the version at
  promotion.
- **A terminal lives until someone ends it.** The dev container stays up while
  any terminal exists. Ending a terminal from any surface ends it everywhere,
  with a confirmation when something other than the shell is running in it (in
  the editor: its trash icon). Closing a browser tab, the editor or an ssh
  connection ends nothing.
- Leave room for richer project status (git information and the like) in the
  same row later, consistent across tabs.
- No separate plain browser view (OQ-2, decided); the browser view is the
  editor (spec 032).
- Security rules unchanged: no dev container is given a host multiplexer socket
  or the container engine's socket; the host never runs a multiplexer client
  against a socket the container controls; everything is reachable only
  through ssh or the front door's owner-only socket.

### Session 2026-12-06

**Owner decisions at confirmation** (requirements, not questions):

- **OQ-1 decided**: ship tmux alone now; the editor's terminal scrolls tmux's
  own history; zmx is decided later; terminal operations stay behind
  `remo-term` (FR-020).
- **OQ-3 decided**: as recommended. `remo local` uses tmux with remo's own
  configuration and socket; the host-side tmux there is the person's own,
  detected, never installed; the tmux inside dev containers is remo's pinned,
  digest-checked Linux build downloaded into `~/.local/share/remo/` (FR-065).
  This amends spec 029's "remo never installs anything locally" and closes
  issue #298.
- **Planning before the real-host validation**: the owner asked for planning
  to proceed now, with the real-host trial as the first build step, run by the
  owner. Build Order step 1 therefore gates the **merge** of the first
  feature pull request, not planning (amended in place below).
- **Delivery in slices** (plan, research R1): slice 0 the tmux build
  pipeline; slice 1 the switch on every host type (User Stories 1-5, 8-11);
  slice 2 User Stories 6 and 7 (`--new`, `--terminal`, counts in the menu
  and `remo projects list`). Until slice 2 the menu keeps its live mark, set
  from the terminal count. Both tmux slices must merge before the combined
  stable release (release sequencing updated 2026-12-14).

**Reconciliation (pipeline Step 1.5)**: not needed. The spec was drafted on
2026-12-05; no spec's `plan.md` landed after that date (the newest are 030
and 031, 2026-11-27). The code at `dfc8b0b` (the default branch on
2026-12-06) equals the code at `79e9f41` that the spec read; only `specs/032`
and `specs/033` changed between them.

**Corrections from the code sweep at `dfc8b0b`** (editorial; the requirements
keep their force):

- The corrupted-session retry exists only in `project-menu`, which also
  deletes every exited Zellij session each time the menu is built;
  `project-launch` has no retry.
- `--exec` today runs its command only when the session is **created**; an
  existing session is attached and the command never runs
  (`project-launch.sh.j2` comment at the `--exec` attach). For a project
  without a dev container `--exec` bypasses Zellij entirely. FR-072 is
  therefore a behaviour change, not a carry-over.
- The stop rule has one more condition than listed: the session lock must be
  taken within 60 seconds ("could not check for other remo sessions"); the
  state root can be overridden with `REMO_STATE_DIR`.
- Four scripts pin `XDG_RUNTIME_DIR` (project-launch, project-menu, remo-host
  per verb, devshell), guarded by the folder existing, not by Linux;
  `devshell` also calls `remo_pin_session_dir`.
- The `.bashrc` menu hook also requires `REMOTE_CONTAINERS` and `REMO_MENU`
  unset; since spec 030 a bare `remo shell` to a host with `menu_command=1`
  starts the menu as an explicit ssh command (`core/host_access.py`,
  `SSH_MENU_COMMAND`), a second entry point that tests no Zellij variable.
- `remo shell` reads only `~/.remo-version` and `host-info` before connecting
  (`core/ssh.probe_host_tools`), never `capabilities`, and only **offers** an
  upgrade; the one existing "host tools too old" refusal is in
  `providers/projects.py`. FR-082 is amended accordingly (Q3 below).
- Old CLIs **reject** an unknown `zellij_state` in `sessions lookup`
  (`core/remo_host_client.py`, `MalformedResponseError`) and skip unknown
  values in `sessions list`; `lookup` may also return `null`. FR-091's rule
  (only `active` and `absent` are produced) is required, not optional.
- The inventory misses: `docs/remo-web-speckit-input.md`, `docs/remo-web.html`,
  `docs/examples/orbstack-cloud-init.yaml`; the summary lines of eleven
  playbooks (incus, proxmox, ssh, hetzner and ec2 site/configure plays); a
  comment in `roles/deacon/tasks/main.yml`; `providers/local.py`'s
  `_PACKAGES` and `_tool_path_dirs`; the frontend's tests and generated
  types; `tests/integration/` and `tests/perf/`. Tests mentioning Zellij are
  36 files (32 Python modules beyond the two Zellij-only ones, plus a JSON
  fixture), not "about twenty".
- The devcontainer runtime is fixed when the scripts are rendered
  (`devcontainer_cli_bin`), not chosen at run time; no `--mount` or
  configuration fragment is passed today. deacon 0.5.0 has `--mount` and a
  repeatable `--merge-config`; its mount parser accepts `readonly`. The
  deacon fix for `exec` after configuration changes (deacon pull request
  #802) is merged but not in a release after 0.5.0.
- Besides Zellij, deacon's download has no digest check (issue #306) and the
  reference `@devcontainers/cli` is installed unpinned from npm.
- A `tmux-*` release in this repository could become GitHub's "latest"
  release, which `install.sh` reads for stable installs
  (`releases/latest/download/manifest.json`); Q5 below rules on it.

**Clarification questions** (auto-accepted; the owner was not available):

- Q: Where does remo keep its pinned tmux builds and the container tool
  folder on a host? → A: In the remo user's home on every host type, never
  in system folders: `~/.local/share/remo/tmux/<version>/` holds the build
  for the host's architecture (`bin/tmux`, `terminfo/`, `licenses/`);
  `~/.local/share/remo/container-tools/<version>/` holds what containers
  need (`tmux`, `terminfo/`, `tmux.conf`, `remo-term`). The whole
  `container-tools` folder can be mounted read-only at `/opt/remo` with
  Deacon, so a later version appears in an existing container without
  recreating it (FR-031, FR-063).
- Q: How does tmux reach a dev container that is already running without
  remo's mount (FR-032)? → A: The host streams the version folder as a tar
  archive into the runtime's `exec`, where the container's own `sh` and `tar`
  unpack it into `/tmp/remo-tools/<version>/` with read-only modes. The host
  only writes into the pipe and reads back only the exit status. If the image
  has no `tar`, remo says the container needs recreating to get the mount and
  asks first when the runtime supports a read-only mount. Validation item 2
  verified this option on Deacon. The pinned reference CLI requires `tar`
  in the image for this copy. User Story 5, scenarios 1 and 4, apply to
  the mount; a streamed copy is the container's own file, and nothing on the
  host runs or reads it.
- Q: How does `remo shell` tell a switched host from one whose switch is
  pending, without a new ssh round trip (FR-082)? → A: The existing
  pre-connect probe reads one more `host-info` key, `multiplexer=tmux` (or
  `zellij` while the switch is pending; absent on older hosts means Zellij).
  `remo-host capabilities` also advertises `"tmux": true` and the
  `terminals.*` operations for other clients.
- Q: Where is the per-user mouse setting kept (FR-123)? → A: A marker file
  on the host, `~/.config/remo/tmux-mouse-off`; when it exists, the host
  passes a fixed `--mouse off` argument to `remo-term`. No marker means mouse
  on.
- Q: How is remo's tmux build published without disturbing remo's own
  releases (FR-060)? → A: By a separate `tmux-build.yml` workflow, as a
  GitHub release tagged `tmux-<tmux version>-r<N>`, created with
  `make_latest=false` and never marked as a pre-release, so `install.sh`
  (which reads the latest release and filters `v*`/`rc-*` tags) and
  `remo self-update` never see it. Pull requests build it without
  publishing.

## Open Questions for the Owner

The spec is written with each recommendation in place, so it reads as a whole;
`/speckit-clarify` records the answers.

- **OQ-1 (decided 2026-12-06: ship tmux alone now; zmx decided later): Native
  scroll-back in the editor, later.** The owner accepted the recommendation:
  tmux alone ships now, and the editor's terminal scrolls tmux's own history.
  zmx is decided later, after the editor has been used for a while; every
  terminal operation stays behind `remo-term` (FR-020) so zmx can be added per
  terminal without changing any surface. The original question follows. With tmux alone, the
  editor's terminal has no native scroll-back: the mouse wheel scrolls tmux's
  own history instead (**Tested**). zmx 1.0.2 (one small daemon per terminal)
  gave full native scroll-back in the editor, up to 10,000 lines (**Tested**),
  but it is young (one main maintainer), an upgrade that changes its protocol
  ends running terminals (**Read**), and it showed an attach race that drops
  one line in the attaching viewer (**Tested**). *Recommendation:* ship tmux
  alone now; keep the terminal operations behind one remo-owned command
  (FR-020) so zmx can later be put under tmux, per terminal, without changing
  any surface; decide after the editor has been used for a while.
- **OQ-2 (decided 2026-12-05): no separate plain browser view.** The owner:
  the editor with its side bars hidden and its terminal panel maximised gives
  essentially the same thing. Rule for the future: a plain view is added only
  if a component remo already ships provides it at no extra cost (with Zellij
  that was its built-in web client; tmux has none). Spec 032 describes the
  terminal-only use of the editor.
- **OQ-3 (decided 2026-12-06: yes, as recommended): What `remo local` does.**
  The owner accepted the recommendation below in full: `remo local` uses tmux
  like every other host, with remo's own configuration file and a remo-only
  socket; the host-side tmux on a local machine is the person's own, detected
  and never installed; the tmux inside dev containers is remo's pinned,
  digest-checked Linux build, downloaded into `~/.local/share/remo/`. This
  **amends spec 029's "remo never installs anything locally"**: remo still
  installs no system software and edits no file of the person's, but it now
  downloads its own verified files into its own folder in the person's home
  (FR-065). It also closes issue #298. The original question follows. Today it
  uses the person's own Zellij, on purpose (spec 029). *Recommendation:* `remo local` uses tmux like every other
  host, with remo's own configuration file and a remo-only socket, so the
  person's own tmux server and `~/.tmux.conf` are never read or changed, and a
  local session looks and behaves exactly like a remote one (this also closes
  issue #298). The host-side tmux on a local machine is the person's own,
  detected and never installed (as Zellij is today), at the minimum version of
  FR-062. The tmux that runs **inside dev containers** must be a Linux build
  remo provides (FR-061), because the person's macOS tmux cannot run in a
  Linux container; remo would download its own pinned, digest-checked build
  into `~/.local/share/remo/`. That is remo's own file in the person's home,
  not system software, but spec 029 said remo never installs anything locally,
  so the owner should confirm.
- **OQ-4 (decided 2026-12-05): the detach key.** `Ctrl ]` then `d`. `Ctrl d`
  now reaches programs (end of input in shells, Python, `cat`; scrolling in
  vim and less), which today never receive it. The habit of pressing `Ctrl d`
  to detach will now end the shell, and so the terminal; the status row's
  detach hint (FR-120) and the release notes (FR-016) are how people find the
  new key.
- **OQ-5 (updated 2026-12-14): the release.** The next stable release
  combines the installer, host trust, and both tmux slices. Release PR
  #256 stays open through the merges of #315 and #321. Choose the version
  and approve publication after release-please refreshes the proposal.

## User Scenarios & Testing *(mandatory)*

Every scenario is run by a person on a real remo host with a scratch project
named `term-scratch` (one with a dev container and, where stated, one without,
`term-plain`), never a project in daily use.

### User Story 1 - Several terminals, all still running when you come back (Priority: P1)

A person working on a project starts Claude Code in one terminal, a test
watcher in a second and a development server in a third. They close the laptop.
Later, from another workstation, they run `remo shell <host> -p term-scratch`
and find all three terminals still there, still running, with their screens.

**Why this priority**: it is the owner's core promise for this change: however
many terminals were open are all still open and running when the person comes
back, from any surface.

**Independent Test**: open three terminals, start a loop that prints a counter
in each, drop the connection (close the terminal window, not a detach), wait
two minutes, reconnect from a second workstation; all three counters are still
running and have advanced.

**Acceptance Scenarios**:

1. **Given** the project's session has three terminals each running a counter,
   **When** the ssh connection is dropped and the person reconnects with `remo
   shell <host> -p term-scratch` from another workstation, **Then** the session
   shows the same three terminals, numbered as before, and each counter has
   advanced during the time nobody was attached.
2. **Given** the same, **When** the person detaches with the detach key instead,
   **Then** the result is the same.
3. **Given** the same, **When** the person picks the project in the project
   menu instead of using `-p`, **Then** they land in the same session, not a new
   one.
4. **Given** the person is attached from two workstations at once, **When** they
   type in terminal 2 on one, **Then** the other, showing terminal 2, shows the
   typing within one second.
5. **Given** no terminal exists for the project, **When** the person runs `remo
   shell <host> -p term-scratch`, **Then** remo creates terminal 1 and attaches
   to it, exactly as a session is created today.
6. **Given** the dev container of a project with terminals was stopped by
   someone else (for example `docker stop`), **When** the person runs `remo
   shell -p`, **Then** remo says the terminals were lost with the container,
   starts the container and creates terminal 1; it never shows an empty or
   broken session silently.

---

### User Story 2 - With one terminal: the shell plus one row showing how to detach (Priority: P1)

A person who never opens a second terminal sees their shell and, below it, one
status row with a short hint of the detach key ("detach: Ctrl-] d"). This is
one row more than today. It is there because the detach key is new
(`Ctrl ]` then `d`, where today it is `Ctrl d`) and people need to find it
without reading release notes. Every key reaches the program, except the one
reserved key.

**Why this priority**: most sessions have one terminal, and the detach key is
the change every person meets first.

**Independent Test**: attach to a session with one terminal; the window shows
the shell and one row at the bottom with the detach hint, and no border; press
the keys of User Story 2, scenario 2 into a raw key reader
(`stty raw -echo; od -c`) and check each one arrives; click the hint.

**Acceptance Scenarios**:

1. **Given** a session with one terminal, **When** the person attaches over ssh,
   **Then** the window shows the terminal and exactly one row at the bottom
   carrying the detach hint; no tabs, no pane border.
2. **Given** that terminal runs a raw key reader, **When** the person presses
   `Ctrl d`, `Ctrl b`, `Ctrl a`, `Ctrl \`, `Ctrl Space`, `Ctrl z`, `Ctrl c`,
   `Alt x`, `Alt Left`, `F1` and clicks the mouse in a program that asked for
   mouse reports, **Then** each one arrives unchanged.
3. **Given** the same, **When** the person presses `Ctrl ]` twice, **Then** the
   program receives one `Ctrl ]`.
4. **Given** the person presses `Ctrl ]` then `d`, **Then** they are detached:
   back at the project menu if they came from it, otherwise back on the
   workstation, and the terminal keeps running.
5. **Given** a shell in the terminal, **When** the person presses `Ctrl d` at an
      empty prompt, **Then** the shell ends and the terminal ends with it (today
   this detaches instead; decided 2026-12-05).
6. **Given** the mouse setting is on (the default, FR-123), **When** the person
   clicks (or, in a phone's ssh app, taps) the detach hint, **Then** they are
   detached exactly as with `Ctrl ]` then `d`.
7. **Given** the mouse setting is turned off, **Then** clicking the hint does
   nothing, the hint is still shown, and mouse selection works as in a plain
   terminal.

---

### User Story 3 - Tabs when there are two or more terminals (Priority: P1)

Over ssh, a person opens a second terminal with a key, sees the tabs appear in
the status row, moves between terminals by number, in turn or by clicking a
tab, and sees the tabs disappear when they are back to one.

**Why this priority**: it is how ssh shows several terminals, as the owner
decided.

**Independent Test**: on a one-terminal session, press `Ctrl ]` then `c`; the
status row shows `1 2` beside the detach hint; switch with `Ctrl ]` then `1`;
click tab 2; end terminal 2; the tabs disappear and the hint stays.

**Acceptance Scenarios**:

1. **Given** one terminal, **When** the person presses `Ctrl ]` then `c`,
   **Then** terminal 2 opens in the same project (inside the same dev container
      when there is one) and the tabs appear in the status row, listing both
   terminals with the current one marked; the row is still one line.
2. **Given** two or more terminals, **When** the person presses `Ctrl ]` then a
   digit, or `Ctrl ]` then `n` or `p`, **Then** the view switches to that
   terminal, or to the next or previous one.
3. **Given** the mouse setting is on (the default), **When** the person clicks
   (or taps) a tab, **Then** the view switches to that terminal.
4. **Given** two terminals, **When** one of them ends (its shell exits, or it
      is ended from another surface), **Then** the tabs disappear from the row
   within two seconds and the row shows the detach hint alone.
5. **Given** terminals 1, 2 and 3, **When** terminal 2 ends, **Then** terminals
   1 and 3 keep their numbers (numbers are never shifted while a terminal
   lives), and the next new terminal takes number 2.
6. **Given** a terminal was named with `Ctrl ]` then `,`, **Then** its tab
   shows its number and name, on every ssh viewer.
7. **Given** a narrow viewer, **Then** the row stays one line: first the hint
   shortens to the key alone (`C-] d`), then tabs show numbers only, and only
   then are tabs truncated (FR-121).
8. **Given** the person presses `Ctrl ]` then `?`, **Then** a short list of
   remo's keys is shown, and any key returns to the terminal.

---

### User Story 4 - The dev container stays up while any terminal exists (Priority: P1)

The person relies on two things: a terminal they left running keeps running,
which needs its container; and a container remo started is stopped once nobody
needs it, which today is the "last one out" rule of pull request #303.

**Why this priority**: the owner settled that a terminal lives until someone
ends it and that the container stays up while any terminal exists; the
explorations showed that today's rule, unchanged, would kill unattended
terminals.

**Independent Test**: the scenarios below, on a real host, recording the
container's state and the exit message.

**Acceptance Scenarios**:

1. **Given** a container remo started and two terminals, **When** every viewer
   detaches or disconnects, **Then** the container keeps running and both
   terminals keep running, for as long as they are not ended (checked after one
   hour).
2. **Given** two terminals, **When** the person ends one with `exit`, **Then**
   the view moves to the other terminal and the container keeps running.
3. **Given** one terminal left, attached over ssh, **When** the person types
   `exit`, **Then** the terminal ends, the session ends, and the container
   stops exactly when today's rule would stop it (remo started it, no keep-
   running marker, no other client's exec session, the engine answered), with
   today's message; otherwise it is left running with today's message saying
   why.
4. **Given** either keep-running marker exists, **When** the last terminal
   ends, **Then** the container is left running and the exit says why.
5. **Given** the last terminal ends while nobody is attached (for example its
   command finished, or it was ended from another surface), **Then** the
   container is left running until the next remo action on that project checks
   the rule (FR-043); it is never stopped while a terminal exists.
6. **Given** the check that asks the container whether any terminal exists
   fails, times out or answers anything but "none", **Then** the container is
   left running (the safe direction).
7. **Given** the container's configuration changed (or `.devcontainer-rebuild`
   exists) while terminals exist, **When** the person attaches, **Then** remo
   does not rebuild; it attaches to the running container and prints one line
   saying a rebuild is pending and how many terminals it would end.

---

### User Story 5 - Nothing new crosses the container boundary or the network (Priority: P1)

The person needs to know that moving the terminals into the dev container has
not given the container a way onto the host, and has not opened anything to the
network.

**Why this priority**: a multiplexer is a shell. The explorations showed that a
host client attached to a container's multiplexer gives the container the host.

**Independent Test**: with a session of three terminals open, inspect the
container's mounts, environment and sockets; list the host's listeners and
processes; then run the hostile steps below from inside the container.

**Acceptance Scenarios**:

1. **Given** a dev-container project's session is open, **When** the
   container's mounts are inspected, **Then** the only thing remo added is a
   read-only folder holding tmux, its terminal descriptions and remo's helper
   (FR-031), or, for a container that was already running without it, the
   same files unpacked by the container into its own `/tmp/remo-tools/`
   (FR-032); no host multiplexer socket folder and no engine socket were added
   by remo.
2. **Given** the same, **When** the host's processes are listed, **Then** no
   tmux client runs on the host for that project; the host runs only the
   devcontainer runtime's `exec` with fixed arguments.
3. **Given** a process inside the container runs `tmux detach-client -E
   "<command>"`, or any other tmux command that makes a client run something,
   against remo's tmux, **Then** the command runs inside the container, never
   on the host.
4. **Given** a process inside the container writes into the mounted folder,
   **Then** the write fails. (A streamed copy under the container's `/tmp`
   is the container's own file; the host never runs or reads it.)
5. **Given** a process inside the container prints anything as the answer to
   remo's terminal queries (a count, a list), **Then** the host accepts only
   digits and names matching FR-033, and ignores the rest.
6. **Given** the session is open, **When** the host's listening sockets are
   listed, **Then** nothing new listens on any TCP port.

---

### User Story 6 - Open a new terminal, or a given one, from the command line (Priority: P2)

From the workstation, a person opens a new terminal in a project's session
without touching the existing ones, or goes straight to a terminal by number or
name.

**Why this priority**: it is how scripts and the person's terminal tabs reach a
particular terminal, and how a second workstation tab gets its own terminal.

**Independent Test**: with terminal 1 busy, run `remo shell <host> -p
term-scratch --new`; a new terminal 2 opens and terminal 1 is untouched; then
`remo shell <host> -p term-scratch --terminal 1` attaches to terminal 1.

**Acceptance Scenarios**:

1. **Given** a session with terminals 1 and 2, **When** the person runs `remo
   shell <host> -p term-scratch --new`, **Then** terminal 3 is created and shown,
   and terminals 1 and 2 are unchanged.
2. **Given** the same, **When** the person runs `remo shell <host> -p
   term-scratch --terminal 2` (or the terminal's name), **Then** the view opens
   on terminal 2.
3. **Given** a number or name that does not exist, **When** `--terminal` is
   used, **Then** remo says so, lists the existing terminals, and changes
   nothing.
4. **Given** `remo shell <host> -p term-scratch --exec "make test"`, **Then**
   the command runs in a new terminal of the session (inside the dev container
   when there is one), the person sees it, and `remo` exits with the command's
   exit status when it ends; the terminal ends with the command; the other
   terminals are untouched.
5. **Given** `--detach --exec CMD`, **Then** the behaviour is today's: the
   command runs in the background with its output in the project's log file,
   and no terminal is created.
6. **Given** a host whose scripts are older than this feature, **When** `--new`
   or `--terminal` is used, **Then** remo stops before connecting and names the
   exact upgrade command, as it does for other too-old hosts.

---

### User Story 7 - See which projects have terminals open (Priority: P2)

Because a forgotten terminal now keeps its container running, a person needs to
see, without attaching, which projects have terminals open and how many.

**Why this priority**: the owner settled that terminals live until ended; the
cost of that is containers left running by terminals nobody remembers.

**Independent Test**: open terminals in one project and none in another; check
the project menu, `remo projects list <host>` and `remo-host sessions list
--json` on the host.

**Acceptance Scenarios**:

1. **Given** `term-scratch` has three terminals and `term-plain` none, **When**
   the person opens the project menu, **Then** `term-scratch`'s line shows that
   it has three terminals open, and `term-plain`'s shows none, in the place
   where today's "active session" mark is shown.
2. **Given** the same, **When** the person runs `remo projects list <host>`,
   **Then** the output has a column with each project's open terminal count.
3. **Given** the same, **When** `remo-host sessions list --json` runs on the
   host, **Then** each project entry carries its terminal count, and the
   existing `zellij_state` field still says `active` for `term-scratch` and
   `absent` for `term-plain` (FR-091).
4. **Given** a project whose dev container is stopped, **Then** its count is 0
   without starting the container.
5. **Given** the count for one project cannot be read in time (FR-073),
   **Then** that project shows "unknown", never 0, and the rest of the list is
   unaffected.

---

### User Story 8 - Upgrade a host from Zellij to tmux (Priority: P1)

A person upgrades remo and runs the host upgrade. Their running work must not
vanish, and they must be told what changed.

**Why this priority**: it is a breaking change on hosts that have live work.

**Independent Test**: on a host with remo's previous release and a live Zellij
session in `term-scratch`, upgrade the CLI and run the host upgrade; then end
the session and run it again.

**Acceptance Scenarios**:

1. **Given** a host with a live Zellij session, **When** the host upgrade runs,
   **Then** it does not switch that host: it names the live sessions, says how
   to end them (`zellij kill-session <name>` after saving work, or `exit` in
   each), and leaves every host script, the Zellij binary and its
   configuration as they were; the rest of the upgrade (other tools) proceeds.
2. **Given** the switch was deferred on a host, **When** the person runs `remo
   shell` with the new remo, **Then** it connects as before (the host still
   uses Zellij) and the pre-connect check says the host's switch is pending and
   why; `--new` and `--terminal` are refused with that message.
3. **Given** no live Zellij session, **When** the host upgrade runs, **Then** it
   installs tmux (FR-060), renders the new host scripts and configuration,
   removes remo's Zellij configuration files when they are remo's unchanged
   templates, updates the `.bashrc` login hooks, leaves the Zellij binary in
   place with a note that remo no longer uses it, and reports the switch.
4. **Given** the switch is done, **When** the same upgrade runs again, **Then**
   it changes nothing (constitution principle VII).
5. **Given** a project's dev container was created before the switch, **When**
   the person first attaches after it, **Then** remo brings tmux into that
   container without recreating it if it can (FR-032); if it must recreate it,
   it says so, asks first in a terminal, and never recreates a running
   container without consent.
6. **Given** a person attaches for the first time after the switch, **Then**
   the status row shows the detach hint (FR-120), and the release notes say
   that detach is now `Ctrl ]` then `d` and that `Ctrl d` now reaches the
   program (FR-016).

---

### User Story 9 - Projects without a dev container, and local hosts (Priority: P2)

A project without a dev container, and a project on `remo local`, behave the
same way: several terminals, tabs, the same keys, the same detach.

**Why this priority**: "globally" includes them (see the stated reading).

**Independent Test**: repeat User Stories 1 to 3 on `term-plain` on a remote
host, and on `term-scratch` and `term-plain` with `remo local` on Linux and on
macOS.

**Acceptance Scenarios**:

1. **Given** `term-plain` (no dev container), **When** the person opens three
   terminals and reconnects, **Then** all three are still running, in the
   project folder on the host.
2. **Given** a local host, **When** the person uses `remo shell local -p
   term-scratch` at the desk and then from another workstation over ssh (spec
   030), **Then** both land in the same session.
3. **Given** the person's own tmux server is running on the local host with
   their own `~/.tmux.conf`, **When** remo sessions are created and used,
   **Then** the person's server and configuration are untouched and their
   `tmux ls` does not list remo's sessions.
4. **Given** the person runs their own `tmux` inside a remo terminal, **Then**
   it starts without tmux's nesting warning, and every key reaches it except
   `Ctrl ]`.
5. **Given** the person runs `remo shell` for a project from inside one of that
   same project's terminals, **Then** remo refuses with a message instead of
   nesting the session inside itself.

---

### User Story 10 - Two screens of different sizes on one terminal (Priority: P3)

A person watches a long Claude Code run on a phone and later types on a laptop.

**Why this priority**: it happens daily, but the behaviour comes from tmux and
needs only to be stated and checked.

**Independent Test**: attach to one terminal from a wide and a narrow viewer;
run `htop`; type in each in turn; check `stty size` inside.

**Acceptance Scenarios**:

1. **Given** two viewers of different sizes on one terminal, **When** a person
   types in one, **Then** the program takes that viewer's size (the size
   follows whoever typed last), and the other viewer shows a cropped picture
   with filler, never a garbled one.
2. **Given** a viewer attaches without typing, **Then** the terminal's size does
   not change.
   *(Amended 2026-12-06, slice 1 review, for the owner to confirm in #311:
   with `window-size latest`, tmux 3.4 and 3.8 both give the window to a
   viewer that attaches, even without typing: attaching counts as its latest
   activity (**Tested** on private sockets with pseudo-terminals of fixed
   size). Scenario 1 holds once anyone types. This scenario stands as written
   only if the owner wants a different size rule.)*

---

### User Story 11 - End a terminal on purpose (Priority: P3)

A person ends a terminal they no longer need from the ssh view, with a
confirmation when a program is still running in it.

**Why this priority**: terminals no longer end by themselves when a viewer goes
away, so ending one must be easy and safe.

**Independent Test**: with `htop` running in terminal 2, press `Ctrl ]` then `x`
in terminal 2; confirm; check that every surface drops terminal 2.

**Acceptance Scenarios**:

1. **Given** terminal 2 is at an idle shell prompt, **When** the person presses
   `Ctrl ]` then `x`, **Then** terminal 2 ends at once, on every surface.
2. **Given** terminal 2 is running `htop`, **When** the person presses `Ctrl ]`
   then `x`, **Then** remo asks "End terminal 2 (htop) everywhere?" and ends it
   only on "yes".
3. **Given** two viewers on terminal 2, **When** it is ended from one, **Then**
   the other moves to another terminal, or detaches when it was the last.

---

### Edge Cases

- **A host-side tmux server disappears** (killed, out of memory, host reboot):
  the terminals are gone. remo says so at the next attach and starts a fresh
  terminal 1; it never pretends they still exist. A host reboot also ends dev
  containers' terminals unless the engine restarts the container, in which
  case the tmux server inside is gone too.
- **tmux upgraded while servers run.** A tmux client of one version may not be
  able to talk to a server of another (the manual is silent, **Not found**).
  remo keeps each installed tmux version in its own folder and always attaches
  with the version that started the server (FR-063), so an upgrade never hides
  running terminals, unlike Zellij's per-version folders today.
- **The container's own tmux.** A project may install and use tmux inside its
  dev container. remo's tmux uses its own socket and its own configuration file,
  never the default socket or `~/.tmux.conf`, so the two never meet (FR-024).
- **Images without terminal descriptions.** Some minimal images have no
  terminfo database; remo's mounted folder carries a small set (FR-031).
- **Containers without an init process** collect zombie processes from tmux's
  daemon start; harmless (**Tested**); remo's documentation suggests `init:
  true`.
- **Ghost viewers.** When an ssh connection drops, the runtime's `exec` client
  on the host may die while the tmux client it started inside the container
  stays attached (**Tested** for `docker exec`, not for `deacon exec`). Such a
  viewer never types, so it never sets the size, but it holds an exec session
  open (which keeps the container up, the safe direction) and shows in the
  viewer list. remo's viewers end themselves when their terminal input closes
  (FR-026); validation item 7 checks whether that is enough.
- **Socket path length.** Unix socket paths are limited to about 104 bytes on
  macOS and 108 on Linux. A long home folder can exceed it; remo checks and
  falls back to a short path under `/tmp` in a 0700 folder it owns, and says so
  (FR-025).
- **`/tmp` cleaners.** A cleaner that removes old files under `/tmp` can remove
  a tmux socket and make a live server unreachable (**Inferred**). Host-side
  sockets live under the remo user's home (FR-025); inside containers `/tmp` is
  the container's own and cleaners rarely run there.
- **Browsers keep some keys** (`Ctrl W`, `Ctrl T`, `Ctrl N` in a normal browser
  tab, **Inferred**). Whether `Ctrl ]` reaches a terminal in a browser was not
    tried. Spec 032 lists the keys the editor and the browser keep, once
  validated.
- **The project menu over ssh from inside a remo terminal** (nested remo): see
  User Story 9, scenario 5.
- **A project renamed or removed from the index while terminals run.** Its
  terminals keep running; `remo-host projects delete` ends them (FR-092) after
  the existing confirmation, which names the open terminal count.
- **Podman.** `deacon exec` against Podman and the exec count (`ExecIDs`) were
  not tried; pull request #303 already notes a Podman exec limitation. The
  terminal check (FR-040) does not depend on the exec count.
- **Many terminals.** A cap of 32 terminals per session (the explorations
  used one against runaways, **Tested**) stops a script or an editor from
  opening terminals without end; creation beyond it fails with a message.

## Requirements *(mandatory)*

### Functional Requirements

**Sessions and terminals**

- **FR-001**: Each project MUST have at most one remo session. Every entry point
  (`remo shell`, `remo shell -p`, the project menu, `remo resume`, `remo-host
  sessions attach` for the web console and the SSM connector, and the browser
  editor of spec 032) MUST reach that same session.
- **FR-002**: A session MUST be able to hold several terminals, up to 32. A
  terminal MUST keep running when no viewer is attached, and MUST end only when
  its program exits or someone ends it (FR-050). Detaching, closing a browser
  tab, closing the editor and dropping an ssh connection MUST end no terminal.
- **FR-003**: When the person attaches to a session that has no terminal, remo
  MUST create terminal 1, as a session is created today.
- **FR-004**: Terminals MUST be numbered from 1. A terminal's number MUST NOT
  change while it lives; a new terminal MUST take the lowest free number. A
  terminal MAY have a name, set from any surface and shown on every surface.
- **FR-005**: For a project with a dev container, every terminal's program MUST
  run inside the dev container, as the container's user, in the project's
  workspace folder, with `REMO_INSTANCE`, `REMO_PROJECT` and a new
  `REMO_TERMINAL` (its number) in its environment, as today's session shell
  sets the first two.
- **FR-006**: For a project without a dev container, every terminal's program
  MUST be the remo user's login shell on the host, in the project folder, with
  the same variables.
- **FR-007**: A terminal's environment MUST NOT carry `TMUX` or `TMUX_PANE`, so
  programs and a person's own tmux inside it behave as they do today (User
  Story 9, scenario 4). remo MUST still detect a nested `remo shell` for the
  same project and refuse it (User Story 9, scenario 5).

**Keys**

- **FR-010**: Exactly one key combination MUST be reserved: `Ctrl ]`. Every other
  key, key combination and mouse event MUST pass through unchanged to the
  program in the terminal, including `Ctrl d`, `Ctrl b`, `Ctrl a`, `Ctrl \`,
  `Ctrl Space`, `Ctrl z`, `Ctrl c`, `Alt` combinations and function keys.
  *Why `Ctrl ]`:* few programs use it (bash binds it to a little-used
  character search; vim uses it to follow a tag, and `Ctrl ]` twice still
  sends it, FR-011); it is not a default key of tmux, screen or Zellij, so a
  person's own multiplexer inside a terminal keeps its keys; whether Claude
  Code uses it is checked in validation item 3; it passed through the
  explorations' ssh-like chain, where it was the leader key (**Tested**; in a
  browser it was not tried); and it is the traditional escape key of telnet,
  so it is a known "talk to the wrapper" key. `Ctrl b` and `Ctrl a` are the defaults of tmux and screen and would
  collide with a person's own multiplexer inside the container; `Ctrl d` is
  end of input and today's main loss.
- **FR-011**: `Ctrl ]` followed by `Ctrl ]` MUST send one `Ctrl ]` to the program.
- **FR-012**: After `Ctrl ]`, these keys MUST be bound, and no others: `d`
  detach; `c` new terminal; `n` and `p` next and previous terminal; `1` to `9`
  go to that terminal; `x` end this terminal (FR-050); `,` name this terminal;
  `[` scroll back through this terminal's history (tmux's copy mode, leaving
  with `q` or `Esc`); `?` show these keys; `Ctrl ]` as in FR-011. Any other key
  after `Ctrl ]` MUST do nothing and MUST NOT reach the program.
- **FR-013**: With a single terminal, an ssh viewer MUST show the terminal and
  one status row (FR-120), and nothing else: no tabs, no border. This replaces
  the earlier "with one terminal nothing changes from today" (decision D159).
- **FR-014**: tmux's delay after `Esc` MUST be short enough that `Esc` in vim and
  `Alt` combinations behave as without a multiplexer (10 milliseconds or less).
- **FR-015**: remo's tmux MUST pass through what modern terminal programs need,
  each confirmed by validation item 4: true colour, focus events, extended keys
  (so `Shift Enter` and similar reach Claude Code), clipboard writes by the
  program (OSC 52, `set-clipboard`), and bracketed paste. Passthrough of other
  escape sequences (`allow-passthrough`) MUST stay off unless validation shows
  a program the owner uses needs it.
- **FR-016**: The combined release notes MUST say that detach is now `Ctrl ]` then
  `d`, that `Ctrl d` now reaches the program (so pressing it at a prompt ends
  the terminal), and that the status row shows the detach key.

**Tabs**

- **FR-017**: With two or more terminals, the tabs MUST appear in the status row
  (FR-120), in the same single row as the detach hint, not in a second row;
  they MUST appear and disappear within two seconds of a terminal being
  created or ended on any surface.
- **FR-018**: The tabs MUST list every terminal by number (and name, when set)
  and mark the one shown.
- **FR-019**: Each viewer MUST choose its own shown terminal: two ssh viewers
  can show different terminals of one session at the same time.

**The status row and the mouse**

- **FR-120**: Every ssh viewer (and the deprecated web console, which uses the
  same path) MUST show exactly one status row, at the bottom edge, whatever
  the number of terminals. It MUST carry a short hint of the detach key
  ("detach: Ctrl-] d", at the right end of the row). Editor viewers (spec 032)
  MUST hide the row entirely: the editor has its own status bar and its own
  model, in which closing the tab ends nothing.
- **FR-121**: The row MUST stay one line at every width. When space runs out,
  in this order: the hint shortens to the key alone (`C-] d`); tab names are
  dropped, leaving numbers; tabs are truncated around the shown one (with a
  marker that more exist). The hint's key MUST remain visible down to 20
  columns.
- **FR-122**: Where the pinned tmux supports it (3.4 or later, FR-062), the
  detach hint MUST be clickable and detach the viewer, and each tab MUST be
  clickable and show that terminal. The mechanism is tmux's own: the hint is
  marked as a user range in the status format and the tabs as window ranges,
  and a mouse binding on the status line acts on the clicked range
  (`mouse_status_range`) (**Read**: tmux manual, STYLES and MOUSE SUPPORT;
  CHANGES 3.3a to 3.4; the exact binding is **Inferred** until validation item
  9). A click anywhere else on the row MUST do nothing.
- **FR-123**: Clicks need tmux's mouse support on. remo MUST turn it on by
  default, and MUST offer a single setting, per remo user on a host, to turn it
  off: the marker file `~/.config/remo/tmux-mouse-off` (clarified
  2026-12-06). With it off the hint is still shown and keys work
  as before; only clicking does nothing. What mouse support on means for the
  person, stated in the documentation:
  - tmux receives mouse events, so selecting text with the mouse for the
    terminal emulator's own copy needs a modifier key (commonly `Shift`; on
    macOS terminals often `Option` or `Fn`) (**Inferred**; validation item 9);
  - the scroll wheel scrolls tmux's history of the terminal instead of the
    emulator's (**Inferred**: the manual does not state the default wheel
    binding);
  - programs that ask for mouse reports (vim, htop, Claude Code) still get the
    mouse (**Inferred** with mouse on; **Tested** with it off);
  - on a phone's ssh app, a tap is a click.

  *Why on by default:* the owner asked for the clickable hint; tmux 3.8 itself
  now defaults to mouse on (**Read**: CHANGES 3.7c to 3.8); and tmux's history
  is the only scroll-back a terminal has in remo's sessions, so the wheel
  reaching it is useful. The modifier for selection is the cost, which is why
  the setting exists.

**Where tmux runs, and the remo-owned helper**

- **FR-020**: All terminal operations MUST go through one remo-owned helper
  command (called `remo-term` in this spec) with a fixed set of verbs: `list`,
  `count`, `new`, `attach N`, `end N`, `name N NAME`, `busy N`, `idle`, and
  `view [--new | --terminal N]`. Every surface (the ssh path, the project menu,
  `remo-host`, the editor extension of spec 032) MUST use it, so the terminal
  keeper behind it can change later (OQ-1) without changing any surface.
- **FR-021**: For a project with a dev container, the tmux server holding its
  terminals MUST run **inside the dev container**, and every tmux client
  (viewer) for it MUST run inside the container too. The host MUST reach it
  only by running the devcontainer runtime's `exec` with `remo-term` and fixed
  arguments.
- **FR-022**: remo MUST NOT run any multiplexer client on the host against a
  socket inside a container, or in a folder a container can write, and MUST
  NOT give any container the socket or socket folder of a host-side tmux
  server, of the person's own multiplexer, or of the container engine.
- **FR-023**: For a project without a dev container, the tmux server MUST run on
  the host as the remo user, one server per project.
- **FR-024**: remo's tmux MUST always be started with remo's own configuration
  file and remo's own socket (never tmux's default socket and never
  `~/.tmux.conf`), on the host and in containers, so a person's own tmux is
  never read, changed or listed (User Story 9, scenario 3).
- **FR-025**: Host-side sockets MUST live in a folder under the remo user's home
  (`~/.local/state/remo/tmux`, mode 0700, owned by the remo user; remo MUST
  refuse to use it otherwise, as `remo_pin_session_dir` does today). When the
  socket path would be too long for the system, remo MUST use a short 0700
  folder of its own under `/tmp` and say so. Inside containers the socket MUST
  live in a 0700 folder under the container's own `/tmp`.
- **FR-026**: A viewer MUST end itself when its input closes (a dropped
  connection), so it does not stay attached as a ghost (Edge Cases).

**Getting tmux into dev containers**

- **FR-030**: Nothing in the project's files and nothing in its image may be
  changed to bring tmux in.
- **FR-031**: remo MUST provide, on each remo host, a read-only folder for
  containers holding: the pinned static Linux tmux for the container's
  architecture (FR-061), a small set of terminal descriptions
  (`tmux-256color`, `xterm-256color`, `screen-256color`), remo's tmux
  configuration, and `remo-term` (POSIX `sh`, so it runs in any image).
- **FR-032**: Remo MUST make that folder available inside each project's dev
  container. With Deacon, Remo adds a read-only mount when it creates the
  container via the runtime's command line. Containers without that mount
  receive a tar stream unpacked by the container itself into
  `/tmp/remo-tools/<version>/`. This includes reference CLI containers
  because the pinned CLI rejects the read-only mount option. If their image
  has no `tar`, Remo MUST report how to supply it. Remo MUST NOT recreate a
  running container without the person's consent.
- **FR-033**: The host MUST treat every answer from inside the container as
  untrusted: only exit statuses, and lines matching `^[0-9]+( [A-Za-z0-9._-]{0,32})?$`
  (a number and an optional name) from `list`, are read; anything else is
  ignored; nothing from the container is ever run, sourced or used in a path
  on the host.

**Stop rule**

- **FR-040**: The stop rule MUST gain one condition: remo stops a container it
  started only when, in addition to every condition of today's rule, the
  container reports that **no terminal exists** (`remo-term idle` exits 0). Any
  other exit status, an error or a timeout of 10 seconds MUST mean "keep
  running".
- **FR-041**: Every other condition of today's rule MUST be unchanged: remo
  started it (id and start time match), no other remo viewer is registered,
  no other client's exec session is open, neither keep-running marker exists,
  and the engine could be queried. The existing automated tests of the rule
  MUST keep passing, with the terminal condition added.
- **FR-042**: The check MUST run when a host-side remo viewer ends because the
  last terminal ended (the session ended), and when the editor's launcher of
  spec 032 ends.
- **FR-043**: When the last terminal ends with no remo viewer to run the check,
  the container MUST be left running; the next remo action on that project
  (attach, `remo-host sessions list`, the menu) MUST run the check. No
  background process may stop containers on a timer.
- **FR-044**: A configuration change or `.devcontainer-rebuild` MUST NOT rebuild
  a container while any terminal exists in it (User Story 4, scenario 7).

**Ending terminals**

- **FR-050**: Ending a terminal from any surface (`Ctrl ]` then `x`, the editor's
  trash icon, `remo-term end N`) MUST end it on every surface. When the
  terminal's foreground program is not its shell, the surface MUST ask for
  confirmation naming the program before ending it.

**Commands**

- **FR-070**: `remo shell [HOST] -p PROJECT` MUST attach to the session's most
  recently shown terminal, creating terminal 1 when none exists.
- **FR-071**: `remo shell -p PROJECT --new` MUST create a new terminal and show
  it. `remo shell -p PROJECT --terminal N|NAME` MUST show that terminal, or fail
  with the list of existing terminals. Both MUST be refused without `-p`, and
  with `--exec` or `--detach`.
- **FR-072**: `remo shell -p PROJECT --exec CMD` MUST run CMD in a new terminal
  of the session (inside the dev container when there is one), show it, and
  exit with CMD's exit status when it ends; that terminal ends with CMD.
  `--detach --exec` MUST be unchanged.
- **FR-073**: The project menu MUST show each project's open terminal count in
  place of today's active-session mark; `remo projects list HOST` MUST add a
  terminal-count column; `remo-host sessions list --json` MUST add a
  `terminals` count per project (additive, protocol version 1 unchanged). A
  project whose container is stopped MUST count 0 without starting it; a
  count that cannot be read within 2 seconds MUST be shown as unknown.
- **FR-074**: `remo resume` MUST treat a project as live when it has at least
  one terminal.
- **FR-075**: Detaching from a session reached through the project menu MUST
  return to the menu, as today.

**Upgrade and migration**

- **FR-080**: A host upgrade or configure run (remote hosts) and `remo local
  setup` MUST check for live Zellij sessions with the same probe as today's
  `live_session_guard.yml`, and, when any exists, MUST leave every host script,
  the Zellij configuration and the Zellij binary unchanged, list the sessions
  by name with how to end them, and finish the rest of the run.
- **FR-081**: With no live Zellij session, the run MUST switch the host: install
  tmux (FR-060), render the new host scripts and the tmux configuration, remove
  `~/.config/zellij/config.kdl` and `layouts/minimal.kdl` only when they are
  remo's unchanged templates, remove the `.bashrc` block that hands old
  sessions to `remo-session-shell`, change the menu login hook to test for
  remo's tmux instead of `ZELLIJ`, remove the macOS
  `~/.local/state/remo/zellij` folder when empty, and leave the Zellij binary
  installed with a message that remo no longer uses it and how to remove it.
  A second run MUST change nothing.
- **FR-082**: `remo-host capabilities` MUST advertise the new terminal
  operations, and the host's `host-info` record MUST carry
  `multiplexer=tmux` once switched (`zellij`, or no key, while pending;
  clarified 2026-12-06), so the CLI's existing pre-connect probe tells a
  switched host from a pending one without another round trip; `remo shell`
  on a pending host MUST connect as before and say why the switch is pending.
- **FR-083**: The tool name `zellij` in `--only` and the `configure_zellij`
  switch MUST be replaced by `tmux` and `configure_tmux`; `--only zellij` MUST
  fail with a message naming `tmux`.

**Installing tmux**

- **FR-060**: On hosts remo configures, tmux MUST be one pinned version (3.8 was
  tested), built static by remo's own CI from the tmux source release, whose
  SHA-256 is committed in remo, for Linux x86_64 and aarch64, and published as
  assets of a GitHub release of this repository (constitution principle IX),
  with build-provenance attestations as remo's wheels have. That release MUST
  be tagged `tmux-<version>-r<N>`, created with `make_latest=false` and never
  marked as a pre-release, so remo's installer and `remo self-update` never
  select it (clarified 2026-12-06).
- **FR-061**: The same build MUST be used on remote hosts (host side) and in
  every dev container on every host type. Each download MUST be checked
  against a SHA-256 committed in remo's repository (not one fetched beside the
  download) before it is installed; a mismatch MUST fail the run naming both
  digests. A version without a committed digest for an architecture MUST fail
  the run. A unit test MUST fail when a pinned version lacks a digest for
  either architecture. (Issue #306 asks the same for deacon and Zellij; the
  Zellij part ends with this feature.)
- **FR-062**: The minimum tmux version for remo's sessions is **3.4**: clickable
  user ranges and `mouse_status_range` (FR-122) and the `keep-last` and
  `keep-group` values of `destroy-unattached` used for per-viewer sessions
  (FR-019) arrived in 3.4; multi-line status and status ranges in 2.9,
  `window-size latest` in 3.1, extended keys in 3.2 (**Read**: tmux CHANGES).
  How each host type meets it:
  - remote hosts remo configures and every dev container on every host type:
    remo's own pinned build (FR-060, 3.8), never the distribution's package,
    so a distribution's older tmux (Ubuntu 22.04 and Debian 12 ship older than
    3.4, **Inferred**) does not matter;
  - local hosts: the host-side tmux (used only for projects without a dev
    container) is the person's own, detected, never installed; `remo local
    check` reports it; if it is missing or older than 3.4, `remo local
    setup` refuses with the install hint, on Linux and macOS alike (OQ-3,
    decided 2026-12-06; Homebrew's tmux is current, **Inferred**).
    Dev-container projects there use remo's build regardless (FR-065).
- **FR-063**: Each tmux version MUST be installed in its own folder, and remo
  MUST record, beside each running server's socket, which version started it,
  and attach with that version. An installed version MUST be removed only when
  no server of that version runs.
- **FR-065** (OQ-3, decided 2026-12-06): On a local host, `remo local setup`
  MUST download remo's pinned Linux tmux build for the container
  architecture into `~/.local/share/remo/` (layout as clarified 2026-12-06),
  checked against the committed SHA-256 exactly as FR-061, without root and
  without touching any file outside remo's own folders. This amends spec
  029's "remo never installs anything locally": no system software is
  installed and no file of the person's is edited.
- **FR-064**: The tmux build's licence notices (tmux, libevent, ncurses or
  whichever libraries are linked) MUST ship beside it.

**Removing Zellij**

- **FR-090**: remo MUST no longer install, configure, start, probe or depend on
  Zellij anywhere: the `zellij` role, its templates, its live-session guard and
  their tests MUST be removed after the migration code (FR-080, FR-081) that
  still needs the probe is in place; the probe moves to the migration task.
- **FR-091**: The remo-host protocol version 1 field `zellij_state` MUST keep its
  name and values (`active` when the project has at least one terminal,
  otherwise `absent`; `exited` is no longer produced), because the deprecated
  web console and older CLIs read it. New fields are additive. The
  `"zellij"` capability MUST be reported as false, with a new `"tmux"` field.
- **FR-092**: `remo-host projects delete` and `projects rebuild` MUST end the
  project's terminals (the host-side server, or the container's) instead of
  killing a Zellij session, after their existing confirmations, which MUST
  name the open terminal count.

**Host types**

- **FR-100**: Nothing in this feature may depend on the provider type
  (constitution principle II). The differences are only: whether the project
  has a dev container; whether the host is local (detected host-side tmux) or
  configured by remo (installed tmux); the container's architecture.
- **FR-101**: Host scripts MUST keep working with bash 4 or later and the BSD
  userland on macOS (spec 029), rendered from the shared
  `roles/user_setup/tasks/host_scripts.yml`.

**Documentation**

- **FR-110**: `README.md`, `docs/local.md`, the per-provider documents and
  `ansible/README.md` MUST describe tmux sessions, terminals, the keys, the tab
  bar, the stop rule with its new condition, the migration and the Ctrl d
  change, in the same change as the code (principle VIII).

### Expected support by host type

| Remo host | Host-side tmux | tmux in dev containers | Not tested yet |
| --- | --- | --- | --- |
| Hetzner server, EC2 instance, host added over ssh (Linux, x86_64 or aarch64) | remo's static build (FR-060) | the same build, mounted (**Inferred**) | everything on a real host; x86_64; ssh; `deacon exec` |
| Incus or Proxmox container or virtual machine | remo's static build | the same, with nested Docker (**Inferred**) | the mount and sockets under nested Docker |
| Local Linux host | the person's tmux, detected (OQ-3) | remo's static build (OQ-3) | all |
| Local macOS host | the person's tmux (Homebrew), detected | remo's Linux build, mounted from the Mac's disk into the engine's Linux VM (**Inferred**) | all: no macOS run so far |
| Local host reached over ssh from another workstation (spec 030) | as its local row | as its local row | all |
| Hosts using rootless Podman | as the row of the host | the mount's ownership under user-namespace mapping (**Inferred** readable) | not run |

### Key Entities

- **Session**: one per project; the set of its terminals; lives in one tmux
  server (in the dev container, or on the host for a project without one).
- **Terminal**: number (stable while it lives), optional name, program, busy or
  idle, its viewers.
- **Viewer**: a tmux client inside the container (or on the host for a project
  without a dev container), with its own shown terminal and its own bar
  settings; ends nothing when it goes.
- **remo-term**: the helper of FR-020, the only interface to terminals.
- **Container tool folder**: per host and tmux version; read-only in
  containers; tmux, terminal descriptions, configuration, `remo-term`.

## Status Row and Future Project Status

**What is built by this feature** (FR-120 to FR-123): one status row at the
bottom of every ssh view, always shown, even with one terminal.

| Terminals | The status row (ssh) | Editor (spec 032) |
| --- | --- | --- |
| 1 | the detach hint, at the right | hidden |
| 2 or more | the tabs at the left, the detach hint at the right, in the same row | hidden |

**Why one row and not two.** tmux can show up to five status lines, all at the
same edge (`status` 2 to 5, one `status-format` per line, one
`status-position`) (**Read**: tmux manual). A second row would cost a line of
every terminal on every screen, which matters most on phones and small
windows. The tabs and the hint fit in one row on any common width, and FR-121
says what gives way first when they do not (the hint shortens to the key
before any tab is truncated). A pane border line (`pane-border-status`) was
considered for the tabs and rejected: it is drawn per pane, and the manual
does not say whether it shows on a window with one pane (**Not found**).

**Clickable regions** (**Read**: tmux manual, STYLES and MOUSE SUPPORT, and
CHANGES, as of the development manual of 2026-12-04):

- A status format can mark ranges for mouse events with `#[range=...]`:
  `left`, `right`, `session|X`, `window|X`, `pane|X`, `user|X` and
  `control|N`. "range=user|X is a user-defined range; it triggers the Status
  mouse key", and X (at most 15 bytes) is available in the
  `mouse_status_range` format variable.
- Ranges in status formats arrived in tmux 2.9; the session, pane and user
  range types and the `mouse_status_line` and `mouse_status_range` variables
  arrived in 3.4 ("so they can be associated with different commands in the
  key bindings").
- Mouse events can be bound only when the `mouse` option is on; tmux 3.8 makes
  it on by default.
- The manual gives no example binding that reads `mouse_status_range`, and
  does not list the default mouse bindings; remo's binding (a
  `MouseDown1Status` binding that detaches when the range is the hint's and
  otherwise shows the clicked window) is **Inferred** and is checked in
  validation item 9.

**Future project status (not built here; built 2026-12-23, see the amendment at the end of this section).** The richer content the owner asked
for earlier (git information and the like, as in an editor's status bar) is a
later addition **to the same row**, which now exists from the start. The
future work only adds content; it adds no row, no process and no host-side
component. Everything below is **future and untested**.

- **Content source.** A remo-owned command, `remo-term status-line`, called
  from the status format with `#()`. tmux does not wait for `#()` commands; it
  shows their last output and refreshes every `status-interval` seconds
  (**Read**), so a slow command cannot freeze the terminal.
  - It runs where tmux runs: inside the dev container (where the project's
    files, git and toolchain are), or on the host for a project without one.
  - It reports on the **project's root folder**, never on the shown terminal's
    current folder, so the row is the same on every tab.
  - Content, in order of priority: branch (or short commit when detached),
    ahead and behind counts, number of changed files; later perhaps the
    container's state.
  - Cheap and bounded: `git --no-optional-locks status --porcelain=v2 --branch`
    with `-c core.fsmonitor=false` (a repository's own configuration could
    otherwise make git run a command), a hard timeout of 1 second, one run at
    a time per project (a lock), its result cached for the refresh interval
    (5 to 10 seconds). On timeout it shows the last good result, marked
    stale.
  - Its output is treated as text: `#` and control characters are removed
    before tmux shows it, so a branch name cannot inject a format, a range or
    an escape sequence.
  - It is off by default and turned on per host or per project by a remo
    setting.
- **Place in the row.** Between the tabs and the detach hint. On a narrow
  screen it gives way first, before the hint shortens and before any tab is
  touched; below 60 columns it shows the branch only, below 40 nothing.
- **Consistency across tabs.** The format is set for the whole session group,
  its content comes from the project root, and its cache is shared, so every
  tab and every ssh viewer shows the same text at the same time.
- **In the editor.** The row stays hidden. A remo editor extension could later
  contribute the same `remo-term status-line` text to the editor's own status
  bar (**Inferred**).
- **How it would be added.** One new `remo-term status-line` verb, one
  setting, and one segment in remo's status format. Nothing crosses the
  container boundary.

*Amendment (2026-12-23, T070(c), issue #312): built.* The project status now
exists as sketched above, with these decisions (contracts
[remo-term.md](contracts/remo-term.md) `status-line` and
[tmux-config.md](contracts/tmux-config.md) status row):

- **Off by default**, on per remo user on a host with the marker
  `~/.config/remo/tmux-status-on` (the host then passes `--status on` to
  `remo-term`, which sets `@remo_status` on the viewer's session, like the
  mouse marker of FR-123). It stays opt-in because tmux runs the command once
  a second for every viewer that shows it; the run is cheap (a cache read) but
  not free, and the refresh runs `git` in the project.
- **Content**: branch (or `@` and a short commit), `*` when anything changed,
  ` ↑N`/`↓N` ahead and behind. No count of changed files (the `*` says enough
  at this width) and **no container state**: the command runs where tmux runs,
  which is inside the running container (so "running" is always true there)
  or on the host for a project that has no container.
- **Never waits**: tmux shows `<'COMMAND' not ready>` for a `#()` command that
  has printed nothing after a second, so `status-line` prints its cached text
  at once and refreshes a cache older than 5 seconds in the background (one
  refresh per project at a time, `git` killed after 1 second; on a timeout
  the last text marked `?`).
- **Width**: shown at 60 columns or more with one terminal and 100 or more with
  tabs, nothing below. This replaces "below 60 columns it shows the branch
  only, below 40 nothing", which would have kept it on a row whose hint had
  already shortened, contrary to "it gives way first".
- **Text is inert**: printable ASCII only, the branch at most 24 characters,
  every `#` doubled.
- **Consistency across tabs**: the text comes from the project folder and one
  cache per project, so every viewer shows the same text within a refresh.
  The format itself is global; the switch is per viewer session, which in
  practice is per host user (the marker).

## Every Place Zellij Appears in remo Today, and What Happens to It

| Place (read in the code) | What it does today | After this feature |
| --- | --- | --- |
| `ansible/roles/zellij/` (tasks, defaults, `live_session_guard.yml`, `config.kdl.j2`, `layouts/minimal.kdl.j2`) | installs Zellij (apt or unverified download), writes the one-key configuration, defers upgrades over live sessions | removed (FR-090); a `tmux` role installs the pinned, digest-checked build (FR-060); the live-session probe moves to the migration task (FR-080) |
| `ansible/tasks/configure_dev_tools.yml` (`configure_zellij`), `core/validation.py` (`ALL_TOOLS`), provider playbooks' summaries | include the role; `--only zellij` | `configure_tmux`, `--only tmux` (FR-083); summaries say tmux |
| `remo-session-shell.sh.j2` | a Zellij pane's shell: starts the container, runs one shell in it, applies the stop rule | starts the container, brings in the tool folder, runs `remo-term view` inside it; the stop rule gains the terminal condition (FR-040) |
| `project-menu.sh.j2` | `zellij attach --create`, exited-session clean-up, corrupted-session retry, `⚡` active mark, kill on delete | runs the same viewer path; shows terminal counts (FR-073); delete ends terminals (FR-092) |
| `project-launch.sh.j2` | `zellij attach --create`, `XDG_RUNTIME_DIR` pin, `--exec` status file | viewer path; `--new`, `--terminal`, `--exec` in a new terminal (FR-071, FR-072); the `XDG_RUNTIME_DIR` pin is no longer needed for sessions |
| `remo-host.sh.j2` | `zellij` capability, `zellij_state` in `sessions list` and `lookup`, kills sessions on delete and rebuild | `tmux` capability and terminal operations (FR-082, FR-091); terminal counts (FR-073); ends terminals (FR-092) |
| `remo-lib.sh.j2` (`remo_pin_session_dir`, `ZELLIJ_SOCKET_DIR`) | macOS session folder pin | replaced by the tmux socket folder rule (FR-025) on every host type |
| `devshell.sh.j2` | renames the Zellij tab | the rename is removed (the plan may name the terminal instead) |
| `.bashrc` blocks in `roles/user_setup/tasks/main.yml` | menu on ssh login unless inside Zellij; hand old sessions to the session shell | the menu hook tests for remo's tmux; the hand-over block is removed (FR-081) |
| `group_vars/all.yml`, `user_setup/defaults` (`zellij_session_name`) | unused session name | removed |
| `providers/local.py` | detects Zellij, macOS pre-pin session warning | detects tmux (FR-062); the warning becomes the migration notice |
| `models/capability.py`, `models/session_target.py` (`ZellijState`), `core/remo_host_client.py`, `core/resume.py` | read `zellij` and `zellij_state` | keep reading them for compatibility (FR-091), plus the new fields; resume uses terminal counts (FR-074) |
| `core/ssh.py`, `cli/shell.py` | build the `project-launch` command | add `--new` and `--terminal` (FR-071) |
| `cli/added.py`, `providers/added.py`, `cli/web.py` (help and messages) | mention Zellij | say tmux |
| deprecated web console (`src/remo_cli/web/`, `frontend/`) | shows `zellij_state`; attaches through `remo-host sessions attach` | unchanged apart from breakage fixes: the field keeps its name (FR-091) and the attach path still works |
| tests: `tests/ansible/test_zellij_live_session_guard.py`, `tests/unit/test_zellij_socket_dir.py`, `test_session_dir_pin.py`, and Zellij expectations in 32 other Python modules, a JSON fixture, `tests/integration/`, `tests/perf/` and the frontend tests (corrected 2026-12-06) | pin today's behaviour | the two Zellij-only modules are removed; the rest are rewritten for tmux; new tests for the keys, the tab hook, the stop rule's terminal condition, the digest check and the migration |
| CI: `host-scripts-macos` (`brew install zellij`), `smoke-test.yml` (`zellij --version`, `--exec` through Zellij) | | `brew install tmux`; the smoke test checks tmux and runs `--exec` through a terminal |
| docs: `README.md`, `docs/local.md`, `docs/{ec2,hetzner,incus,proxmox}.md`, `docs/ssm-connector.md`, `docs/provider-plugins.md`, `docs/web-session-interface.md`, `ansible/README.md`, `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`, `project-menu.sh` (the old top-level copy) | describe Zellij | rewritten (FR-110); `CHANGELOG.md`, `docs/feature-history.md` and earlier specs are history and stay as they are |

## Migration

The multiplexer, detach key, and meaning of `Ctrl d` change on every host.
The stop rule gains a condition. These changes ship with the installer and
host trust in one major release. Qualify direct upgrade and rollback from
4.4.2 on a scratch host before merging slice 1.

1. **What happens to live sessions on upgrade.** Nothing, until they end. The
   host upgrade probes for live Zellij sessions exactly as today's guard does,
   and when any exists it leaves the host on Zellij and names them (FR-080).
   This is the existing guard's rule ("an upgrade must never hide live work")
   applied to the whole switch instead of to a Zellij version bump. The person
   ends the sessions when convenient and runs the upgrade again.
2. **A CLI newer than its host.** A host whose switch is pending still works
   with the new CLI: the CLI reads the host's capabilities (FR-082) and uses
   the old path, refusing only the new flags with the upgrade command.
3. **Moving a host.** `remo <type> upgrade <name>` (or `remo configure <name>`
   for an added host, `remo local setup` for a local one) performs the switch
   (FR-081). Existing dev containers get tmux at the first attach (FR-032).
4. **What is removed on the host.** remo's Zellij configuration files (only
   when unchanged), the old `.bashrc` hand-over block, the macOS session
   folder when empty. The Zellij binary stays, because the person may use it;
   remo says it is unused and how to remove it.
5. **What is removed from remo.** See [the inventory](#every-place-zellij-appears-in-remo-today-and-what-happens-to-it)
   and FR-090: the `zellij` role and its tests, the minimum-version logic
   (`zellij_min_version`, the apt-or-binary choice, the latest-release lookup
   and fallback), the per-version session-folder concern, the macOS socket-dir
   pin.
6. **Downgrade.** End all tmux terminals after saving work. Restore the
   previously installed CLI from its original verified distribution, then
   run that CLI's host upgrade or configure command. For 4.4.2, use a
   retained legacy package because the GitHub release lacks install assets.
   Verify the old session path and preserved project data.

## Success Criteria *(mandatory)*

Checked by a person on real remo hosts (once on a virtual machine type, Hetzner
or EC2, once on an Incus or Proxmox container, once on a local macOS host),
with the scratch projects, never a project in daily use.

### Measurable Outcomes

- **SC-001**: Three terminals left running with nobody attached for one hour are
  all running, with their screens, when the person comes back from a second
  workstation.
- **SC-002**: With one terminal, the attached view is the terminal plus exactly
  one row with the detach hint, at widths from 20 to 300 columns; clicking the
  hint detaches.
- **SC-003**: Every key in User Story 2, scenario 2 reaches the program, on ssh
  from a Linux and a macOS workstation.
- **SC-004**: The tabs appear in or disappear from the status row within 2 seconds of a terminal
  being created or ended from any surface.
- **SC-005**: Attaching to a session whose container is running shows the
  terminal within 3 seconds of `remo shell` starting.
- **SC-006**: No scenario of User Story 4 stops a container while a terminal
  exists, and each one stops it exactly when today's rule plus FR-040 says.
- **SC-007**: No tmux client runs on the host for a dev-container project; the
  container's only remo mount is read-only; nothing new listens on TCP.
- **SC-008**: The terminal counts in the menu and `remo projects list` match
  `remo-term count` for every project, and listing a host with ten projects
  takes no more than 2 seconds longer than before.
- **SC-009**: A host with a live Zellij session is not switched; after the
  session ends, one upgrade switches it, and a second changes nothing.
- **SC-010**: tmux's memory is under 10 MB per project with three idle
  terminals (the explorations measured about 5 MiB for a tab view).
- **SC-011**: A tampered tmux download fails the run naming both digests.

## Build Order

1. **Validation on a real remo host, before anything else is built.** On a
   Linux remo host reached over a real ssh connection, with a scratch project
   that has a dev container, run by hand (no remo code changes) and record each
   result in `research.md`. Any failure goes back to the owner before planning
   continues. *(Amended 2026-12-06 at the owner's direction: planning went
   ahead first; this validation is now the owner-run first build step and
   gates the merge of the first feature pull request. A failure goes back to
   the owner before that merge.)*
   1. tmux 3.8 built static for x86_64 (not yet built) and aarch64; run in
      the dev container from a read-only mount; start the server through
      `deacon exec`; attach over real ssh.
   2. Bringing the tool folder into the container: deacon's command-line
      configuration fragment on `up`, the reference tool's mount option, and a
      way for an already-running container (decides FR-032). Repeat the deacon
      0.5.0 check that `exec --workspace-folder` still finds the container
      when the fragment is used (the exploration hit a failure with the
      settings file, which deacon pull request #802 may fix).
   3. **Claude Code running inside a remo terminal for an hour**: start it,
      detach, drop the connection, reattach from another workstation; check
      its screen, scroll-back with `Ctrl ]` then `[`, `Shift Enter`, image
      paste, copy to the workstation clipboard, and resizing between a wide
      and a narrow viewer.
   4. Keys and terminal features of FR-010 to FR-015 over real ssh from Linux
      and macOS workstations, including true colour and extended keys.
   5. The tab-bar hook and per-viewer shown terminal (grouped sessions; the
      explorations' tmux-only variant used one tmux session per terminal, so
      the grouped form is **Inferred**).
   6. The stop rule with the terminal condition, through `deacon exec`,
      including the exec count after a dropped connection.
   7. Ghost viewers after a dropped ssh connection through `deacon exec`
      (FR-026).
   8. The same on x86_64, on an Incus or Proxmox container host (nested
      Docker), with rootless Podman, and on a local macOS host.
   9. The status row and the mouse (FR-120 to FR-123): click and tap the
      detach hint and each tab; check the row at 20, 40, 80 and 200 columns;
      then, with mouse support on, selecting and copying text with the mouse
      (and the modifier key each needs), the scroll wheel, and a program that
      asks for the mouse (vim, htop, Claude Code), in the terminals people
      actually use: at least the macOS Terminal, iTerm2, a Linux terminal
      (GNOME Terminal or similar), Windows Terminal, and a phone's ssh app,
      where tapping is the mouse. Repeat with the setting off.
2. The tmux build in CI with digests and attestations (FR-060, FR-061).
3. `remo-term`, remo's tmux configuration and the container tool folder.
4. The host scripts (session shell, launch, menu, `remo-host`) and the stop
   rule.
5. The CLI (`--new`, `--terminal`, counts, capabilities, resume).
6. The migration (FR-080 to FR-083), then the removal of Zellij (FR-090).
7. `remo local` (OQ-3 decided 2026-12-06), documentation, CI and smoke tests.

This spec is complete and usable on its own over ssh. The browser editor (spec
032) is built after it, and has its own validation on a real host once that
step starts; nothing in this spec waits for it.

## Dependencies and Known Risks

- **tmux 3.8**, static, built by remo (the exploration found that tmux
  publishes no static binaries, **Read**; its musl build recipe ran for
  aarch64, **Tested**). Licence: ISC for tmux; libevent and ncurses notices ship
  with it (FR-064). Risk: remo now owns a build pipeline for a third-party
  binary and must follow tmux security releases.
- **The devcontainer runtime** must deliver tools without editing the
  project. Deacon 0.5.0 supports a read-only mount and the tar stream.
  Reference CLI 0.92.0 requires the tar stream (FR-032).
- **Issue #306** (unverified downloads of deacon and Zellij): the Zellij half
  ends with this feature; the deacon half stays open and should ship in the
  same release so remo verifies every binary it downloads.
- **Issue #307** (every pane gets the session shell) and **issue #298** (local
  sessions use the stock Zellij interface) are made moot by this feature.
- **Exec count over-count** after killed exec clients (**Tested** with `docker
  exec`) keeps containers up longer than needed (safe direction).
- **Two multiplexers are not in the path any more**: the ssh path is one tmux
  inside the container (the explorations' design had Zellij in front of tmux;
  this one removes the outer layer, **Inferred** to simplify key and
  feature support).
- **Editor scroll-back** is tmux history, not native (OQ-1).
- **Rootless Podman, macOS, nested Docker, x86_64**: not run (see the table).
- **The deprecated web console** keeps working through `remo-host sessions
  attach` (**Inferred**); it is frozen and not extended.

## Assumptions

- The person reaches hosts as today; this feature adds no new way in.
- One remo user per host owns the projects and their sessions.
- Dev container images are Linux on x86_64 or aarch64, with `/bin/sh` and a
  writable `/tmp`.
- People who used Zellij's own keys inside remo sessions on local hosts (issue
  #298) accept remo's keys there (OQ-3, decided 2026-12-06).
