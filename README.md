<p align="center"><img src="remo.svg" alt="remo" width="420"></p>

# Remo

Remo manages persistent development sessions on machines you control. Run a
project locally, connect to an existing host over SSH, or provision a host
with a supported provider. Projects can use Dev Containers, and work can
continue while your terminal is disconnected. Remo itself requires no hosted
account.

Each project keeps one tmux session that can hold several terminals, and
survives disconnects. `remo ide` opens a project's browser editor, running
inside its Dev Container ([Browser editor](#browser-editor)). The older browser
[web console](docs/web-session-interface.md) is deprecated and frozen.

**New here?** [Getting started](docs/getting-started.md) goes from install to a
running session. What runs where, and how well it is tested:
[support matrix](docs/support-matrix.md). Day-two operation (trust, backups,
upgrades, teardown): [operator handbook](docs/operator-handbook.md). Scripting
remo: [automation](docs/automation.md) (streams, JSON, exit codes). What keeps
costing money on cloud hosts: [costs](docs/costs.md).

## Installation

This README describes `main`. Published builds may lag features documented
here. The latest stable release at the time of this update is `v4.4.2`, which
predates the manifest-based installer. See the [latest stable release](https://github.com/get2knowio/remo/releases/latest)
for its available assets, [Pre-release builds](#pre-release-builds) to evaluate a
published candidate, or [Other ways](#other-ways) to run from source.

Once a stable release includes a manifest, install it from GitHub Releases.

```bash
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh | bash
```

The installer reads the release's `manifest.json`, downloads the wheels it
lists, verifies each SHA-256, and installs from those verified files with
`uv` or `pipx` (it installs `uv` if you have neither). It also detects old
git-based installs and offers to set up shell completion.

Add what you want with `--with`: the `web` console (deprecated) and/or any provider plugin
the release ships (`ec2`, `hetzner`):

```bash
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh \
  | bash -s -- --with ec2,web
```

Nothing is installed silently: it prints what it is about to run, and
`--dry-run` prints it without running anything. The full guide (channels,
checksums, attestations, switching from a PyPI install) is
[docs/install.md](docs/install.md). How releases are published and how to verify
a download yourself is in [SECURITY.md](SECURITY.md#how-to-verify-a-release).

**Re-running is additive.** What a previous run installed is recorded in
`~/.config/remo/install.json` and kept; `--with` adds to it and `--without`
removes from it. It reports what changed (`Updated remo-cli: 4.3.6 -> 5.0.0`),
or says so plainly when you are already current.

### Keeping remo up to date

```bash
remo self-update            # move to the newest release on your channel, same set
remo self-update --check    # only say whether one exists
remo self-update --yes      # skip the confirmation prompt
```

`self-update` fetches the installer from the release it is moving to and re-runs
it with what you already have installed. Remo also tells you after a command when
a newer release exists.

### Other ways

- **From source** (contributors): `git clone https://github.com/get2knowio/remo.git`,
  then `uv sync --all-extras` and `uv run remo --help`.
- **Not PyPI.** remo is distributed only through GitHub Releases; PyPI no
  longer receives remo releases of any kind.

#### Switching from a PyPI install

Earlier versions of `remo-cli` were published on PyPI. The last of them stays
there, frozen — it will never be updated, so `uv tool upgrade remo-cli` or
`pipx upgrade remo-cli` will never find a newer remo. Once a stable release
includes a manifest, run the installer once to switch. Subsequent updates use
`remo self-update`.

```bash
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh | bash
```

A PyPI install of remo tells you this itself when a newer GitHub release exists.
[docs/install.md](docs/install.md#switching-from-a-pypi-install) has the details.

Plain `pip install` is deliberately not used by the installer: on distributions
that mark their Python externally-managed (PEP 668: Ubuntu 24.04, Debian 12,
Fedora 38+) it refuses outright. `uv tool` and `pipx` give the CLI its own
environment.

Ansible collections required by the provider playbooks install automatically the
first time you run a provider command (e.g. `remo incus create`); no separate
setup step is needed.

### Installer options

Pass options after `--`, which is how arguments reach a script piped into
`bash`:

```bash
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh | bash -s -- --help
```

| Option | What it does |
|--------|--------------|
| `--version <version>` | Install an exact release (`5.0.0`). A pre-release version (`5.0.0rc1`) implies `--prerelease`. |
| `--prerelease [<version>]` | Install a pre-release. With no version, use the newest one with a manifest. `--pre-release` also works. |
| `--with <list>` | Also install `web` (deprecated) and/or plugins (`ec2`, `hetzner`); comma-separated, repeatable. |
| `--without <list>` | Remove these from the recorded set. |
| `--with-pkg <spec>` | Also install a third-party package from an index (repeatable). |
| `--with-url <url>` | Also install a third-party wheel from an https URL (repeatable). |
| `--dry-run` | Print the install command and exit, changing nothing. |
| `--help` | Show the options. |

Each of `--version`, `--prerelease`, `--with` and `--without` has an environment
twin, for CI or a dotfile: `REMO_VERSION`, `REMO_PRERELEASE`, `REMO_WITH`,
`REMO_WITHOUT`; `REMO_REPO_SLUG` installs from a fork. An explicit flag wins over
the environment.

On Windows, the installer stops with a pointer to [WSL2](#windows) rather than
installing, including under Git Bash, MSYS2 or Cygwin, where it would otherwise
succeed and then fail on the first command.

### Pre-release builds

Release candidates, like every remo release, are never published to PyPI. They
are GitHub pre-releases
(tag `rc-<version>`) and install through the same installer, with the same
`--with`:

```bash
# Newest pre-release
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh \
  | bash -s -- --prerelease

# A specific one, with a plugin
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh \
  | bash -s -- --prerelease 5.0.0rc1 --with ec2

# See the command without running it
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh \
  | bash -s -- --prerelease --dry-run
```

To return to stable once a stable release has a manifest, run the installer
without `--prerelease`.

If you are used to reaching for uv's `--prerelease allow`, it will not work
here. That flag widens which versions on an index are acceptable; it does not
change where uv looks, and remo's releases are not on any index. Against PyPI it
finds only the frozen last version published there and reports success.

Each pre-release also publishes a matching container image for the web service
(deprecated, see [Web Session Interface](#web-session-interface)), tagged by its exact version and never `latest`:

```yaml
image: ghcr.io/get2knowio/remo-web:5.0.0rc1
```

### Prerequisites

- Linux or macOS (see [Windows](#windows) below)
- Python 3.13+ (the installer's uv fetches one if your system Python is older)
- SSH key pair (`~/.ssh/id_rsa`)
- [uv](https://docs.astral.sh/uv/) (recommended) or [pipx](https://pipx.pypa.io/)
  — the installer sets up `uv` for you if you have neither
- For `remo cp`: GNU rsync 3.0.0 or newer (3.2.4+ recommended). macOS's own
  `openrsync` is refused; install GNU rsync with `brew install rsync`
  ([copy rules](docs/transports.md#copy-rules))

#### Windows

remo does not run natively on Windows: it needs `fcntl`, which Windows Python
does not have, and it drives Ansible, which does not support Windows as a
control node. `pip install` succeeds — nothing in a wheel can refuse a
platform — but the first `remo` command exits with a message pointing here.

Use [WSL2](https://learn.microsoft.com/windows/wsl/install) and install remo
inside the Linux distribution:

```powershell
wsl --install -d Ubuntu
```

Then, in the Ubuntu shell:

```bash
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh | bash
```

Note that `~/.ssh` inside WSL2 is separate from your Windows one. Copy a key
over if you want to reuse it — it has to live on the Linux filesystem, since
`ssh` rejects the permissions that keys under `/mnt/c` report.

### Shell completion (optional)

Tab completion for subcommands, flags, and known instance/container names is available for bash, zsh, and fish:

```bash
remo completion install
```

That detects the shell you're actually running (from the process tree, falling
back to `$SHELL`), writes the activation script, and — for bash and zsh — offers
to add the single line that loads it. Pass `--yes` to skip the prompt, or name a
shell explicitly (`remo completion install fish`). fish needs no rc change at
all, since its completions directory is a drop-in.

The two can disagree: macOS ships zsh as the login shell, so `$SHELL` says zsh
even when you launch fish from your terminal emulator. remo prefers the shell
you're typing into and warns when `$SHELL` differs, so naming one explicitly is
never necessary but always wins.

`install.sh` offers to do this for you at the end of an install. It can't happen
automatically on `uv tool install`, though: Python wheels have no post-install
hook, by design.

After re-loading your shell, `remo proxmox info --name <TAB>` will suggest registered container names from your `registry.json` registry.

**Re-run `remo completion install` after upgrading remo.** The activation script
is a static snapshot — upgrading remo does not rewrite a file you already
generated, and a stale script can break completion in ways remo cannot report
(your shell parses the file itself, so remo is not running when it fails). Every
generated script carries a `generated by remo <version>` header, remo nudges you
when it notices a stale one, and re-running is a safe no-op when nothing changed.

To inspect the script instead of installing it, use `remo completion show <shell>`.

To take completion away again, run `remo completion uninstall` (or name the
shell: `remo completion uninstall zsh`). It deletes the script and, for bash and
zsh, only the loader line `install` added to your rc file; every other line is
left as it was, and running it again just says there is nothing to remove. This
is also how to clear a script for a shell you don't use — older remo releases
guessed the shell from `$SHELL`, which on macOS says zsh even for fish users, and
the stale-script nudge names both ways out.

---

## Quick Start

```bash
remo hetzner create             # Provision a VM (or: remo ec2 create / remo incus create / remo proxmox create)
remo shell                      # Connect to your environment
```

You land in an interactive project menu. Pick a project, and you're in a persistent tmux session with your DevContainer already running. Disconnect anytime — your terminals keep running.

```
  Remote Coding Server
  --------------------

> my-project - active
  another-project
  [Clone new repo]
  [Exit to shell]
```

---

## Choose Your Platform

| | [Hetzner Cloud](docs/hetzner.md) | [AWS EC2](docs/ec2.md) | [Incus](docs/incus.md) | [Proxmox](docs/proxmox.md) |
|---|---|---|---|---|
| **Type** | Cloud VM | Cloud VM | Local container | Local container |
| **Location** | EU/US datacenters | Global regions | Your hardware | Your hardware |
| **Cost** | ~€4/month | ~$30/month (~$10 spot) | Your electricity | Your electricity |
| **Storage** | Block volume | EBS / root volume | Host mounts | LVM / ZFS / dir |
| **Access** | Server IP | SSM (no inbound ports) or SSH | LAN hostname | LAN IP |
| **Best for** | EU, budget hosting | US, enterprise, spot instances | Local dev, homelab | Proxmox homelab |

All platforms give you the same dev workflow and tooling described below.
Which of them, and which workstations, engines and transports, are supported,
in preview or not yet verified: [support matrix](docs/support-matrix.md).

**This machine**: no VM or SSH server needed — `remo local setup` turns the
laptop you are on into a host, and `remo local add PATH` adds the checkouts
you already have, in place. Reach it from another workstation with `remo add`
and manage any host's project list with `remo projects`. See
[docs/local.md](docs/local.md).

**SSM connector (preview, optional)**: for a host that isn't AWS at all — a
Proxmox/Incus box behind home NAT, or an isolated server you'd rather not
expose — enroll it as a **connector**: a hybrid-activated SSM managed node in
your own AWS account that attaches to its exposed project sessions, shell
only, without a VPN. Its no-inbound-ports attach has been verified live for
one shape (a connector LXC exposing itself, before the tmux switch); the rest
is not yet verified — see
[What has been verified](docs/ssm-connector.md#what-has-been-verified). Ordinary
SSH stays the primary transport; [docs/transports.md](docs/transports.md)
compares every way in.

---

## The Dev Workflow

### Persistent Sessions and Several Terminals

Every project has one session, kept by [tmux](https://github.com/tmux/tmux)
(remo ships its own pinned, digest-checked build; yours is never touched). A
session holds up to 32 **terminals** that keep running when you detach, close the
browser tab, or lose the connection. For a project with a DevContainer, the
terminals run **inside the container** (nothing is added to your image or project
files); a project without one runs them on the host.

One status row at the bottom always shows how to leave: `detach: Ctrl-] d`. With
two or more terminals it also shows them as tabs (number, and name when you gave
one). **`Ctrl ]` is the only key remo reserves**; everything else, including
`Ctrl d`, `Ctrl b`, `Ctrl a`, `Ctrl z`, `Alt` combinations and function keys,
reaches your program.

| Keys (after `Ctrl ]`) | Does |
| --- | --- |
| `d` | Detach (terminals keep running); back to the project menu |
| `c` | New terminal (the lowest free number) |
| `n` / `p` | Next / previous terminal |
| `1`-`9` | Go to that terminal |
| `x` | End this terminal everywhere (asks first when a program is running in it, naming it) |
| `,` | Name this terminal |
| `[` | Scroll back (tmux's copy mode; `q` or `Esc` leaves) |
| `?` | Show these keys |
| `Ctrl ]` | Send a real `Ctrl ]` to the program |

**Mouse.** Clicking `detach: Ctrl-] d` detaches, and clicking a tab shows that
terminal. This needs tmux's mouse support, which is on by default; the price is
that dragging selects text in tmux rather than in your terminal, so use your
terminal's selection modifier (usually `Shift`, `Option` on macOS) to select
natively. To turn the mouse off for a remo user on a host, create the marker
`~/.config/remo/tmux-mouse-off` there; the hint is still shown and the keys work
as before, only clicking does nothing.

**Project status.** The status row can also show the project's git state just
left of the detach hint: the branch (or `@` and a short commit), `*` when
anything changed, and `↑N`/`↓N` ahead of and behind the upstream, for example
`main* ↑2`. It is off by default; to turn it on for a remo user on a host,
create the marker `~/.config/remo/tmux-status-on` there (new viewers pick it
up). It is computed in the background at most every 5 seconds, with git
stopped after a second (a trailing `?` means the last refresh was too slow),
and it is hidden on narrow rows (below 60 columns, or 100 with tabs).

**Two screens.** Each viewer picks its own shown terminal, and a terminal takes
the size of the viewer that attached or was typed in last, so a phone and a
laptop can share one (the other viewer shows a cropped picture with filler).

- **Detach**: `Ctrl ]` then `d` returns to the project menu
- **Reconnect**: SSH back in, select the same project to resume exactly where you left off

> **The tmux migration changes the keys.** Detach is `Ctrl ]` then `d` (it used to be
> `Ctrl d`), and `Ctrl d` now reaches your program, so pressing it at a prompt
> ends that terminal. See [Upgrading to tmux](docs/upgrading-to-tmux.md).

### Project Menu

The `fzf`-powered menu shows your projects from `~/projects`:

- **Arrow keys** or **1-9**: Select a project
- **Enter**: Launch or attach to the project's tmux session. Each row shows its open terminal count, or `?` when the count is unavailable.
- **c**: Clone a new repository
- **x**: Exit to shell

### Jump Straight to a Project

Skip the menu and land directly in a project (devcontainer auto-launches):

```bash
remo shell -p my-app
```

Review the project's configuration before granting
[Dev Container workspace trust](docs/workspace-trust.md).

Use `--new` to open another terminal without interrupting the others, or
`--terminal` to open one that already exists by number or name.

```bash
remo shell -p my-app --new
remo shell -p my-app --terminal 2
remo shell -p my-app --terminal build
```

Both flags require `-p` and are incompatible with `--exec` and `--detach`.
If the host tools need an upgrade, `remo shell` prints the command to run.
Use `remo projects list HOST` to see open terminal counts without attaching.

See [When remo stops a project's devcontainer](#when-remo-stops-a-projects-devcontainer).

Run a one-shot command inside the project's devcontainer instead of opening
a shell — quote the command as a single string:

```bash
remo shell -p my-app --exec 'pytest -x'
remo shell -p my-app --exec 'claude --remote-control'
```

Fire-and-forget — kick off a command on the remote and exit SSH immediately:

```bash
remo shell -p my-app --detach --exec 'claude remote-control --name remo-rc'
remo shell -p my-app --detach --exec './long-build.sh'
```

Each detached command is a **job** with its own log and exit code. The launch
prints the job id; `remo jobs` follows it up from your workstation:

```bash
remo jobs list myhost                 # newest first: status, exit code, command
remo jobs show myhost exec-20261216…  # status plus the end of its log
remo jobs cancel myhost exec-20261216…  # asks first; --yes for scripts
```

The log lives under `~/.local/state/remo/jobs/` on the host; finished jobs are
kept for seven days and a running job is never pruned. A host whose tools
predate jobs names its upgrade command (see [Automation](docs/automation.md#detached-jobs)).
The command's environment gets
`REMO_INSTANCE` and `REMO_PROJECT` exported automatically — handy for
deterministic naming, e.g.:

```bash
remo shell -p my-app --detach --exec \
  'claude remote-control --name "remo-$REMO_INSTANCE-$REMO_PROJECT"'
```

Then on your phone, open claude.ai/code and pick the session by name.


### When remo stops a project's devcontainer

The rule is the same on every remo host. When a session's shell exits (`exit`, a
one-shot `--exec` finishing, or the command failing), remo stops the project's
devcontainer **only if all of these hold**:

1. remo started it: it was not running when the first remo session attached, and
   it is still the same container instance (same id and start time). A
   container that was already running (an editor, a manual `deacon up`) is never
   stopped by remo, and neither is one someone stopped and started again.
2. No other remo session for the project is still open.
3. Nothing else has a session in it: no `exec` session is open in the container
   (an editor, `deacon exec`, a Claude Code session), and neither keep-running
   marker exists (below). If remo cannot tell, it leaves the container running.
4. **No terminal exists in it.** Detaching leaves terminals running, so a container
   with any terminal is never stopped; only when the last terminal has ended does
   the rule stop it (checked when a remo viewer ends, and by the next `remo`
   action on the project: the menu or `remo-host sessions list`; nothing runs on a
   timer). If remo cannot ask the container within 10 seconds, it leaves it running.
   A pending rebuild never ends terminals: it is reported and waits until you end them.

Otherwise the container stays up and the exit says why. Closing a pane,
detaching, a dropped connection and a host shutdown never stop the
container, so a container remo started can outlive its sessions; the next remo
session that finishes as the last one stops it.

**Keep-running markers.** An exec check cannot see a server that the container
itself starts (a browser IDE, a dev server run by `postStartCommand`). On a host
or project that runs one, create a marker; remo then never stops the container
on exit:

```bash
# this project only (run on the host, in the project's folder)
touch .devcontainer-keep-running
# every project on this host
mkdir -p ~/.local/state/remo && touch ~/.local/state/remo/keep-running
```

Known limitation: Docker removes an exec from `ExecIDs` before `docker exec`
returns, and native `podman exec` removes its session on exit, but when the
`docker` CLI talks to Podman's Docker-compatible API a finished exec session
stays listed for about five minutes. On such a host the check usually sees
remo's own just-finished session and leaves the container running, so
remo-started containers are not stopped on exit there. This errs towards leaving
the container up.

Delete the file to go back to the default. Bookkeeping lives in
`~/.local/state/remo/sessions/` on the host; records left by a killed shell are
cleaned up by the next session.

### Resume After a Dropped Connection

When an SSH connection drops (laptop lid, flaky Wi-Fi), the project's terminals keep
running on the host. `remo resume` puts the tab back:

```bash
remo resume                 # in the tab whose connection dropped
remo resume --forget        # delete this tab's record
remo resume --forget-all    # delete every record and rotate the tab secret
```

Each tab is told apart by the first of `TMUX_PANE`, `ZELLIJ_PANE_ID` (with
`ZELLIJ_SESSION_NAME`), `WINDOW` (with screen's `STY`), `WEZTERM_PANE`, `KITTY_WINDOW_ID`,
`ITERM_SESSION_ID`, `TERM_SESSION_ID` or `WT_SESSION` that your terminal sets (in that order);
WezTerm and kitty ids also carry `WEZTERM_UNIX_SOCKET` / `KITTY_PID` when set, so two
emulator processes never share a record. (Upgrading to this rule forgets the existing record
of a tab inside zellij or screen, or in WezTerm/kitty — `remo resume` falls back to the picker
once.)
Every `remo shell` from a tab remembers its host (and `-p` project) in
`<REMO_HOME>/tab-records.json` (default `~/.config/remo/`); a secret in `tab-secret` next to it
turns the tab identity into a one-way key, and only that salted digest ever reaches a host
(under `~/.local/state/remo/tabs`). A tab that attached through the project menu is found by
asking the host which project that key last attached, then reattached with no picker.

`remo resume` is never worse than `remo shell`. When it cannot be exact it prints one line
saying why and falls back, and it never creates a session or lands in another tab's project:

| Situation | What happens |
|-----------|--------------|
| Terminal exposes no tab identity | opens `remo shell` |
| Nothing recorded for this tab, or the host was removed | opens `remo shell` |
| `remo resume NAME` where this tab last used a different host | opens `remo shell NAME` |
| The project's session is no longer running | opens that host's project menu |
| The host could not be asked in 5 seconds | opens that host's project menu |
| The host has not been upgraded yet | opens its project menu and names the upgrade command |

Exact resume needs the host upgraded once: `remo configure NAME` for an added host, or
`remo <provider> upgrade NAME`. This also allows the new `REMO_TAB_KEY` environment variable
through sshd. Until then, a project you reached with `remo shell -p` is still resumed from the
workstation's own record, and the host picker is still skipped.

### Port Forwarding

Forward remote ports to your local machine during SSH sessions:

```bash
remo shell -L 8080                  # Forward remote :8080 to local :8080
remo shell -L 9000:8080             # Forward remote :8080 to local :9000
remo shell -L 8080 -L 3000          # Forward multiple ports
remo shell -L 8080 --no-open        # Skip auto-opening browser
```

Web ports automatically open in your browser when the tunnel is established.

Forwards listen on `127.0.0.1` only and end when the session ends; a port that
is already in use (or named twice) is refused before connecting. See
[docs/transports.md](docs/transports.md#port-forwarding-guarantees).

### File Transfer

Copy files between your local machine and any remote environment:

```bash
remo cp ./file.txt :/tmp/           # Upload
remo cp :/var/log/app.log ./        # Download
remo cp -r ./my-dir :/home/remo/    # Recursive upload
remo cp --progress big-file.tar :/tmp/  # Show transfer progress
remo cp ./file.txt node/dev:/tmp/   # Name a host by its full node/name
```

Uses colon notation — a bare `:path` targets your default environment, or `name:path` for a specific one.
A directory needs `-r` in both directions; file modes are kept, ownership is
not. See [docs/transports.md](docs/transports.md#copy-rules).

To move a whole project to another host — this machine to a server, back, or
server to server — with its uncommitted changes, untracked files, branches and
stashes, use `remo projects move NAME --to HOST`. It verifies the copy before
retiring the original, which it keeps as a backup. See
[docs/moving-projects.md](docs/moving-projects.md).

### Browser editor

`remo ide` opens a project's editor (code-server, a full VS Code in the
browser) running **inside the project's Dev Container**, on a host that remo
manages. Nothing in the project's files or image changes, and nothing is
exposed on the network: the editor listens on a unix socket on the host
behind a small login door, and the only way in is an SSH port forward that
`remo ide` opens on your own loopback address.

```bash
touch ~/projects/my-app/.remo-ide   # enable it for this project (once; remo ide offers to do it)
remo ide my-env -p my-app           # open it in your browser; Ctrl-C closes the forward
remo ide my-env -p my-app --no-open # print the address; mint no login
remo ide my-env -p my-app --workspace unified.code-workspace  # open this workspace file
remo ide my-env -p my-app --folder  # open the folder even if it has a workspace file
remo ide my-env -p my-app --browser "Google Chrome"  # not the default browser
remo ide my-env -p my-app --print-link  # print the login link to paste elsewhere
remo ide my-env --logout            # invalidate every editor login on the host
remo ide my-env --stop              # stop every editor and the front door on the host
```

- **Needs** a project with a Dev Container run by `deacon` (the default
  runtime; the reference `devcontainer` CLI is not supported yet, #337), a
  host that advertises it (`remo list` shows `IDE` as `available`; remo offers
  `remo <provider> configure` / the tools upgrade when it is missing), and an
  `AllowStreamLocalForwarding` SSH server setting (the default).
- **Enabling** a project is the `.remo-ide` marker file in its folder. The first
  `remo ide` after enabling asks to recreate the Dev Container once, because the
  editor needs four extra mounts; every later `up` and rebuild keeps them.
- **The address** is `http://<project>.<host id>.localhost:<port>/`; the login
  link remo opens contains a single-use secret that is never printed, logged or
  written to disk. A second browser needs a second `remo ide`.
- **Workspace files**: when the project folder (as the Dev Container sees it)
  has exactly one `*.code-workspace` file at its root, the editor opens that
  workspace, so every folder it lists shows in the Explorer, such as sibling
  repositories the Dev Container mounts beside the project. With several,
  `remo ide` opens the folder and names them; pick one with
  `--workspace FILE` (relative to the project folder; it must stay inside
  it), or force the folder with `--folder`. The login link sends the browser
  there; the printed address does the same for a browser already logged in.
- **Another browser**: `--browser NAME` (or `REMO_BROWSER=NAME`; the flag
  wins) opens the login link in that browser instead of the default one. On
  macOS NAME is the application's name (`"Google Chrome"`, `Firefox`,
  `Safari`): remo starts it with `open -a` and hands it the link on stdin, so
  the link is never on a command line. Elsewhere NAME is a name Python's
  `webbrowser` knows (`firefox`, `chrome`, `chromium`) or a command line with
  `%s`; that browser's command line carries the link, as the default
  browser's always has. An unknown browser is an error, never a fallback to
  the default. `--print-link` prints the login link (after the address)
  instead of opening any browser, so you can paste it into one: whoever opens
  it first is logged in, it works once, and it expires two minutes after it
  was made. It is only printed when you ask, and cannot be combined with
  `--no-open` or `--browser`.
- **Terminals**: the editor's terminal panel shows the project's own tmux
  terminals (the same ones `remo shell` attaches), and "+" makes a new one. For
  a terminal-only layout hide the side bars and maximise the panel with the
  editor's own controls.
- **Costs**: about 1.2 GiB of memory per open editor, and a few keys (`F1`,
  `Ctrl P`) belong to the editor while others (`Ctrl W`, `Ctrl T`, `Ctrl N`)
  belong to the browser tab. On a small host or a phone, `remo shell` is lighter.
- **Stops**: the editor stops by itself after 30 minutes with no browser
  connected; `remo ide HOST --stop` stops everything now. Closing `remo ide`
  (Ctrl-C) only closes the forward.
- **Your own machine** (`remo local`) needs Caddy 2.11 or later on `PATH`;
  `remo local setup` offers to install it (asking first). Local Linux is in preview and local macOS is unverified. See
  [local setup](docs/local.md#browser-editor) and the
  [support matrix](docs/support-matrix.md#optional-components).

The security boundary (login, cookies, ports, what is mounted) is described in
the [operator handbook](docs/operator-handbook.md#ide-network-boundary).

### Home

`remo home` opens a page on your own machine (`127.0.0.1` only) that lists the
projects of every host remo knows about and opens one in its browser editor, the
same way `remo ide` does. It never starts a host without asking first, and never
enables, recreates or upgrades anything: it names the command instead. A preview;
see [docs/home.md](docs/home.md).

### Version Checking

Remo checks that your local CLI and remote environment are running compatible versions before connecting. If the remote is behind, you'll be prompted to update it. Use `--no-update-check` to skip.

Your local CLI is checked too: after a command, remo mentions when a newer release exists. For an install made with the installer, `remo self-update` upgrades it (see [Keeping remo up to date](#keeping-remo-up-to-date)).

---

## What's Installed

Every remo environment includes:

| Tool | Description |
|------|-------------|
| **Docker + Compose** | Official Docker CE with compose plugin |
| **Dev Containers CLI** | `devcontainer up`, `devcontainer exec`, etc. |
| **Node.js 24 LTS** | From NodeSource repository |
| **GitHub CLI** | `gh` for GitHub workflow integration |
| **tmux** | remo's own pinned static build: persistent sessions with several terminals |
| **fzf** | Fuzzy finder powering the project menu (server-side) |
| **code-server + Caddy** | The browser editor behind `remo ide`: pinned, checksum-verified builds under `~/.local/share/remo/ide` (opt out with `--skip ide`) |

---

## Snapshots

Capture a point-in-time copy of an instance before a risky change, then roll
back if it breaks. Available on every provider, with the same command surface:

```bash
remo <provider> snapshot create <instance> [--name NAME] [--description TEXT]
remo <provider> snapshot list    [INSTANCE]
remo <provider> snapshot restore <instance> <snapshot> [-y]
remo <provider> snapshot delete  <instance> <snapshot> [-y]
```

`--name` defaults to `remo-YYYYMMDD-HHMMSS`. `-y` / `--yes` bypasses the
confirm prompt on destructive operations.

| Provider | Create | Restore | Notes |
|---|---|---|---|
| **Incus**   | seconds | in-place rollback (container stopped briefly) | Free; uses native `incus snapshot`. |
| **Proxmox** | seconds | in-place rollback (container stopped briefly) | Free; requires snapshot-capable rootfs storage (ZFS, LVM-thin, Btrfs, Ceph, NFS, CIFS). `dir` storage is rejected pre-flight. |
| **AWS**     | async — several minutes | in-place EBS volume swap; stops the instance, swaps the root volume, restarts. Typically 2-5 min downtime. | Costs $ per GB-month in EBS. Covers the root volume only, not the EBS volume holding `/home/remo`. Pre-restore root volume is preserved as a tagged orphan — delete it manually once you've verified the restore. |
| **Hetzner** | async — several minutes | server rebuild from the snapshot image, in-place. Typically 1-2 min downtime. | Costs € per GB-month. Covers the server's own disk only, not the `<name>-home` volume holding `/home/remo`. |

`remo` does not estimate storage cost — check your provider's billing console.

On AWS and Hetzner your home directory lives on a separate persistent volume.
A snapshot does not capture it and a restore leaves it as it is, so a restore
rolls the system back and keeps your work; `snapshot create` and `snapshot
restore` say so when they run. On Incus and Proxmox the home directory is
inside the snapshot, and a restore rolls it back too. For the details see
[What a snapshot captures](docs/providers.md#what-a-snapshot-captures).

The `destroy` command on each provider checks for existing snapshots first and
offers to clean them up. Decline and the snapshots remain (you'll be warned
they continue to incur storage costs on AWS/Hetzner).

---

## Provider plugins

Incus and Proxmox are built in. AWS EC2 and Hetzner are first-party plugins,
`remo-provider-ec2` and `remo-provider-hetzner`, installed with the installer's
`--with ec2` / `--with hetzner` (see [docs/install.md](docs/install.md),
[docs/ec2.md](docs/ec2.md), [docs/hetzner.md](docs/hetzner.md)). EC2 was the
built-in `aws` provider until 4.5.0: existing `aws` registry entries migrate to
`ec2` automatically once the plugin is installed, and `remo aws …` still works
for now, with a deprecation warning. The provider mechanism is open:
any installed Python distribution can contribute a provider through the
`remo.providers` entry-point group, with no change to remo. `remo providers`
lists what was discovered (and why a broken plugin was skipped);
`REMO_DISABLE_PROVIDER_PLUGINS=1` turns discovery off. See
[docs/provider-plugins.md](docs/provider-plugins.md) to build one.

---

## Register an SSH-reachable host

Already have SSH access to a box — a VM, a bare-metal server, someone else's
container — but no hypervisor host access, cloud credentials, or API token?
`remo add` registers it directly into your registry. Provider `sync` is bulk
discovery that needs provider/host access; `add` is a single manual
registration that needs only SSH reachability.

```bash
remo add NAME TARGET [--user USER] [--port PORT] [--identity PATH] [--verify] [--yes]
```

`TARGET` is `[user@]host[:port]`. `--user`, `--port`, and `--identity` override
(or fill in) the corresponding parts of `TARGET`. When no user is given, the
default SSH user is `remo` (reported back to you). An SSH alias can supply
the port when the registry carries the default port 22. See
[SSH host trust](docs/ssh-host-trust.md) for first connection and key rotation.

- **`--identity PATH`** records a private key that is persisted and passed to
  `ssh -i` on connect — no `~/.ssh/config` editing needed for a host that
  requires a non-default key.
- **`--verify`** does an opt-in, fail-closed SSH reachability check *before*
  registering: on failure it surfaces the SSH error, writes nothing, and exits
  non-zero. Without `--verify` there is no network round-trip at all.
- **Re-running `add`** with an existing added-host name and a changed target
  updates it in place (confirm unless `--yes`) — it never creates a duplicate.
  It refuses to overwrite a provider-managed entry (incus/proxmox/ec2/hetzner)
  of the same name.
- **IPv6:** un-bracketed IPv6 literals are rejected — use a hostname or an
  `~/.ssh/config` alias instead (bracketed `[::1]:22` is not supported in this
  release).

Once added, `remo shell NAME` and `remo cp` work over the same direct SSH path
as any other host.

```bash
remo add mybox 10.0.0.5 --port 2222 --identity ~/.ssh/mybox_ed25519 --verify
remo configure mybox                # install the dev tools (see below)
remo shell mybox                    # open a shell over direct SSH
remo cp ./deploy.sh mybox:/tmp/     # copy a file up
remo remove mybox                   # deregister when you're done
```

### Install the dev tools: `remo configure`

`add` only *registers* a host — it installs nothing. Until you configure it, an
added host has no `remo-host`, no tmux tools and no project launcher, so
`remo shell` lands in a plain login shell and `remo doctor NAME` reports the
host tools as missing.

```bash
remo configure NAME [--only TOOL] [--skip TOOL] [--yes] [-v]
```

This runs the same Ansible play the providers use, so the host ends up with
Docker, Node.js, tmux, fzf, the GitHub CLI, the devcontainers CLI and
`remo-host`. It is idempotent — re-run it any time to refresh the tools, which
is also how you update a host after upgrading `remo` itself.

Two things worth knowing before the first run:

- It configures **the account you registered** and grants that account
  passwordless sudo. It also apt-upgrades the system. You are asked to confirm
  (defaulting to *no*); `--yes` skips the prompt.
- The host must be Debian/Ubuntu with `python3` and sudo available. Registering
  as `root` is refused — the workspace account is pinned to UID 1000, which
  would break the host.

Unlike the provider `create` path, remo **never reboots** a host it did not
provision; if package updates need one, it tells you and leaves the decision to
you. For a provider-managed host use `remo <provider> upgrade NAME` instead —
`remo configure` refuses those and names the right command.

```bash
remo configure mybox                # first-time setup, or refresh the tools
remo configure mybox --skip docker  # everything except Docker
```

Re-running it is how a configured host stays current — it refreshes
`project-menu`, `remo-host`, `project-launch` and the rest of the toolchain, and
applies system package updates. `remo shell` checks the version on connect and
offers to run it for you when the host is behind, exactly as it does for
provider hosts. A host you added but never configured is left alone: no marker,
no prompt, straight into a login shell.

The switch from Zellij to tmux is **deferred while Zellij sessions of the host's
projects are live**. Replacing the scripts under a running Zellij session would
hide it, so when one exists configure/upgrade leaves the host's scripts,
`host-info`, `.bashrc` and Zellij untouched, prints a `WARNING switch to tmux
DEFERRED … zellij kill-session NAME` line naming them, and carries on with
everything else; end those sessions and re-run the same command to finish.
An unswitched host also keeps its session scripts and login hooks when tmux
is skipped. Run the tmux and user setup tasks together to complete the switch.

#### Example: an OrbStack VM

[`docs/examples/orbstack-cloud-init.yaml`](docs/examples/orbstack-cloud-init.yaml)
prepares an [OrbStack](https://orbstack.dev) VM on a Mac so `remo add` and
`remo configure` work first time:

```bash
orb create ubuntu remo-mbp -u orbadmin -c docs/examples/orbstack-cloud-init.yaml
remo add mbp remo@<name-that-resolves> --verify
```

It installs only what Ansible needs to connect and hand over — `remo configure`
does the rest. It creates a `remo` account at **UID 1000** and installs your key
there, which is the account to register.

`-u orbadmin` is not optional. OrbStack creates a Linux account named after your
macOS user, pins it to your **macOS UID** (501, not 1000), and does so *after*
cloud-init finishes — it will even renumber a cloud-init-created account that
shares its name. Giving OrbStack a throwaway name to own leaves UID 1000 free.
That matters because `user_setup` pins `remo_user` to UID 1000: register an
account at any other UID and `remo configure` runs `usermod -u 1000` against the
account Ansible is logged in as, which shadow-utils refuses to do for a user with
running processes. Add `--isolated` too if you want a plain VM with no Mac file
sharing; it is independent of the UID fix.

**Which name to register.** An OrbStack VM is not on your LAN — it gets a static
address on OrbStack's internal bridge, and OrbStack has no bridged/DHCP-from-your
-router mode — so its own IP means nothing to any other machine. Three paths, in
increasing reach:

| From | Register | Notes |
|------|----------|-------|
| The Mac itself | `remo-mbp.orb.local` | OrbStack's DNS. Nothing to set up. |
| Your LAN, or a VPN | `<your-mac>` | OrbStack forwards the VM's `:22` to the Mac and exposes it on every interface, so the Mac's name reaches the VM's sshd with nothing installed in the VM. |
| Anywhere | `remo-mbp.<tailnet>.ts.net` | The Tailscale example below — needed only if you want the VM itself on the tailnet. |

Prefer a **bare name** over an FQDN or an IP: it resolves through whichever
search domain is up — your VPN's or your router's — so one entry keeps working
as you move. That is why a registered host reads `"host": "dev1"`.

Two gotchas on the middle row. It routes through the *Mac's* `:22`, so only one
VM can own it (and it collides with macOS Remote Login) — for a second VM,
change `Port` in the sshd drop-in and register `remo@<mac>:<port>`. And a Mac
does not register itself in your router's DNS the way a Linux DHCP client does:
macOS sends the DHCP hostname only when `HostName` is set, which it is not by
default (`LocalHostName`, the mDNS `.local` name, is never sent, and Linux hosts
generally cannot resolve `.local` at all). Fix it once with
`sudo scutil --set HostName <name> && sudo ipconfig set en0 DHCP` — after which
the address may change freely, since DNS follows it.
If a VPN or a Tailscale exit node with LAN access claims OrbStack's subnet
(`orb config get network.subnet4`), even the Mac-local path black-holes; check
with `route -n get <vm-ip>`.

**Devcontainer builds.** An OrbStack machine is a container on a shared kernel,
so Docker inside it is nested and the kernel refuses the overlayfs mounts
BuildKit's default snapshotter needs — without help, no devcontainer builds at
all. `remo configure` detects this and provisions a `native`-snapshotter buildx
builder plus a `devcontainer` shim that picks the right build environment per
project; builds work, but are noticeably slower. The automatic runtime choice
keeps the reference `devcontainer` CLI on such hosts (deacon is the default
elsewhere) because only that CLI has the shim. Two limits it cannot fix —
`apt` inside a running container, and therefore `playwright install --with-deps`
— are covered in [`docs/nested-overlayfs.md`](docs/nested-overlayfs.md).

To reach the VM from anywhere — including another workstation that cannot reach
your Mac — use
[`docs/examples/orbstack-cloud-init-tailscale.yaml`](docs/examples/orbstack-cloud-init-tailscale.yaml)
instead. Same file plus Tailscale; it prints the address to register on first
boot:

```bash
orb create ubuntu remo-mbp -u orbadmin -c docs/examples/orbstack-cloud-init-tailscale.yaml
remo add mbp remo@remo-mbp.<your-tailnet>.ts.net --verify
```

Use an **ephemeral** auth key: cloud-init keeps your user-data on the VM's disk,
so the key outlives the boot that used it. Leaving the placeholder is fine —
tailscaled still installs, and `sudo tailscale up` joins interactively with no
credential on disk.

`remo remove NAME [--yes]` deregisters an added host by deleting **only** the
local registry entry — it makes no connection to and no change on the remote
environment (unlike a provider `destroy`, which tears down infrastructure). It
refuses to act on a provider-managed host and points you at that provider's
`destroy` instead.

## CLI Reference

```bash
# Connect to environment
remo shell                          # Auto-connect (or picker if multiple)
remo shell my-env                   # Connect to a specific environment
remo shell -p my-app                # Skip the menu, jump to ~/projects/my-app
remo shell -p my-app --exec 'pytest -x'              # Run command in devcontainer
remo shell -p my-app --detach --exec 'claude remote-control --name rc'  # Fire and exit
remo shell -L 8080                  # Shell + forward remote :8080 to local :8080
remo shell -L 9000:8080             # Shell + forward remote :8080 to local :9000
remo shell -L 8080 -L 3000          # Shell + forward multiple ports
remo shell -L 8080 --no-open        # Skip auto-opening browser
remo shell --no-update-check        # Skip version check

# Resume a tab after a dropped connection
remo resume                         # Reattach this tab's last project session
remo resume my-env                  # Only if this tab last used my-env (else remo shell my-env)
remo resume -L 8080 --no-open       # Same flags as remo shell
remo resume --forget                # Delete this tab's resume record
remo resume --forget-all            # Delete all records and rotate the tab secret

# Browser editor (code-server in the project's Dev Container)
remo ide my-env -p my-app           # Open it in a browser through an SSH forward
remo ide my-env -p my-app --no-open # Print the address only
remo ide my-env -p my-app --workspace FILE  # Open this .code-workspace file
remo ide my-env -p my-app --browser NAME    # Open the login link in another browser
remo ide my-env -p my-app --print-link      # Print the login link to paste
remo ide my-env --logout            # Invalidate every editor login
remo ide my-env --stop              # Stop the editors and the front door
remo home                           # Browser launcher for every host's projects (loopback only)
remo home --no-open                 # Print the sign-in link instead of opening a browser

# File transfer
remo cp ./file.txt :/tmp/           # Upload file
remo cp :/var/log/app.log ./        # Download file
remo cp -r ./dir :/home/remo/       # Recursive copy
remo cp --progress big.tar :/tmp/   # Show progress

# Register an SSH-reachable host (provider-neutral; needs only SSH access)
remo add NAME [user@]host[:port]    # Register a single SSH host
remo add NAME host --port 2222 --identity ~/.ssh/key   # Custom port + key
remo add NAME host --verify         # Fail-closed SSH reachability check first
remo add NAME host --user alice     # Override default SSH user (default: remo)
remo configure NAME                 # Install/refresh the dev tools on an added host
remo configure NAME --skip docker   # Skip a tool (repeatable; --only is the inverse)
remo remove NAME [--yes]            # Deregister an added host (local-only)

# This machine as a host (no SSH — see docs/local.md)
remo local check [--yes] [--json]   # Detect prerequisites; offer to install missing ones (asks first)
remo local setup [--name N] [--projects-dir DIR] [--yes] [--json]   # Same offer, then scripts under ~/.local, register `local`
remo local add PATH [--name N]      # Add an existing checkout in place
remo local remove NAME              # Drop it from the list (files untouched)
remo local list                     # Projects on this machine

# Projects on any host (docs/local.md, docs/moving-projects.md)
remo projects list|add|remove HOST …          # A host's project list
remo projects move NAME --to HOST [--yes]     # Move a project with its uncommitted work; keeps a backup
remo projects backups list|remove HOST …      # Backups a move kept on its source

# SSM connector (preview: verified for one shape — see docs/ssm-connector.md)
remo connector enroll NAME --activation-id ID --region REGION --expose HOST/PROJECT
                                     # Turn a registered host into a connector (asks for the activation code only if not yet registered)
remo connector expose NAME HOST/PROJECT     # Expose one more pair without re-enrolling
remo connector unexpose NAME HOST/PROJECT   # Stop exposing one pair
remo connector status NAME          # Agent state, managed-node id, region, exposed targets
remo connector unenroll NAME [--purge] [--yes]   # Stop the agent, remove local registration
remo connector document             # Print the shipped remo-attach session document
remo connector document --name      # Print only the document name (remo-attach)

# Hetzner Cloud
remo hetzner create                 # Provision VM
remo hetzner list                   # List registered VMs
remo hetzner info [--name N]        # Show type, cores, memory, volume size
remo hetzner sync                   # Reconcile registry with existing VMs
remo hetzner sync --all             # Also adopt unlabelled VMs
remo hetzner sync --yes             # Skip the removal confirmation
remo hetzner sync --dry-run         # Preview the plan, change nothing
remo hetzner upgrade NAME           # Update dev tools
remo hetzner resize NAME --volume-size 100   # Grow persistent volume + FS
remo hetzner destroy [--yes]        # Tear down (keeps volume)

# AWS EC2 (SSM access — no inbound ports; the remo-cli[ec2] plugin)
remo ec2 create                     # Provision EC2 via SSM
remo ec2 create --spot              # Use spot instance (~70% savings)
remo ec2 list                       # List registered instances
remo ec2 sync                       # Reconcile registry with existing instances
remo ec2 sync --all                 # Also adopt untagged remo-* named instances
remo ec2 sync --yes                 # Skip the removal confirmation
remo ec2 sync --dry-run             # Preview the plan, change nothing
remo ec2 upgrade NAME               # Update dev tools
remo ec2 resize NAME --volume-size 100   # Grow EBS volume + FS in place
remo ec2 stop [--yes]               # Stop instance (pause billing)
remo ec2 start                      # Start a stopped instance
remo ec2 reboot                     # Reboot instance
remo ec2 destroy [--yes]            # Tear down (keeps storage)
remo ec2 info [--name N]            # Show type, cores, memory, EBS size

# Incus Containers
remo incus create --name <n> [--host H]  # Create container
remo incus list                     # List registered containers
remo incus info --name <n>          # Show cores, memory, root size
remo incus sync [--host H]          # Reconcile registry with remo-managed containers
remo incus sync [--host H] --all    # Also adopt non-remo containers on the host
remo incus sync [--host H] --yes    # Skip the removal confirmation
remo incus sync [--host H] --dry-run   # Preview the plan, change nothing
remo incus upgrade <n> [--host H] [--host-user U]   # Update dev tools
remo incus resize <n> --volume-size 40 --cores 4 --memory 4096
remo incus tag <n>                  # Mark as remo-managed
remo incus destroy --name <n> [--yes]    # Destroy container
remo incus host bootstrap [HOST]    # Initialize Incus on host (defaults to localhost)

# Proxmox VE LXC Containers
remo proxmox create --name <n> --host <node>  # Create LXC container
remo proxmox list                   # List registered containers
remo proxmox info --name <n>        # Show cores, memory, rootfs size
remo proxmox sync --host <node>     # Reconcile registry with remo-managed containers
remo proxmox sync --host <node> --all   # Also adopt non-remo containers on the node
remo proxmox sync --host <node> --yes   # Skip the removal confirmation
remo proxmox sync --host <node> --dry-run   # Preview the plan, change nothing
remo proxmox upgrade <n> [--host H] [--host-user U]   # Update dev tools
remo proxmox resize <n> --volume-size 40 --cores 4 --memory 4096
remo proxmox tag <n>                # Mark as remo-managed
remo proxmox destroy --name <n> [--yes] [--purge]   # Destroy container
remo proxmox host bootstrap <node>  # Verify node + download LXC template

# Snapshots (all four providers)
remo <provider> snapshot create <instance>                       # Auto-named
remo <provider> snapshot create <instance> --name pre-x --description "before upgrade"
remo <provider> snapshot list                                    # All instances
remo <provider> snapshot list <instance>                         # One instance
remo <provider> snapshot restore <instance> <snap-name> [-y]     # In-place rollback
remo <provider> snapshot delete <instance> <snap-name> [-y]      # Remove
# `<provider> destroy` will list existing snapshots and offer to clean them up first.

# Updates
remo self-update                    # Update CLI to the newest release on your channel
remo <platform> upgrade NAME        # Update dev tools on remote

# Help
remo --help
remo <command> --help

# Shell completion
remo completion install             # Install tab completion for your shell
remo completion show bash           # Print the activation script (also: zsh, fish)
remo completion uninstall           # Remove it again (script and rc line)
```

See platform-specific docs for full options:
- [Hetzner Cloud](docs/hetzner.md)
- [AWS EC2](docs/ec2.md)
- [Incus Containers](docs/incus.md)
- [Proxmox VE LXC Containers](docs/proxmox.md)

### Environment Variables

| Variable | Description |
|----------|-------------|
| `REMO_HOME` | Config directory for remo state (default: `~/.config/remo`) |
| `REMO_ANSIBLE_COLLECTIONS_SOURCE` | Where remo's first-run Ansible collection install comes from: `auto` (default: Ansible Galaxy, from `requirements.yml`; if Galaxy fails and `git` is available, the same collections from their GitHub repositories at pinned release tags, from `requirements-github.yml`, with a warning), `galaxy` (Galaxy only) or `github` (GitHub only). |
| `REMO_DEVCONTAINER_RUNTIME` | Devcontainer runtime request for new deployments: `auto` (default — deacon for new hosts; a host's recorded runtime, the reference CLI on legacy and nested-overlayfs hosts), `deacon`, or `devcontainer`. Overridden per-deployment by `--devcontainer-runtime`. See [Devcontainer runtime](docs/proxmox.md#devcontainer-runtime-deacon-by-default). |

---

## Web Session Interface

> **Deprecated and frozen.** The in-repo web console (`remo web ...`, the `web` extra and the
> `remo-web` image) gets no new features, only fixes for security problems and breakage. Use
> `remo shell` over SSH instead; for a phone, see [Jump Straight to a Project](#jump-straight-to-a-project).
> For a browser editor, use [`remo ide`](#browser-editor).

Existing installations keep working as documented in
[docs/web-session-interface.md](docs/web-session-interface.md), including its
security boundary: the console has no login, so bind it only to a trusted
network and never expose it to the internet.

**Web console removal policy.** The web console will not be removed before the release after the one that ships a working browser IDE for every kind of host remo supports, and only after a check that nothing else depends on it; at least one release announces the removal in the changelog first.

---

## Troubleshooting

**Start with `remo doctor`.** It checks this workstation and, given host names,
each host (reachability, host keys, host tools and protocol, tmux, container
runtime, disk), changes nothing, and prints a fix for every problem it finds:

```bash
remo doctor                 # this workstation
remo doctor mybox           # and one host
```

More in the [operator handbook](docs/operator-handbook.md#troubleshooting).

**Installed remo on a new machine with existing instances?**
```bash
remo ec2 sync                          # Reconcile registry with AWS instances tagged 'remo'
remo hetzner sync                      # Reconcile registry with Hetzner VMs labelled 'remo'
remo incus sync                        # Reconcile registry with remo-managed Incus containers
remo proxmox sync --host <node>        # Reconcile registry with remo-managed Proxmox LXC containers
```

`sync` reconciles the registry against what a provider actually has within one
bounded scope (an Incus/Proxmox host, an AWS region, or — for Hetzner — the
whole project): additions and updates apply immediately, but removing a
registry entry that's genuinely gone always requires confirmation first,
either interactively or with `--yes`. `--dry-run` prints the plan — what
would be added, updated, removed, and why — without changing anything or
prompting.

A default `sync` only *adds* containers/instances that carry the `remo`
managed marker (an Incus `user.remo=true` config key, a Proxmox `remo` guest
tag, an AWS `tag:remo=true`, or a Hetzner `remo` label) — but an existing
registry entry is never removed just because it lacks that marker; presence
at the provider is what protects it, independently of the marker. To adopt
unmarked containers/instances into the registry, use `sync --all` (per-run,
prints what it widened to) or, on Incus/Proxmox/Hetzner, `remo <provider> tag
<name>` (marks one permanently, and for Hetzner also backfills the label on
the server itself). EC2 has no `tag` command, so `sync --all` is the only way
to bring an unmarked instance under management there. Containers/instances
that predate this marker convention are unmarked; a default `sync` retains
them, names them, and prints both remedies rather than dropping or silently
re-marking them.

**SSH connection fails?**
```bash
ssh-keygen -t rsa -b 4096 -f ~/.ssh/id_rsa
```

**Ansible collection not found?**
Ansible collections reinstall automatically whenever `ansible/requirements.yml`
changes. To force a reinstall manually, delete the `collections.lock` marker
file in `REMO_HOME` (defaults to `~/.config/remo`) and re-run any provider
command.

**Collection install fails with an error from galaxy.ansible.com?**
When Ansible Galaxy is unavailable, remo installs the same collections from
their GitHub repositories at pinned release tags instead, and says so. That
needs `git`; without it, install `git` and re-run the command. To skip Galaxy
altogether, set `REMO_ANSIBLE_COLLECTIONS_SOURCE=github`.

**Platform-specific issues?**
See troubleshooting sections in:
- [Hetzner troubleshooting](docs/hetzner.md#troubleshooting)
- [AWS EC2 troubleshooting](docs/ec2.md#troubleshooting)
- [Incus troubleshooting](docs/incus.md#troubleshooting)
- [Proxmox troubleshooting](docs/proxmox.md#troubleshooting)

---

## Uninstalling

```bash
# Remove the CLI with the tool install.sh used (the "installer" field of ~/.config/remo/install.json)
uv tool uninstall remo-cli      # or: pipx uninstall remo-cli

# Remove remo config and state
rm -rf ~/.config/remo
```

| Path | Contents |
|------|----------|
| `~/.config/remo/` | Runtime state: `registry.json` (environment registry, format v2); `known_hosts.v1.bak` (pre-upgrade backup, if you upgraded from an older remo) |

**Note:** Uninstalling remo does not destroy any cloud resources (EC2 instances, Hetzner VMs, Incus or Proxmox containers). Run `remo <platform> destroy` first if you want to tear those down.

---

## License

MIT License - see LICENSE file for details.
