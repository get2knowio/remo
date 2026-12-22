# Feature Specification: The Remo Editor in the Browser

**Feature Branch**: `032-browser-session`

**Created**: 2026-12-03

**Status**: Draft (rewritten 2026-12-05; reconciled and owner questions answered 2026-12-15)

**Input**: User description: "Remo browser IDE: build it session-first, so the browser shows the project's real remo session through one front door per host, with the editor added second and 'a new dev container' as its own command." (Approved direction, owner decision of 2026-12-03.) Revised by the owner's decisions of 2026-12-05: remo switches from Zellij to tmux and a project's session holds several terminals (spec [033-tmux-terminals](../033-tmux-terminals/spec.md)); there is no separate plain browser view, because "I can hide the side bars and maximize the terminal window in the web ide and get essentially the same thing".

**Revision note (2026-12-05)**: this spec was first written (2026-12-03) as
"step 1: the session in the browser", a terminal page served by Zellij's web
client, with the editor as a later step. Two owner decisions changed that:
Zellij is replaced by tmux, which has no built-in web view (spec 033); and the
owner does not want a separate plain browser view unless it comes free. So the
terminal page no longer exists as a step, and this spec is rewritten in place
(it had no plan and no code) as **the editor in the browser**: the front door
of the first version, unchanged in its security requirements, in front of an
editor that runs inside the project's dev container, whose own terminal panel
is the list of the session's terminals. The feature directory keeps its name.
What the first version said about Zellij's web client is withdrawn; its open
questions OQ-1 (Zellij keys, answered by spec 033), OQ-4 and OQ-5 (Zellij
version and web sharing) and the later-added OQ-6 (a web terminal program) are
closed. `remo fork` stays a later outline.

## Build Order Across Specs

1. **Spec 033** (tmux, several terminals, tabs over ssh): first, complete and
   usable on its own.
2. **This spec** (the editor in the browser): second, on top of spec 033's
   terminals, stop rule and helper command.
3. **`remo fork`** (a new isolated dev container): later, its own spec
   ([outline](#later-remo-fork-out-of-scope-for-this-spec)).

## Context

### What this feature is

After spec 033, a person reaches a project with `remo shell <host> -p
<project>` and lands in the project's **remo session**: the set of the
project's **terminals**, kept by tmux inside the project's **dev container**
(or on the host for a project without one). Several terminals can be open; over
ssh they show as tabs.

This feature lets the same person open the project in a web browser, from any
workstation that can reach the host over ssh, as a code editor: files, search,
language tooling, and a terminal panel. The editor runs **inside the dev
container**, so its language servers see the container's toolchain. Its
terminal panel is not a separate set of shells: **each terminal in the panel
is one of the session's terminals**, the same ones an ssh client sees as tabs.
"+" in the panel creates a session terminal; reopening the editor shows them
all; the trash icon ends that terminal everywhere.

Nothing new opens on the network: the browser reaches the host through one
**front door** per host, over the ssh connection remo already makes.

It is also the replacement that the deprecation notice of the in-repo web
console points to (`docs/web-session-interface.md`, `README.md`, pull request
#304: "a `remo ide` command is planned"). This spec does not remove that
console; its removal is announced separately once this ships.

### Terms used in this spec

- **Remo host**: any machine remo manages projects on: the machine remo runs on
  (`remo local`, Linux or macOS), a host added over ssh (`remo add`), an Incus
  or Proxmox container or virtual machine, a Hetzner server or an AWS EC2
  instance. This spec says "the remo host" and never assumes a particular kind.
- **Workstation**: the machine the person runs `remo` and the browser on.
- **Remo user**: the account on the remo host that owns the projects.
- **Dev container**, **devcontainer runtime**, **container engine**, **exec
  session**, **terminal**, **viewer**, **session**, **reserved key**, **stop
  rule**: as defined in spec 033.
- **The editor**: code-server, an open-source build of the VS Code editor that
  runs as a server and is used in a browser. It uses the Open VSX extension
  marketplace.
- **Editor extension**: a small add-on to the editor, written by remo, that
  makes the editor's terminal panel show the session's terminals.
- **Front door** (or **door**): one small web server per remo host, run as the
  remo user. Every browser request for every project on that host goes
  through it. It checks that the request comes from a logged-in browser, then
  passes it to the right project's editor.
- **Unix socket**: a file that a server listens on instead of a network port.
  Only accounts that the file's permissions allow can connect to it. Nothing
  on the network can.
- **Port forwarding over ssh**: OpenSSH's `-L` option. The ssh client listens
  on a port on the workstation's loopback address (127.0.0.1) and carries each
  connection through the ssh connection to an address, or a unix socket, on
  the remote host.
- **Login link**: a link that `remo ide` opens in the browser. It carries a
  single-use secret that the door exchanges for its own login cookie.
- **Tool mount**: a folder on the remo host, mounted read-only into a dev
  container, that brings a program in without changing the project or its
  image (spec 033 uses one for tmux).
- **Socket folder**: a per-project folder on the host, mounted into that
  project's dev container, where the editor creates its socket for the door.

### How remo works, where this feature touches it

Read in the code on `main` (commit 79e9f41) unless marked as spec 033:

- **Sessions and terminals** (spec 033): terminals live in a tmux server inside
  the dev container; every viewer runs inside the container; all terminal
  operations go through one remo-owned helper, `remo-term` (`list`, `new`,
  `attach N`, `end N`, `busy N`, `idle`, ...); the stop rule stops a container
  remo started only when no terminal exists and the conditions of pull request
  #303 hold.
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
- **Downloaded binaries.** The `deacon` role downloads a pinned release tarball
  with `get_url` and **does not check a digest** (issue #306). This feature's
  downloads must not follow that precedent (FR-060). *(Amended 2026-12-15,
  reconciliation: #306 is closed; `roles/deacon` and `roles/tmux` now refuse a
  download without a committed SHA-256 or with a different one, and this
  feature follows that pattern.)*
- **Existing command names.** `remo` has `shell`, `resume`, `cp`, `add`,
  `remove`, `configure`, `local`, `projects`, `web` (the deprecated console),
  `connector`, `providers`, `self-update`, `completion` and one group per
  provider (`src/remo_cli/cli/main.py`). There is no `ide` and no `open`.

### Evidence labels

Two design explorations ran on 2026-12-03 and 2026-12-05 in throwaway
containers on a single arm64 Linux machine (Docker 29.10.1, code-server
4.146.0, Caddy 2.11.9, deacon 0.5.0, zmx 1.0.2, a static tmux 3.8, a headless
Chromium driven by Playwright). `docker exec` stood in for `deacon exec`.
Claims carry one of three labels:

- **Tested**: run in one of those explorations and the result observed.
- **Read**: taken from documentation, release notes or source code, not run.
- **Inferred**: reasoning only; not tested by anyone yet.

**Nothing ran on a real remo host, over a real ssh connection, through `deacon
exec`, on x64, on macOS, with Podman, or with nested Docker inside Incus or
Proxmox.**

The editor and the door:

- code-server, started with `docker exec -d` as the container's user from a
  read-only tool mount, listened on a unix socket in a socket folder; the host
  saw the socket as owned by the container user with mode 0600 and got an HTTP
  302 then 200 through it. **Tested.**
- A deacon configuration fragment, without touching the project, gave an
  unmodified project's container the read-only code-server folder, a
  per-project socket folder (from `${localWorkspaceFolderBasename}`) and an
  environment variable. **Tested.** In deacon 0.5.0, with the fragment in
  `~/.deacon/settings.json`, `deacon exec --workspace-folder` then reported no
  running container; it worked with the fragment passed by `--merge-config`
  or with `--container-id` (**Tested**). deacon pull request #802 (merged
  after 0.5.0) may fix it (**unverified**). deacon wrote
  `~/.deacon/cache/audit.jsonl` even with `--user-data-folder` set
  (**Tested**). The reference devcontainer tool's `up --mount` does the same
  job (**Read**).
- A Caddy door on a unix socket of mode 0600 and on a loopback port returned
  401 without its cookie, 403 for a wrong login secret, and a redirect plus
  cookie for the right one; it routed `/p/<project>/code/*` to the editor's
  socket with the prefix stripped, and the workbench and its assets loaded.
  **Tested.** code-server's relative asset paths make a path prefix work.
  **Tested.**
- In a real browser through the door, the workbench was visible 1.3 seconds
  after navigation with the container already up (0.9 to 1.5 s in the second
  exploration), and a terminal opened in the container. **Tested.**
- While code-server ran, the engine's exec count went from 0 to 1. **Tested.**
- One open editor used about 1.2 GiB of memory in the container: about 370 MB
  for the main process plus five or six helpers of 135 to 175 MB each. Caddy
  used about 22 MB. **Tested.**
- code-server 4.146 opens an AI chat panel that takes keyboard focus; typed
  commands went into it. **Tested.** `chat.disableAIFeatures` turns it off.
  **Read.**
- code-server has an idle timeout option (`--idle-timeout-seconds`). **Tested**
  (present in `--help`).
- code-server's server tarball is 709 MB unpacked and needs glibc 2.28 or
  later, so it does not run in Alpine (musl) images. **Read.** It was still the
  current release on 2026-12-05. **Tested** (release lookup).
- There is no open-source way to run the editor's interface in one place and
  its extension host in another; running the whole server in the dev
  container is the practical equivalent. **Read.**
- The Claude Code extension, the Rust, Python (ruff, basedpyright), Terraform,
  ESLint and Prettier extensions are on Open VSX. **Read.** The Claude Code
  extension was not tried in code-server.

The editor's terminal panel as the session's terminals (the second
exploration ran these with zmx as the terminal keeper; with tmux behind
`remo-term`, the extension's side is the same, **Inferred**, and is repeated in
validation):

- Settings alone can make "+" run an attach command, but then every terminal
  has the same name and nothing restores them on open. **Read** / **Inferred.**
  An extension is needed to show one native terminal per live terminal on
  open, name them, give "+" the next number, and end a terminal everywhere
  from the trash. **Tested.**
- A hand-built extension installed offline (`code-server --install-extension
  <file>.vsix`) worked; publishing to Open VSX was not tried. **Tested.**
- Fresh browser contexts and same-context reloads both showed exactly the live
  terminals, in order, including after code-server itself was restarted.
  **Tested.** Editor terminal "3" was the same terminal as ssh tab "3".
  **Tested.**
- **The editor's own terminal persistence fights this model**: with
  non-transient terminals, a reload revived them through the extension, which
  created new terminals again, and it ran away to 128 terminals in under a
  minute. Marking the extension's terminals transient (`isTransient: true`)
  fixed it. **Tested.**
- On reload the panel came back empty and the editor created a terminal before
  the extension had shown the list; `terminal.integrated.hideOnStartup:
  "whenEmpty"`, plus the extension first showing a live terminal the window
  does not show yet, fixed it: reloads then gave exactly the same terminals.
  **Tested.**
- **Viewers left by closed windows**: code-server keeps a closed window's
  terminal processes; `--reconnection-grace-time 60` expired the connections
  but not those processes, leaving 13 stale viewers on one terminal after 12
  openings. The extension ending its own viewers when it is deactivated
  cleared them within the grace time. **Tested.**
- Killing code-server's main process left its terminal host and file watchers
  running as orphans while the engine already reported no exec session.
  **Tested.** So the launcher must end the whole process group.
- "Terminal: Kill the Active Terminal Instance" (the action behind the trash
  icon) ended the terminal everywhere and the ssh tab bar dropped it.
  **Tested.** Clicking the icon itself did not automate. **Inferred.**
- A terminal ended elsewhere (a host command, or `exit`) closed in the editor
  within about 2 seconds. **Tested.**
- Split created a real new terminal beside the other, visible over ssh; after
  a reload it came back as its own tab, not as a split. **Tested.**
- With tmux as the keeper, the editor's native scroll-back is empty, because
  tmux draws in the alternate screen; scrolling goes to tmux's history.
  **Tested.**
- Keys in the editor's terminal (xterm.js in Chromium): `Ctrl b`, `Ctrl a`,
  `Ctrl d`, `Ctrl \`, `Ctrl z`, `Ctrl c`, `Ctrl w`, `Alt x` and mouse reports
  arrived; **`F1` and `Ctrl P` were taken by the workbench**; `Alt Left`
  arrived as `Ctrl Left`. **Tested.** `terminal.integrated.sendKeybindingsToShell`
  hands most workbench keys back to the shell. **Read.** A normal browser tab
  keeps `Ctrl W`, `Ctrl T` and `Ctrl N` (**Inferred**; headless Chromium passed
  `Ctrl w`). `Ctrl ]` in the editor: **not tried**.

Security:

- A container given the host's multiplexer socket folder could run a command
  on the host. **Tested.** A tmux client on the host attached to a server in
  the container let the container run a command on the host. **Tested.** A
  container given the engine's socket could list every container; the step
  from there to root on the host was not run. **Read.**
- Dev containers on Docker's bridge network cannot reach the host's 127.0.0.1
  on Linux. **Inferred.**
- Pages the editor serves come from inside the container but under the door's
  origin, so script from a compromised container could call other door routes
  with the door's cookie. **Inferred.** Hence a separate origin per project
  (FR-016).
- OpenSSH forwards a workstation port to a remote unix socket with
  `-L 127.0.0.1:<port>:<socket path>`. **Read; not run.**

## Clarifications

### Session 2026-12-03

Direction approved by the owner: session-first; one front door per host;
editor second; "a new dev container" as its own command; opt-in per project
first, host-wide later; a dev container never holds the multiplexer socket or
the engine socket.

### Session 2026-12-05

- remo switches from Zellij to tmux everywhere; a session holds several
  terminals, all still running when the person comes back, from any surface
  (spec 033).
- In the editor, the editor's native terminal panel is the list of the
  session's terminals; "+" adds a session terminal; reopening the editor shows
  them all.
- A terminal lives until someone ends it; the dev container stays up while any
  terminal exists. The editor's trash icon ends that terminal everywhere,
  asking first when something is still running in it. Closing a browser tab,
  the editor or an ssh connection ends nothing.
- **No separate plain browser view.** The owner: "I don't think we need a
  plain browser view unless it comes 'for free' ... because I can hide the
  side bars and maximize the terminal window in the web ide and get
  essentially the same thing ... (but if it's a built-in feature of tmux, etc.
  then fine)." tmux has none built in, so there is none. Rule for the future:
  a plain view is added only if a component remo already ships provides it at
  no extra cost.

### Session 2026-12-15 (reconciliation with shipped work)

This spec was drafted on 2026-12-05. Specs 033 (all three slices), 034 and 035
were planned and built after it. Every claim in **How remo works**,
**Dependencies** and **Assumptions** was checked against the code on `main`
at `bc1c32a` (2026-12-15). Superseded clauses are amended in place below and
marked *(Amended 2026-12-15, reconciliation)*; nothing is deleted.
Requirements this section does not name keep their original force.

**What shipped underneath**

| Change | Where | Effect on this spec |
| --- | --- | --- |
| `remo-term` with every verb this spec uses, including `attach N --bare` (status row off) | `ansible/roles/tmux/templates/remo-term.sh.j2` (`cmd_attach`, `attach_viewer`); contract `specs/033-tmux-terminals/contracts/remo-term.md` | FR-040 and FR-046 need nothing new from spec 033: editor viewers run `remo-term attach N --bare`. |
| remo's container tools at `~/.local/share/remo/container-tools/<release>/`, mounted read-only at `/opt/remo` by Deacon when it creates a container, else streamed by tar into `/tmp/remo-tools/<release>/` | `remo-lib.sh.j2` (`remo_tools_dir`, `_remo_container_script`, `remo_container_tools_stream`); `remo-session-shell.sh.j2` (`_up_mount`); spec 033 research R4 | The reference Dev Containers CLI 0.92.0 rejects `--mount …,readonly`, so only Deacon can add a read-only mount. Ruling 3. |
| The stop rule with "no exec session" and "no terminal" conditions | `remo-lib.sh.j2` `remo_stop_rule_check`, `remo_sess_has_exec_sessions` | FR-050 holds as written: a running editor is an exec session, so the container stays up while it runs. |
| Workspace trust: every runtime call goes through `remo_prepare_runtime` (Deacon with remo's own user-data folder and its native trust check; the reference CLI only for an approved workspace) | `remo-lib.sh.j2:35`; `docs/workspace-trust.md`; spec 035 | Ruling 4: the editor's launcher uses the same gate. |
| A typed EOF rule: an unanswered prompt never consents | `core/output.confirm`; spec 035 FR-002 | Ruling 5 (FR-020). |
| Deacon's download is verified against a committed SHA-256 (issue #306 closed) | `ansible/roles/deacon/tasks/main.yml` (pinned checksum); spec 035 | The "must not follow that precedent" sentence is now history; FR-060 matches the shared pattern (`roles/tmux`, `roles/deacon`). |
| Project names may hold spaces and most characters (not control characters, `/` or a leading `.`) | `remo-lib.sh.j2` `validate_project_name`; spec 033 contract amendment of 2026-12-06 | Ruling 6: a project's loopback host name cannot be its name. |
| `remo projects`, terminal counts, `host-info` `multiplexer=tmux` and `terminal_selection=1` | `providers/projects.py`, `models/host_info.py`, `remo-host.sh.j2`; specs 030 and 033 | FR-001 lists enabled projects through the host's project index; FR-002's "switched to tmux" is `HostInfo.multiplexer == "tmux"`. |
| SSH host trust for every connection remo makes, including cloud host-key bootstrap | `core/ssh.build_ssh_base_cmd`; #320, #324 | `remo ide` builds its forward with the same builder, so it inherits host-key checking; no new trust path. |
| Release readiness: planned capabilities are kept apart from current ones in the README | spec 034 FR-004 | The README keeps saying `remo ide` is planned until the slice that ships the command (plan, Delivery). |

**Rulings** (editorial; none changes the architecture the owner approved)

1. **FR-040, FR-046.** Spec 033 shipped the verbs; the extension uses
   `remo-term list`, `new`, `attach N --bare`, `end N` and `busy N` exactly as
   the remo-term contract defines them, and reads only `list` lines matching
   that contract's pattern.
2. **How remo works, "Downloaded binaries".** Amended below: Deacon is now
   verified, and this feature's downloads follow the same pattern.
3. **FR-021, FR-031 (new), User Story 4 scenario 6.** FR-031 was referenced
   but never written; it is added below. The editor's own folder is given to
   the container read-only by `<runtime> up --mount …,readonly`, which only
   Deacon accepts (spec 033 R4). With the reference runtime, `remo ide` refuses
   with a typed error that names the reason and the runtime switch; terminals
   over ssh are unaffected. A writable shared editor folder is not acceptable
   (one container could plant code in every project's editor). A per-container
   copy for the reference runtime is follow-up work (tasks.md, Deferred). The
   mounts are added by every `up` that can create or recreate an enabled
   project's container, including a rebuild started by `remo shell`, so a
   rebuild never drops them.
4. **FR-024 (amended).** Every `up` and `exec` the editor's launcher runs goes
   through `remo_prepare_runtime`: the spec 035 workspace-trust gate applies to
   the editor exactly as to a terminal.
5. **FR-020 (amended).** The marker prompt uses remo's shared confirmation:
   end of input is "no", and only `--yes` or an answer creates the marker.
6. **FR-016 (amended).** The loopback host name of a project is derived, not
   its name: `p<12 lowercase hex of SHA-256 of the project name>.<host id>.localhost`,
   where the host id (`h<10 lowercase hex>`) is drawn at random by the door
   on its first start and kept on the host, so every workstation sees the
   same one whatever it calls the host. The door keeps the reverse map;
   nothing from a Host header becomes a path.
7. **FR-019 (amended, design detail of the owner's OQ-3 decision).** A check
   made by the helper before Caddy connects to a path in a folder the
   container can write is a race a hostile container can win (it swaps the
   socket for a link between the check and the connect). The launcher therefore
   *adopts* the editor's socket: after `lstat` shows a socket owned by the
   remo user and not a link, it renames it (rename never follows a link) into
   a host-only 0700 folder the container cannot see; Caddy connects only there,
   and the helper repeats the `lstat` check on every request. **Tested**
   (2026-12-15, code-server 4.150.0 on x86_64 Linux): code-server kept serving
   (HTTP 200) through its socket after the file was renamed to another folder.
8. **Evidence, deacon settings fragment.** Spec 033 adds its mount with `up
   --mount` rather than a configuration fragment, which sidesteps the Deacon
   0.5.0 `exec --workspace-folder` problem with `~/.deacon/settings.json`. This
   feature does the same; no fragment and no `--merge-config` are used.
   Validation item 2 is amended accordingly.
9. **Versions.** code-server's current release is 4.150.0 (2026-12-15; the
   explorations used 4.146.0); Caddy 2.11.9 is still current. The pinned
   SHA-256 values must be computed from the GitHub release assets; that is a
   task of its own (tasks.md), and the installer refuses to run while any pin is
   unset.

**Dependencies still verified good** (2026-12-15, `main` at `bc1c32a`):
`core/host_access.py` (`SshAccess.supports_tunnels()` true, `LocalAccess`
false); `core/ssh.shell_connect` `-L` handling; `descriptor.connection.pre_connect_hook`
and `proxy_hook` (EC2); `core/ssh.probe_host_tools` and `HostInfo`;
`remo-host capabilities --json` (protocol 1, additive operations);
`remo_stop_rule_check` and the keep-running markers; `remo-term` exit statuses
(0, 1, 2, 3, 4, 5, 6); `docs/web-session-interface.md` and `README.md` still
announce `remo ide` as planned; no `ide` or `open` command exists
(`cli/main.py`); nothing of this feature is built yet (no `code-server`,
`caddy` or `.remo-ide` anywhere outside this spec).

### Session 2026-12-15 (owner decisions)

- **OQ-2 (local hosts)**: accepted as recommended. A loopback (127.0.0.1) door
  on Linux and macOS local hosts, with a loopback port published by the
  container on macOS, behind the door. A local host reached over ssh from
  another workstation uses the socket as any remote host does.
- **OQ-7 (editor)**: accepted as recommended. code-server with Open VSX,
  pinned per architecture with SHA-256 committed.
- **OQ-3 (proxy)**: Caddy (pinned with digests, FR-060) as the door, plus a
  small remo-owned helper called through Caddy's `forward_auth` for the two
  checks static Caddy cannot do: the single-use, 120-second login link
  (FR-012) and refusing anything in a project's socket folder that is not a
  socket, including symbolic links (FR-019). A gate in front of code-server is
  required regardless: code-server's own password would live inside the
  container; it has no one-time link; one door routes many containers with
  per-project origins (FR-016); and the socket-folder check must run on the
  host.

### Session 2026-12-15 (clarify, answers chosen by the pipeline)

The owner was not available interactively; each answer is the recommended
option, encoded below.

- Q: How does a browser log in when `remo ide` runs with `--no-open`? → A: No
  login link is minted with `--no-open`; the printed address (never a
  secret) works only in a browser that already holds that project's door
  cookie, and the command says so. (FR-005, FR-012)
- Q: Does one browser login open every project on the host, or does each
  project need its own? → A: Each project origin gets its own cookie, from
  its own login link minted by a `remo ide -p PROJECT` run; a cookie for one
  project never opens another (FR-016). The door, the forward and the host
  login are shared. (User Story 1 scenario 3, FR-013, FR-017)
- Q: Is the editor for a project without a dev container part of this
  feature? → A: Yes: it runs on the host as the remo user, from the host's
  editor folder, on a socket in the project's socket folder, behind the same
  door, with the host-side terminals of spec 033; nothing is mounted. (Edge
  Cases, FR-021)
- Q: Should remo cap the number of editors running at once on a host? → A:
  No cap beyond one editor per project; the idle stop (FR-052) and
  `remo ide HOST --stop` bound the cost, and `remo ide` prints how many
  editors are running on the host. (FR-052, SC-009)
- Q: How long does the editor wait with no browser connected before it
  stops? → A: 30 minutes (code-server's idle timeout, 1800 seconds). (FR-052)

### Session 2026-12-17 (reconciliation for slices 2 and 3)

Editorial only: no requirement changes force. Anchors the tasks and contracts
rely on were re-read against `main` at `307cfda` (specs 035 to 041 landed since
slice 1). The anchors held: `remo_prepare_runtime` (035) still gates every
host-side run of workspace content; `core/output.confirm(yes_flag=)` declines
on end of input and `tests/unit/test_confirm_audit.py` pins every call site
(039), so `remo ide` has exactly one pinned site; `--json` prints one document
and warnings go to stderr (039); loopback-only forwards and the SSH argv
builder (`build_ssh_base_cmd`, `TUNNEL_BIND_ADDRESS`) are shared with `remo
shell -L` (037); `capabilities` stays protocol 1 and additive (033, 041); the
support matrix and the docs tests (040) now require an honest row and a link
check; `projects move` (041) retires a source folder with its own host verbs.

**Drift found, and how it was settled**

- The `ide` key and six `ide.*` operations are added to `capabilities`, only
  when everything the editor needs is installed on the host. Three additive
  host verbs beyond the contract (`ide.list`, `ide.status`, `ide.enable`)
  carry the per-project enablement prompt; protocol stays 1.
- The Caddyfile is rendered by Ansible (`Caddyfile`, and `Caddyfile.loopback`
  for local hosts, whose port is substituted by the launcher), not by the
  launcher as the data model said.
- Local hosts detect Caddy (`caddy >= 2.11`, recorded as `REMO_CADDY` in
  `local.env`); remo never installs it (FR-062). Without it the editor is
  unavailable there and nothing else changes.
- `remo ide HOST --stop` and `--logout` skip the pre-connect steps that would
  start a stopped instance.
- FR-002's pre-connect steps are shared code since #372: `remo shell`,
  `remo resume` and `remo ide` call `cli/preconnect.pre_connect` (instance
  auto-start through `core/start_consent`), and `remo ide`'s upgrade offer
  runs `cli/preconnect.upgrade_tools_reporting`, the upgrade and failure line
  `remo shell` uses. `remo ide` still offers the upgrade only when the host
  lacks the editor (its capability check), not on every version difference
  as `remo shell`'s `check_host_tools` does.
- `projects delete` calls `remo-ide forget`, and so does `projects move`'s
  retire step (spec 041 R5; resolved 2026-12-20, #371). The `.remo-ide`
  marker stays in the retired backup, so a restored backup is still enabled
  and starts from fresh editor data.

**Rulings** (questions the spec and contracts left open; each takes the most
conservative option consistent with the security requirements)

1. **Architectural: macOS local hosts.** The editor listens on the container's
   own loopback (`127.0.0.1:38517`) and a host-side relay (`remo_ide_bridge.py`,
   a unix socket in the door's host-only `upstream/` folder that runs the
   runtime's `exec` against a fixed command) connects the door to it. A
   published container port, as the open question OQ-2 phrased it, would let
   anything on the machine reach an editor started with authentication off,
   bypassing the door. The editor counts as started only once it answers an
   HTTP request through that relay (`remo_ide_bridge.py --probe`), within the
   start limit (60 s); a crashed or mute editor fails `open` with status 5 and
   mints no login (#374). Not verified on a Mac (T064).
2. **One door mode per host**: unix socket (remote) or loopback TCP (local),
   never both; a mismatch is refused (open exit status 16).
3. **Enablement** is the `.remo-ide` marker, created by the host's `enable`
   only after the person confirms in the CLI (and added to `.git/info/exclude`).
   Existing containers are recreated only with `--recreate`, with consent.
4. **State folders** under `~/.local/state/remo` must be mode 0700 owned by the
   user; a looser parent is refused with the fix in the message, which also
   blocks creating a terminal for a marked project until fixed.
5. **Delivery of the terminal extension** is the editor-data folder (offline
   vsix); the editor is a runtime `exec` session, so it is not a container
   entrypoint and the engine socket is never mounted.
6. **No `--json` on `remo ide`**: it is a foreground command; its machine
   surface is the host protocol.
7. **A supervisor killed with SIGKILL** (#373): each supervisor starts a
   watchdog in its own session that polls it every second; when the
   supervisor has ended without its clean-up (its pid file still names it),
   the watchdog, under the editor's lock, ends what it recorded in a
   host-private tree file (the editor's tree on the host, or the fixed
   in-container kill script through the runtime; the bridge; the sockets) and
   runs the stop rule. Should the watchdog die too, the project's next `open`
   or any `stop` does the same.
8. **Pins**: the code-server digests are committed but not yet compared with
   the publisher's; the owner does that before merge ([evidence](evidence.md)).

### Session 2026-12-22 (owner decisions: the workspace file and the browser)

Two owner requests, recorded here; the requirements they touch are amended
in place below.

**The project's workspace file.** A multi-repository dev container mounts
other repositories beside the project folder (for example the project at
`/workspaces/unified-workspace`, siblings at `/workspaces/hola`), so the
editor's Explorer, which opened the project folder, did not show them; the
project's own `*.code-workspace` file lists them. Decision: `remo ide` opens
the project's `*.code-workspace` file when there is **exactly one** at the
root of the project folder as the editor sees it (the container's workspace
folder, or the project folder for an editor on the host); with none it opens
the folder as before; with several it opens the folder and names them and
`--workspace FILE`. `--workspace FILE` (relative to the project root; no `.`,
`..` or empty part; a regular file, not a link, whose folder resolves inside
the root; ending `.code-workspace`) chooses one, and `--folder`
(`--no-workspace`) forces the folder. Seam: the editor is long-lived and
started once with the folder as its argument, so the choice rides the login
link instead: the host passes the editor's path to the door when it mints the
secret, and the door's 302 after a good login goes to `/?workspace=<path>`
(or `/?folder=`), code-server's own parameters, the path percent-encoded
whole. The browser supplies nothing: the login path, the cookie and every
door check are unchanged, and a link redeemed by an older running door helper
goes to `/` as before. The printed address carries the same parameter, so a
browser that already holds the cookie opens the same thing (FR-004).

**Choosing the browser, and printing the link (relaxes FR-004 and FR-012 at
the owner's request).** `--browser NAME` (or `REMO_BROWSER`; the flag wins)
opens the login link in that browser and never falls back to the default one:
an unknown browser is an error naming what was tried. On macOS `open -a NAME`
finds and starts the application, and the link is then handed to it through
`osascript` on stdin (`open location`, as Python's `webbrowser` does for the
default browser), so the secret is not on a command line (the request named
`open -a NAME URL`, which would put the link in `open`'s arguments, visible
to a process listing while it runs); elsewhere
`webbrowser.get(NAME)`, whose browser command line carries the link exactly as
the default browser's does today. `--print-link` prints the login link on
stdout, after the address, instead of opening a browser, so it can be pasted
into another one. Safeguards: it is opt-in only (no default, no environment
variable turns it on); it excludes `--no-open` and `--browser`; the link is
unchanged — single-use, for one project, refused after 120 seconds; one
warning line on stderr says whoever opens it first is logged in and when it
expires; without `--print-link` the secret is still never printed. No `--json`
key: `remo ide` has no `--json` (ruling 6 of 2026-12-17).

## Open Questions for the Owner

The spec is written with each recommendation in place; `/speckit-clarify`
records the answers. Closed: OQ-1 (answered by spec 033), OQ-4 and OQ-5 (no
Zellij), OQ-6 (no plain browser view, decided 2026-12-05). *(Amended
2026-12-15: OQ-2, OQ-3 and OQ-7 are answered by the owner; see Clarifications,
Session 2026-12-15 (owner decisions). The text below is kept as the record of
what was asked.)*

- **OQ-2: Local hosts.** On a local host there is no ssh connection to carry
  the browser to a unix socket, and a browser cannot open a unix socket
  itself. Accept a door on a loopback port (127.0.0.1) there, protected by the
  door's cookie and its host-name and origin checks? On macOS the engine runs
  containers in a Linux virtual machine, and its file sharing cannot carry a
  unix socket (**Inferred**), so the editor there would publish a loopback
  port from the container or be reached through an exec bridge.
  *Recommendation:* yes to the loopback door on Linux and macOS local hosts
  (a single-user desk machine), and a loopback port published by the
  container on macOS, behind the door. A local host reached over ssh from
  another workstation (spec 030) uses the socket as any remote host does.
- **OQ-3: Which proxy.** The door needs a reverse proxy with cookie checks,
  header rewriting, websockets, and a way to refuse a symbolic link where a
  socket should be (FR-019). *Recommendation:* Caddy, as tested, pinned with
  its digests committed in remo (FR-060). Revisit if the single-use login link
  (FR-012) or FR-019 proves impractical with it; the alternatives (the
  distribution's nginx; a purpose-built door shipped with remo's host
  scripts) are under [Dependencies](#dependencies-and-known-problems).
- **OQ-7: Which editor.** *Recommendation:* code-server with Open VSX, as
  tested (MIT licence, arm64 and x64 builds, socket listening, idle timeout).
  Microsoft's own `code serve-web` brings the full Microsoft marketplace
  (Pylance and the remote extensions) but downloads its server from Microsoft
  at run time and is licensed for one person's own use (**Read**);
  openvscode-server has had no release since 2026-02 (**Read**).

## User Scenarios & Testing *(mandatory)*

Every scenario is run by a person on a real remo host with a scratch project
named `ide-scratch` that has a dev container, never a project in daily use,
after spec 033 has shipped.

### User Story 1 - Open a project in the browser editor (Priority: P1)

A person runs one command on their workstation. It makes sure the dev
container, the editor inside it and the host's front door are running, opens a
forwarded port, and opens the browser on a single-use login link. The browser
shows the editor on the project, running inside the dev container.

**Why this priority**: it is the feature.

**Independent Test**: on a remote Linux remo host, run `remo ide <host> -p
ide-scratch`; the editor opens on the project; a terminal opened in it shows
the container's host name; a language server for the project's language
works.

**Acceptance Scenarios**:

1. **Given** the project is enabled (User Story 6) and nothing runs, **When**
   the person runs `remo ide <host> -p ide-scratch`, **Then** the dev
   container, the editor and the door start, and the browser shows the editor
   on the project within the time in SC-002.
2. **Given** the command is run again with everything up, **Then** nothing new
   is started on the host and the browser opens on the same editor
   (idempotent, constitution principle VII).
3. **Given** a second enabled project on the same host, **When** the person
   opens it, **Then** it uses the same door and the same browser login, and a
   second editor runs in that project's container; nothing new listens on the
   network. *(Clarified 2026-12-15: "the same browser login" means the same
   door and forward; the second project's origin gets its own cookie from the
   login link of its own `remo ide` run, FR-016.)*
4. **Given** the person closes the browser and stops the command, **Then** no
   terminal ends; the editor keeps running until its idle timeout (FR-052).
5. **Given** the browser is reloaded, **Then** the editor comes back with its
   open files and its terminals, without a new login.

---

### User Story 2 - The terminal panel is the session's terminals (Priority: P1)

The person sees in the editor's terminal panel exactly the terminals an ssh
client sees as tabs, can add one with "+", and finds them all when they come
back. Ending one from the trash ends it everywhere.

**Why this priority**: it is the owner's decision for the editor, and the
reason the editor needs no separate terminal model.

**Independent Test**: with terminals 1 and 2 opened over ssh, open the editor;
its panel shows "1" and "2"; press "+"; the ssh tab bar shows `1 2 3`; close
the browser; reopen the editor in a fresh browser profile; the panel shows
"1", "2", "3"; end "3" with the trash icon; the ssh tab bar drops it.

**Acceptance Scenarios**:

1. **Given** the session has terminals 1 and 2, **When** the editor opens,
   **Then** its panel shows one native terminal for each, named "1" and "2"
   (and their names when set), in order, each attached to that session
   terminal.
2. **Given** the editor is open, **When** the person presses "+", **Then** a new
   session terminal is created inside the dev container, it appears in the
   panel, and every ssh viewer's tab bar shows it within 2 seconds.
3. **Given** text is typed in the editor's terminal 2, **Then** an ssh viewer
   showing terminal 2 shows it, and the other way round.
4. **Given** the person closes the browser tab or the whole browser, **Then** no
   terminal ends and nothing changes in the ssh view.
5. **Given** the editor is reopened in a fresh browser profile, or after the
   editor server was restarted, **Then** the panel shows exactly the live
   terminals, in order, with no extra and no missing one; ten reloads in a row
   change nothing (no runaway, no stray empty terminal).
6. **Given** terminal 3 is at an idle prompt, **When** the person clicks its
   trash icon, **Then** terminal 3 ends at once on every surface.
7. **Given** terminal 3 runs a program (for example `htop` or Claude Code),
   **When** the person clicks its trash icon, **Then** the editor asks "End
   terminal 3 (htop) everywhere?" and ends it only on "yes"; on "no" the
   terminal stays and remains in the panel.
8. **Given** a terminal is ended elsewhere (its shell exits, or `Ctrl ]` then
   `x` over ssh), **Then** its tab closes in the editor within 2 seconds.
9. **Given** the person splits a terminal in the editor, **Then** the split is a
   new session terminal, visible over ssh; after a reload it is shown as its
   own tab (the split layout is not kept).
10. **Given** the person opened and closed the editor ten times, **Then** the
   number of viewers attached to each terminal is the same as with the editor
   open once (no viewers left behind by closed windows).
11. **Given** the editor's terminal shows tmux's tab bar or status line, **Then**
   that is a defect: editor viewers show neither (the editor has its own).
12. **Given** the session has no terminal, **When** the editor opens, **Then**
   the panel is hidden; opening it or pressing "+" creates terminal 1.

---

### User Story 3 - A terminal-only page (Priority: P2)

The person wants a browser page that is essentially just a terminal (the
owner's way of getting a plain terminal in a browser). They open the editor,
hide the side bars, and maximise the terminal panel, or move a terminal into
the editor area and hide everything else.

**Why this priority**: it replaces the separate terminal page the first
version of this spec planned, at no extra cost.

**What is known and what is not**:

- The editor has these layout controls: toggling the primary and secondary
  side bars, the activity bar and the status bar, maximising the panel,
  moving a terminal into the editor area, and a distraction-free mode. **Read**
  (VS Code documentation; code-server is built from it).
- Opening the editor straight into that layout is **not a requirement** (owner,
  2026-12-05): the person sets it with the editor's own controls.
- Whether the editor comes back in the layout last used for that project (side
  bars hidden, terminal panel maximised, which terminal had focus) is
  unknown. That the editor remembers its workbench layout per workspace is
  **Inferred** (not confirmed from documentation here). Where that memory lives
  decides whether it follows the person: in the browser's own storage it stays
  with that browser; on the server side it would follow them to another
  browser or device. **Untested.** Validation item 9 asks only whether this
  already works; nothing is built for it. If it does not carry across
  devices, the documentation says so and nothing more is asked.

**Honest costs** (stated once): it is the full editor, about 1.2 GiB of memory
for one open editor (**Tested**), so a small host or a phone is better served
by ssh; and the editor and the browser each keep a few keys (`F1` and `Ctrl P`
by the editor, **Tested**; `Ctrl W`, `Ctrl T`, `Ctrl N` by a normal browser
tab, **Inferred**).

**Independent Test**: in the editor, hide the side bars and maximise the panel;
the page shows the terminal and its tab strip only; reload; check whether the
layout is kept.

**Acceptance Scenarios**:

1. **Given** the editor is open, **When** the person hides the side bars and
   maximises the terminal panel, **Then** the page shows the session's
   terminals only, and typing reaches the terminal as in User Story 2.
2. **Given** that layout, **When** the person reloads, **Then** the terminals
   come back as in User Story 2. (Whether the layout itself comes back is only
   recorded, by validation item 9; it is not required.)
3. **Given** the documentation, **Then** it says how to get this page and which
   keys the editor and the browser keep, with the work-around once validated
   (an installed web app window, or `terminal.integrated.sendKeybindingsToShell`).

---

### User Story 4 - Nothing new is reachable, and the container stays contained (Priority: P1)

The person needs to know that putting the editor in the browser has not opened
the host to anyone else, and has not given the container a way onto the host.

**Why this priority**: the editor is a shell in the container with a web
server in front of it.

**Independent Test**: with the editor open, list the host's listening sockets
and probe the host from a second machine; check the socket modes, the cookie,
the login link's single use and the headers (FR-010 to FR-019); inspect the
container's mounts; then try the hostile steps below from inside the
container.

**Acceptance Scenarios**:

1. **Given** the editor is open on a remote host, **When** the host's TCP
   listeners are listed, **Then** nothing new listens: the door and the editor
   listen only on unix sockets.
2. **Given** a second machine on the host's network, **Then** it reaches
   neither the door, nor any editor, nor any terminal.
3. **Given** another account on the host, **When** it connects to the door's
   socket, **Then** the file's permissions refuse it.
4. **Given** a used login link, **When** it is opened again in any browser,
   **Then** the door refuses it.
5. **Given** a page from another origin in the same browser, **When** it tries
   to frame the editor or open its websocket, **Then** the browser or the door
   refuses.
6. **Given** the container's mounts are inspected, **Then** remo added only:
   spec 033's read-only tool mount, the read-only editor folder, the project's
   own socket folder and the project's own editor-data folder (FR-031); no
   host multiplexer socket and no engine socket.
7. **Given** a process in the container replaces its editor socket with a
   symbolic link to another socket on the host (the door's, the engine's),
   **When** the browser next requests that project, **Then** the door refuses
   to connect (FR-019).
8. **Given** a page served by project A's editor runs script, **When** it calls
   project B's routes, **Then** the browser does not send B's cookie and the
   door refuses (FR-016).

---

### User Story 5 - The container's life with the editor open (Priority: P1)

The person relies on spec 033's rule: the container stays up while any
terminal exists, and remo stops a container it started when the last terminal
has ended and nobody else uses it. An open editor is one more user; an editor
nobody looks at must not keep the container up for ever.

**Why this priority**: the editor is an exec session (**Tested**) and a large
process; it must neither stop a container under someone nor pin one forever.

**Independent Test**: the scenarios below, recording the container's state,
the editor's processes and the exec count.

**Acceptance Scenarios**:

1. **Given** the editor is open and the session has no terminal, **When** the
   last ssh viewer leaves, **Then** the container keeps running while the
   editor runs.
2. **Given** no browser has been connected to the editor for the idle time
   (FR-052), **Then** the editor stops, with its whole process group, and the
   launcher runs spec 033's check: the container stops only if no terminal
   exists and every other condition holds.
3. **Given** terminals exist when the editor stops, **Then** they keep running
   and the container stays up.
4. **Given** `remo ide <host> --stop`, **Then** the door and every editor on
   the host stop, with their process groups; no terminal ends; then each
   project's check runs.
5. **Given** either keep-running marker, **Then** the result is spec 033's.

---

### User Story 6 - Turn the editor on for one project (Priority: P2)

The editor is opt-in per project at first: a marker file in the project folder,
like `.devcontainer-keep-running`. The first `remo ide` for a project asks
before creating it, because enabling the editor recreates the container once
to add its mounts.

**Why this priority**: it keeps the exposure small while the feature is new,
and matches the owner's direction (per project first, host-wide later).

**Independent Test**: on a host with two projects, enable one; the door serves
the enabled one and refuses the other.

**Acceptance Scenarios**:

1. **Given** a project without the marker, **When** the person runs `remo ide`
   in a terminal, **Then** it says that enabling the editor recreates the
   container once (and, when terminals exist, that this ends them, naming how
   many), asks, creates the marker only on "yes", and otherwise changes
   nothing.
2. **Given** no terminal to ask in, **When** the command runs without `--yes`,
   **Then** it stops with a message naming the exact enabling command.
3. **Given** one project enabled and one not, **When** the browser asks the door
   for the other, **Then** the door refuses it.
4. **Given** the marker is removed, **When** the browser next asks for that
   project, **Then** the door refuses it; running terminals are untouched.

---

### User Story 7 - Stop the browser parts and log out (Priority: P3)

The person can stop the door and the editors on a host with one command, and
invalidate every browser login on that host, for example after using a
borrowed machine.

**Acceptance Scenarios**:

1. **Given** the door and editors run, **When** the person runs `remo ide <host>
   --stop`, **Then** they stop (User Story 5, scenario 4).
2. **Given** a browser holding a door cookie, **When** the person runs `remo ide
   <host> --logout`, **Then** that cookie no longer opens anything on that
   host, and the next `remo ide` issues a new one.

---

### Edge Cases

- **The ssh server forbids forwarding** (`AllowStreamLocalForwarding no`,
  `AllowTcpForwarding no`, `DisableForwarding yes`): remo never changes those
  settings; `remo ide` detects the refused forward and names the setting.
- **The workstation's port is taken**: `remo ide` picks a free loopback port,
  or uses `--port` and refuses one in use, as `remo shell -L` does.
- **Two remo hosts in one browser.** Browsers scope cookies by host name, not
  port, so doors on `127.0.0.1:<p1>` and `127.0.0.1:<p2>` see each other's
  cookies. Each door's cookie name is unique to its host, every door rejects a
  foreign `Origin` (FR-016), and each host and project gets its own loopback
  host name (FR-016; validation item 6).
- **Images the editor cannot run in.** code-server needs glibc 2.28 or later
  (**Read**); in an Alpine (musl) image `remo ide` refuses with a message
  naming the reason; terminals over ssh are unaffected.
- **Projects without a dev container.** The editor would run on the host as the
  remo user, on a socket in the project's socket folder, with the host-side
  terminals of spec 033 (**Inferred**). Its language tooling is then the
  host's. *(Clarified 2026-12-15: in scope; see FR-021.)*
- **The dev container fails to start**: `remo ide` shows the runtime's error and
  the log location, and starts nothing else.
- **No container engine running**: as `remo shell`, `remo ide` says how to start
  it, and opens nothing.
- **The marker created from inside the container.** The marker lives in the
  project folder, which the container can write, so a process in the container
  can enable the editor for its own project. That exposes nothing beyond the
  door, which still gates every request.
- **A project that mounts the engine socket itself.** That is the project's
  choice and predates this feature; `remo ide` warns when the running
  container holds the engine socket or a host multiplexer's socket folder
  (FR-018).
- **EC2 hosts reached through AWS Systems Manager.** Port forwarding rides the
  same ssh connection, which uses a proxy command there; expected to work
  (**Inferred**, validation item 1). The SSM connector (`remo connector`) is
  not a way in for this feature.
- **The editor's own features that would bypass the model.** Its built-in
  terminal profiles (a plain shell in the container, not a session terminal)
  are hidden by the injected settings, so "+" always means a session terminal.
- **Two editors on one project** (two browsers): both show the same terminals;
  "+" in one appears in the other within 2 seconds (**Inferred**: the 2-second
  sync ran for one editor).
- **Different sizes.** An editor and an ssh client on one terminal follow spec
  033: the terminal takes the size of whoever typed last. A newly opened editor
  that has not typed shows a full-screen program wrapped until it types once
  (**Tested** with zmx); the extension may send one harmless resize to fix it
  (**Inferred**).

## Requirements *(mandatory)*

### Functional Requirements

**The command**

- **FR-001**: remo MUST provide `remo ide [HOST] [-p PROJECT]`. HOST resolves
  exactly as in `remo shell`; without `-p` it lists the host's enabled
  projects and asks which one.
- **FR-002**: Before connecting, `remo ide` MUST run the same pre-connect steps
  as `remo shell` (the provider's pre-connect hook and the host-scripts version
  check with its upgrade offer). A host whose scripts do not advertise the
  editor operation in `remo-host capabilities`, or have not switched to tmux
  (spec 033), MUST be treated as needing an upgrade.
- **FR-003**: `remo ide` MUST, in one call to the host, make sure each of these
  is running, starting only what is not: the dev container (with the mounts of
  FR-031), the project's editor (through its launcher, FR-051) and the door. It
  MUST NOT create a terminal (User Story 2, scenario 12). A second run with
  everything up MUST start nothing (principle VII).
- **FR-004**: `remo ide` MUST then forward a free workstation loopback port to
  the door and open the default browser on a login link (FR-012). It MUST print
  the address without the secret.
  *(Amended 2026-12-22, owner decision: `--browser NAME`/`REMO_BROWSER` opens
  the link in that browser instead, with no fallback; `--print-link` prints the
  link instead of opening a browser, opt-in only. The address may carry
  code-server's `?workspace=`/`?folder=` parameter when one is chosen.)*
- **FR-005**: `remo ide` MUST keep the forward open in the foreground until
  interrupted, saying so, and MUST support `--no-open` and `--port PORT`.
  *(Clarified 2026-12-15: with `--no-open` no login link is minted; the
  printed address opens the editor only in a browser that already holds that
  project's cookie, and the command says so.)*
- **FR-006**: `remo ide HOST --stop` MUST stop the door and every editor on that
  host and nothing else; `remo ide HOST --logout` MUST invalidate every door
  cookie issued on that host.
- **FR-007**: Every failure MUST raise remo's typed errors with an actionable
  message (principle III): forwarding refused (naming the ssh setting), host
  scripts too old (naming the upgrade command), image unsupported (naming the
  reason), door or editor failed to start (naming the log file on the host),
  project not enabled (naming the enabling command).

**The front door**

- **FR-010**: On every remote host the door MUST listen only on a unix socket,
  never on a TCP port. On a local host it MUST listen only on a loopback port
  (127.0.0.1) (OQ-2). *(Amended 2026-12-15: OQ-2 answered as recommended; on
  a local macOS host the editor publishes a loopback port from the container,
  reached only through the door.)*
- **FR-011**: The door's socket MUST be mode 0600, owned by the remo user, in a
  folder of mode 0700 owned by the remo user, under the remo user's home. The
  door MUST refuse to start if the folder exists with another owner or wider
  permissions.
- **FR-012**: The login link's secret MUST be random (at least 128 bits), issued
  for one `remo ide` run, accepted at most once, and refused after 120 seconds.
  It MUST NOT be written to the host's logs, to remo's output, or to the
  workstation's disk.
  *(Amended 2026-12-22, owner decision: except on stdout when the person runs
  `remo ide --print-link`, which also warns on stderr that whoever opens the
  link first is logged in and that it expires after 120 seconds.)*
- **FR-013**: The door cookie MUST be `HttpOnly` and `SameSite=Strict`, MUST
  carry a name unique to the host, and MUST last at most 30 days. Its secret
  MUST be stored on the host only in a file of mode 0600 in the folder of
  FR-011. `--logout` replaces it.
- **FR-014**: Every request without a valid cookie MUST get 401, except the
  login path. A wrong or used login secret MUST get 403.
- **FR-015**: The door MUST reject any request whose `Host` header is not one it
  was opened on.
- **FR-016**: Each enabled project MUST be served under its own loopback host
  name (for example `<project>.<host-id>.localhost`, chosen after validation
  item 6), with its own cookie scope, so script served by one project's editor
  cannot use another project's routes. The door MUST reject every websocket
  upgrade, and every request that changes state, whose `Origin` is not exactly
  that project's own origin. *(Amended 2026-12-15, reconciliation ruling 6:
  the label is derived, `p<12 hex of SHA-256 of the project name>`, because a
  project name may hold characters a host name cannot; the host id is a
  random value the door keeps on the host.)*
- **FR-017**: The door's routes MUST be only: the login path, an index of the
  host's enabled projects, and each enabled project's editor. Pages MUST be
  framable only by their own origin.
- **FR-018**: remo MUST NOT give any dev container a host multiplexer's socket
  or socket folder, or the container engine's socket, by any mount, variable or
  configuration it adds, and MUST NOT run a multiplexer client on the host
  against a socket a container controls (spec 033). `remo ide` SHOULD warn
  when the running container has the engine socket or a host socket folder
  mounted by the project's own configuration.
- **FR-019**: The door MUST connect to a project's editor only through that
  project's socket folder, and MUST NOT follow a symbolic link or connect to
  anything there that is not a socket (the folder is writable from inside the
  container). The door MUST log each refused request (status and path, never a
  secret or cookie) to a file readable only by the remo user. *(Amended
  2026-12-15, reconciliation ruling 7, implementing the owner's OQ-3 decision:
  the launcher adopts the editor's socket by renaming it, after an `lstat`
  check, into a host-only 0700 folder; the door connects only to the adopted
  socket, and the helper refuses any request whose adopted path is not a
  socket owned by the remo user or is a link.)*

**The editor**

- **FR-020**: The editor MUST be enabled per project by a marker file
  `<project>/.remo-ide`; `remo ide` MUST ask before creating it, accept
  `--yes`, and otherwise refuse with the enabling command. remo SHOULD add the
  marker's name to the repository's local exclude file. A host-wide switch is a
  later change. *(Amended 2026-12-15, reconciliation ruling 5: the question
  uses remo's shared confirmation, so end of input is "no" (spec 035 FR-002).)*
- **FR-021**: The editor MUST run inside the project's dev container, as the
  container's user, from the read-only editor folder, listening only on a unix
  socket (mode 0600) in the project's socket folder, with its own login off
  (the socket's permissions and the door are the gate). *(Clarified
  2026-12-15: a project without a dev container is in scope; its editor runs
  on the host as the remo user from the host's editor folder, on a socket in
  the project's socket folder, behind the same door, with nothing mounted.
  The container's user MUST have the remo user's uid, since the door reaches a
  0600 socket; `remo ide` refuses otherwise, naming the reason.)*
- **FR-022**: Nothing in the project's files or image may change to bring the
  editor in.
- **FR-023**: The editor's settings MUST be injected by remo, not taken from the
  project: the extension's terminal profile as the default
  (`terminal.integrated.defaultProfile.linux`), `hideOnStartup: "whenEmpty"`,
  `showExitAlert: false`, the editor's own terminal profiles hidden, and the AI
  chat panel off (`chat.disableAIFeatures`). The person's own settings and
  extensions MUST persist across container rebuilds, in a per-project
  editor-data folder on the host (never shared between projects, so one
  container cannot plant an extension in another).
- **FR-024**: Neither the door nor the editor may call the container engine.
  The only container access from the host is the devcontainer runtime's `exec`
  with fixed arguments. *(Amended 2026-12-15, reconciliation ruling 4: every
  `up` and `exec` the launcher runs goes through `remo_prepare_runtime`, so
  the workspace-trust gate of spec 035 applies to the editor.)*

**The container's mounts** *(added 2026-12-15, reconciliation ruling 3: FR-003
and User Story 4 referred to FR-031, which had not been written)*

- **FR-031**: For a project with the marker, remo MUST add exactly these
  mounts, and only when it creates or recreates the container (`up` with
  `--mount`, never a configuration file of the project): spec 033's read-only
  tools folder; the read-only editor folder of the pinned code-server version;
  the project's own socket folder (read-write); and the project's own
  editor-data folder (read-write). Every `up` remo runs that can create or
  recreate that project's container MUST add them, so a rebuild through
  `remo shell` keeps them. A runtime that cannot add a read-only mount (the
  reference Dev Containers CLI 0.92.0) MUST be refused by `remo ide` with a
  typed error naming the reason and the runtime switch.

**The terminal panel (the editor extension)**

- **FR-040**: remo MUST ship an editor extension that makes the terminal panel
  the list of the session's terminals, using only spec 033's `remo-term`
  (`list`, `new`, `attach N`, `end N`, `busy N`). Every viewer it starts runs
  inside the container.
- **FR-041**: On open, the extension MUST show one native terminal per live
  session terminal, in number order, named by number and name, and keep the
  panel in step with the session within 2 seconds (created and ended
  terminals, names).
- **FR-042**: "+" (and split) MUST create a new session terminal through
  `remo-term new`.
- **FR-043**: The extension's terminals MUST be transient, so the editor's own
  terminal persistence never revives them by itself; the extension alone
  restores them.
- **FR-044**: The trash icon (and "Kill Terminal") MUST end that session terminal
  everywhere; when `remo-term busy N` says a program other than the shell is
  running, the extension MUST ask first, naming the program. Closing a window,
  a tab or the browser MUST end no terminal.
- **FR-045**: When it is deactivated (window closed, reload), the extension MUST
  end the viewers it started, never the terminals, so closed windows leave no
  viewers behind.
- **FR-046**: Editor viewers MUST attach with tmux's status area off (no tab bar,
  no status bar).
- **FR-047**: The extension MUST be installed offline from a file shipped with
  remo; it MUST NOT be fetched from a marketplace at run time.

**The editor's life and the stop rule**

- **FR-050**: The stop rule MUST be spec 033's (today's rule plus "no terminal
  exists"), with no editor-specific exception: the running editor counts as an
  exec session, so the container stays up while it runs.
- **FR-051**: The editor MUST be started by a remo launcher that, when the editor
  exits for any reason, ends its whole process group and then runs spec 033's
  check.
- **FR-052**: The editor MUST stop after an idle time with no browser connected
  (code-server's idle timeout; 30 minutes unless the plan finds a reason
  otherwise), so an editor nobody looks at does not keep the container up.
  *(Clarified 2026-12-15: 30 minutes, 1800 seconds; no cap on the number of
  editors beyond one per project; `remo ide` prints how many run on the host.)*

**Installing the parts**

- **FR-060**: On hosts remo configures, the editor (code-server, one pinned
  version per architecture) and the proxy MUST each be downloaded at a pinned
  version, checked against a SHA-256 committed in remo's repository (not one
  fetched beside the download), and installed only on a match; a mismatch MUST
  fail the run naming both digests. The play MUST be idempotent.
- **FR-061**: Each editor version MUST be installed in its own folder; an
  upgrade MUST NOT replace the folder a running editor uses.
- **FR-062**: On local hosts the proxy is a detected prerequisite; the editor
  (a Linux build that runs in containers) follows spec 033's OQ-3 answer for
  container-side tools.
- **FR-063**: Everything new on the host MUST be rendered from the shared
  host-scripts tasks (`roles/user_setup/tasks/host_scripts.yml`), and work with
  bash 4 or later and BSD userland on macOS.

**Host types**

- **FR-070**: Nothing in this feature may depend on the provider type
  (principle II). The only differences are the transport (ssh forwarding to a
  socket, or a loopback port on a local host) and, on macOS, how the door
  reaches the editor (OQ-2).

**Documentation**

- **FR-080**: `README.md`, `docs/local.md` and the per-provider docs MUST describe
  `remo ide`, the marker, what it exposes and what it does not, the terminal
  panel, the terminal-only layout (User Story 3), the keys the editor and the
  browser keep, the memory cost, and how to stop and log out, in the same
  change as the code (principle VIII). `docs/web-session-interface.md` MUST
  point to it.

### Expected support by host type

| Remo host | Expected to work | Not tested yet |
| --- | --- | --- |
| Hetzner server, EC2 instance, host added over ssh (Linux) | Yes: door on a socket, ssh forwarding, editor in the container (**Inferred**) | everything on a real host; ssh forwarding to a socket; EC2 through the Systems Manager proxy; x64 |
| Incus or Proxmox container or virtual machine | Yes, with nested Docker for the mounts and the socket folder (**Inferred**) | a socket created in a nested container reached from the host |
| Local Linux host | Yes, with a loopback door (OQ-2) (**Inferred**) | the loopback door |
| Local macOS host | Yes, with a loopback door and a loopback port published by the container (OQ-2) (**Inferred**) | everything: no macOS run so far |
| Local host reached over ssh from another workstation (spec 030) | As a remote host (**Inferred**) | as above |
| Hosts using rootless Podman | As spec 033, plus the socket folder's ownership under user-namespace mapping (**Inferred**) | not run |

### Key Entities

- **Front door**: one per remo host; socket (remote) or loopback port (local);
  one loopback host name per enabled project; a cookie secret; a log of
  refusals.
- **Login link**: one per `remo ide` run; single use; expires in 120 seconds.
- **Door cookie**: per browser, host and project origin; at most 30 days;
  revoked by `--logout`.
- **Editor**: one per enabled project with the editor open; inside the dev
  container; a socket in the project's socket folder; started by the launcher;
  stops when idle.
- **Editor extension**: shipped with remo; maps native terminals to session
  terminals through `remo-term`.
- **Socket folder** and **editor-data folder**: per project, on the host,
  mounted into that project's container only.
- **Enable marker**: `<project>/.remo-ide`.

## Success Criteria *(mandatory)*

Checked by a person on real remo hosts, once on a virtual machine type (Hetzner
or EC2) and once on an Incus or Proxmox container, with `ide-scratch`, never a
project in daily use.

### Measurable Outcomes

- **SC-001**: From `remo ide <host> -p ide-scratch`, the editor opens on the
  project and a terminal in its panel reports the container's host name.
- **SC-002**: With the container and editor already running, the browser shows
  the workbench within 5 seconds of the command starting (the explorations
  measured 0.9 to 1.5 seconds without ssh).
- **SC-003**: The editor's panel and the ssh tab bar list the same terminals at
  all times, within 2 seconds of any change on either side.
- **SC-004**: Ten reloads and ten fresh-profile openings show exactly the live
  terminals each time; the viewer count per terminal afterwards equals the
  count with one editor open.
- **SC-005**: With the editor open on a remote host, the host's TCP listeners
  are the same as before; from a second machine nothing new can be reached;
  the door's socket is mode 0600 in a 0700 folder.
- **SC-006**: A used or 120-second-old login link is refused; a request without
  the cookie gets 401; a websocket from another origin, including another
  project's, is refused; a symbolic link in a socket folder is refused.
- **SC-007**: Every scenario of User Story 5 gives the container state spec
  033's rule says, with the editor stopped within 1 minute of its idle time.
- **SC-008**: Running `remo ide` a second time starts no new process on the host.
- **SC-009**: The door adds no more than 64 MB of memory on the host (about
  22 MB measured); the editor's memory per project is measured on each host
  type and documented (about 1.2 GiB measured).
- **SC-010**: `remo ide <host> --stop` leaves no door socket and no editor
  process, and every terminal is in the state it was before.

## Validation Before Planning Commits

Spec 033 and its real-host validation (ssh, tabs and Claude Code) come first.
When this step starts, its plan's first task runs these on real hosts with the
scratch project and records each result in `research.md`; any failure goes
back to the owner before implementation goes further.

1. ssh forwarding from a workstation port to the door's socket on a real host,
   including EC2 through its proxy command.
2. code-server inside the dev container from the read-only folder, on x64 and
   arm64, through `deacon exec`, with the fragment passed on the command line;
   repeat the deacon 0.5.0 `exec --workspace-folder` check. *(Amended
   2026-12-15, reconciliation ruling 8: with the mounts added by `up --mount`,
   not a fragment.)*
3. Every editor-extension behaviour of User Story 2, with tmux behind
   `remo-term` (the explorations ran them with zmx), including clicking the
   trash icon itself and the busy confirmation (designed, not built).
4. A single-use, 120-second login link with the chosen proxy (decides OQ-3).
5. The door refusing a symbolic link in a socket folder (FR-019).
6. Per-project loopback host names (`<project>.<host-id>.localhost`) for cookie
   and origin isolation in Chrome, Firefox and Safari.
7. Which keys reach a terminal in a browser tab and in an installed web app
   window, including `Ctrl ]`.
8. The socket folder across nested Docker on an Incus or Proxmox host; a local
   Linux host; a local macOS host (OQ-2); rootless Podman.
9. *(Low priority; only if already supported, build nothing for it.)* When a
   person reopens the editor for a project, does it come back in the layout
   they last used for that project (side bars hidden, terminal maximised, which
   terminal had focus)? Same browser after a reload; same browser after the
   editor server restarted; a different browser or device. Record where the
   editor keeps that memory (browser storage or server side).
10. The Claude Code extension in code-server (optional; it is on Open VSX,
    **Read**).
11. Memory with one language server running, on the smallest host size the
    owner uses.

## Dependencies and Known Problems

- **Spec 033** must ship first: terminals, `remo-term`, the stop rule, the tool
  mount.
- **code-server 4.146.0** (MIT, Open VSX) *(Amended 2026-12-15: 4.150.0 is
  current; chosen by the owner, OQ-7)*, pinned per architecture with its
  SHA-256 committed (the exploration's download matched GitHub's asset digest,
  **Tested**). Needs glibc 2.28 or later (**Read**). About 1.2 GiB per open
  editor (**Tested**).
- **The proxy.** Caddy 2.11.9 worked (**Tested**), installed pinned with its
  digests (FR-060). *(Amended 2026-12-15: chosen by the owner (OQ-3), with a
  remo-owned helper behind `forward_auth` for FR-012 and FR-019.)* Alternatives, not tested: the distribution's nginx package
  (signed by the distribution, but a different configuration per distribution
  and a separate install on macOS); a purpose-built door shipped with remo's
  host scripts (smallest, but remo would own security-critical code). A static
  Caddy configuration cannot by itself make a login link single-use; that
  needs a reload after use or a small helper (validation item 4).
- **The devcontainer runtime** adds mounts without editing the project:
  deacon's configuration fragment (**Tested**; the 0.5.0 `exec` failure with
  the settings file is a dependency, **Tested**), the reference tool's `up
  --mount` (**Read**). Enabling the editor for a running container recreates
  it once.
- **OpenSSH** forwarding to a unix socket (OpenSSH 6.7 and later, **Read**),
  allowed by the host's ssh server (allowed by default).
- **remo-host protocol**: a new operation advertised in `remo-host
  capabilities` (additive; protocol version 1 unchanged).
- **The deprecated web console** stays as it is; this feature does not depend
  on it.
- **No separate plain browser view** and no web terminal program: none is a
  dependency (decided 2026-12-05).

## Assumptions

- The person can already reach the host with `remo shell`; `remo ide` adds no
  new way to authenticate to the host.
- One remo user per host; the door serves that user only.
- The workstation's browser is a current Chrome, Firefox or Safari.
- The door may keep running when no browser is attached; it is small (SC-009)
  and `--stop` ends it. Editors stop by themselves when idle.
- Terminals of a dev-container project already run inside the dev container
  (spec 033); this feature adds no new way into the container beyond the
  editor itself, which runs there as the container's user.

## Later: `remo fork` (out of scope for this spec)

Its own spec, after this one. What the first exploration established is kept
here so it is not lost.

- **Shape**: `remo fork <project> [name]` creates a git worktree with
  `--relative-paths`, its own dev container (`deacon up
  --mount-git-worktree-common-dir`), and its own remo session
  `<project>@<name>` with its own terminals, listed in the project index so
  `remo shell -p` and the door see it. `remo fork --done` removes the container
  and the worktree. A new terminal is still a shell in the same container; a
  fork is the separate, explicit action for parallel agents or throwaway
  experiments.
- **Established**: git inside the container worked only with relative-path
  worktrees plus `--mount-git-worktree-common-dir` (**Tested**); each fork's
  container came up in 0.7 to 2.3 seconds from a cached image (**Tested**);
  the session bookkeeping already keys on the project folder, so the stop rule
  works per fork (**Read**).
- **Rules**: share package caches (uv, pnpm, cargo) through the same deacon
  fragment; never clone `.venv` (virtual environments record absolute paths,
  **Inferred**); a fork publishes no fixed ports (two forks would collide),
  using deacon's automatic forwarding or none.

## What This Supersedes

- The first version of this spec (2026-12-03), whose step 1 was a terminal page
  through Zellij's web client. Zellij is gone (spec 033) and the owner does not
  want a separate plain view; the editor is the browser view.
- An earlier trial, kept on a branch outside this repository, ran code-server
  inside the dev container with tmux terminals of its own, a published
  loopback port and a password per project. Its terminals were separate from
  the remo session, and each project needed its own port and password. This
  feature replaces it; it will not be merged.
