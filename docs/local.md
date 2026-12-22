# Your own machine as a remo host

`remo local` makes the machine you are sitting at a remo host: the same project
menu, tmux sessions and devcontainers as a remote host, with **no SSH server,
no VM and no root**. No user is created and no shell startup file (`~/.zshrc`,
`~/.bashrc`, `~/.profile` …) is touched. remo's own files go under your home
directory; the only system-wide change it can make is installing a missing
prerequisite through your package manager, and only after you say yes.

It is built for a Mac that already has Docker Desktop or OrbStack, but works on
any Linux workstation too.

## Install

```bash
remo local check     # which prerequisites are present; offers to install missing ones
remo local setup     # the same offer, then install the host scripts and register the host
```

`remo local setup` is safe to re-run: a second run changes nothing and says
`Already up to date`. It writes only under your home directory
(`~/.local/bin`, `~/.local/state/remo`, `~/.remo-version`) and registers one
host called `local` (`--name` picks another name; there is only ever one local
host per machine).

Option: `--projects-dir DIR` registers a folder whose subfolders are all
projects (the same convention remote hosts use for `~/projects`). Pass `''` to
clear it later. It is optional: you can add checkouts one by one instead.
The folder is also recorded in `~/.local/state/remo/local.env`, so after
`remo remove local` a plain `remo local setup` restores it (an explicit
`--projects-dir ''` clears it there too).

### Prerequisites

remo detects these and **offers to install the missing ones, always asking
first**. `remo local check` and `remo local setup` show the table, then one
command for everything this machine's package manager can install, and ask
once:

```text
remo can install fzf, caddy >= 2.11 with Homebrew:
    brew install fzf caddy
Install these now? [y/N]
```

- **Default no.** Pressing Enter, answering anything but yes, or end of input
  installs nothing. Declining an optional tool (caddy, gh) is not an error;
  declining a required one stops setup (exit status 3) and registers nothing.
- **One package manager**: Homebrew when `brew` is on your `PATH` (macOS, and
  Linux when you have it), otherwise your distribution's `apt`, `dnf` or
  `pacman`. remo never installs Homebrew or any package manager itself.
- **Your terminal, your `sudo`.** The command runs in the foreground exactly as
  shown, so `sudo` asks for your password in your terminal; remo never reads,
  stores or passes a password. When remo itself runs as root the command has no
  `sudo`.
- **After installing**, remo checks again and carries on in the same run. If the
  command fails, remo shows it with its exit status and stops before
  registering anything.
- **Installed but too old** (a tmux older than 3.4, a Caddy older than 2.11)
  counts as missing. When Homebrew installed it, remo offers
  `brew upgrade NAME` instead, on its own line after the install command and
  under the same question, because `brew install` leaves an installed formula
  as it is. With apt, dnf and pacman the install command already upgrades it.
- **No terminal** (a script, CI): remo prints the command and changes nothing,
  as before. `--yes` installs without asking, adding the package manager's own
  "don't ask" flag (`-y`, or `--noconfirm` for pacman) to the command it shows
  and runs. `--json` never asks (see [automation](automation.md)).
- **Advice only**, never installed by remo: the container engine; Homebrew or
  any package manager; tmux where the distribution's package is older than 3.4
  (Debian 12, Ubuntu 22.04 and older); Caddy through apt (Debian's and Ubuntu's
  own is older than 2.11); and anything your package manager does not carry
  (deacon: it has no Homebrew formula yet). For these the table says how to get them.

The table below is generated from remo's own list (`remo local check` uses the
same one), so the two cannot disagree:

<!-- local-prereqs:start (generated from providers/local_packages.py; test_docs_local_prereqs.py) -->
| Tool | Required | Homebrew (macOS; Linux when installed) | Debian/Ubuntu (apt) | Fedora (dnf) | Arch (pacman) |
|------|------|------|------|------|------|
| bash 4 or newer (macOS ships 3.2) | yes | `brew install bash` | `sudo apt install bash` | `sudo dnf install bash` | `sudo pacman -S bash` |
| git | yes | `brew install git` | `sudo apt install git` | `sudo dnf install git` | `sudo pacman -S git` |
| tmux 3.4 or newer | yes (for projects without a devcontainer) | `brew install tmux` | `sudo apt install tmux` (Debian 12 and Ubuntu 22.04 ship older: remo does not offer it there; [install a newer one](https://github.com/tmux/tmux/wiki/Installing)) | `sudo dnf install tmux` | `sudo pacman -S tmux` |
| fzf | yes | `brew install fzf` | `sudo apt install fzf` | `sudo dnf install fzf` | `sudo pacman -S fzf` |
| devcontainer runtime: `deacon` (preferred) or `devcontainer` | yes | advice only: [deacon](https://github.com/get2knowio/deacon) or `npm install -g @devcontainers/cli` | advice only: [deacon](https://github.com/get2knowio/deacon) or `npm install -g @devcontainers/cli` | advice only: [deacon](https://github.com/get2knowio/deacon) or `npm install -g @devcontainers/cli` | advice only: [deacon](https://github.com/get2knowio/deacon) or `npm install -g @devcontainers/cli` |
| container engine (`docker` on PATH) | yes | advice only: Docker Desktop, OrbStack or Colima (Linux: Docker Engine) | advice only: Docker Engine | advice only: Docker Engine | advice only: Docker Engine |
| caddy 2.11 or newer (browser editor only) | no | `brew install caddy` | advice only: [the official packages](https://caddyserver.com/docs/install) (Debian's and Ubuntu's own `caddy` is older than 2.11) | `sudo dnf install caddy` | `sudo pacman -S caddy` |
| gh | no | `brew install gh` | `sudo apt install gh` | `sudo dnf install gh` | `sudo pacman -S github-cli` |
<!-- local-prereqs:end -->

If the engine is installed but not running, setup warns and carries on; the
project session then falls back to your login shell with a hint to start it
(Docker Desktop / OrbStack / `colima start` / `systemctl start docker`).

## Add your existing checkouts in place

Nothing is copied or moved: a project is a name pointing at a folder.

```bash
remo local add ~/code/api              # name defaults to the folder name: "api"
remo local add ~/work/site --name web  # pick another name
remo local list
remo local remove web                  # forget it; the folder is untouched
```

`remo local list` shows each project's open terminal count, source (`added`
for an explicit checkout, `folder` for one found under `--projects-dir`) and status. A folder
that has been moved or deleted is shown as `missing` with the fix
(`remo local add <new-path> --name <name>`); it is never removed
automatically. A name already in use, a path already added under another name,
or a missing directory is refused with a message saying how to fix it.

## Work

```bash
remo shell                              # project menu (pick `local` if you have several hosts)
remo shell local -p api                 # straight into api's tmux session / devcontainer
remo shell local -p api --new            # open another terminal in that project
remo shell local -p api --terminal 2     # attach to the existing terminal by number or name
remo shell local -p api --exec 'git status'   # run a command in its devcontainer; its exit status is yours
remo shell local -p api --detach --exec 'make long-job'   # a job: follow it with `remo jobs list local`
remo resume                             # put this terminal tab back where it was
```

Choosing a project lands you in its tmux session: inside its devcontainer when
it has one, otherwise in your login shell in the project folder. Press `Ctrl ]`
then `d` to detach; the terminals keep running ([the keys](../README.md#persistent-sessions-and-several-terminals)).
The devcontainer is started by `remo-session-shell`, not by a `.bashrc` block,
which is why no rc file needs to change. Review the checkout and grant any needed
[workspace trust](workspace-trust.md) before starting a Dev Container project.

### tmux on a local machine

- **Your tmux is only the host-side one.** remo uses the tmux it detects (3.4 or
  newer; `remo local check` says which) for projects *without* a devcontainer.
  If it is missing or too old, setup offers to install it through your package
  manager (with your yes; not on Debian 12 or Ubuntu 22.04, whose package is
  too old). It runs that tmux with **its own socket and
  its own configuration** (`~/.local/state/remo/tmux/`, remo's `tmux.conf`), so your
  own tmux, its sessions and your `~/.tmux.conf` are never read, changed or
  listed (this closes #298's concern about a shared default socket). Inside a
  remo terminal your own tmux starts normally: remo removes `TMUX` from its
  environment.
- **A download, and an amendment of spec 029.** Dev containers cannot use your
  host's tmux, so `remo local setup` now downloads remo's own static tmux build
  for the containers (digest-checked against a SHA-256 committed in remo) into
  `~/.local/share/remo/container-tools/<release>/`, together with remo's tmux
  configuration and `remo-term`. Spec 029's statement that remo never installs
  anything locally is therefore amended: this download needs no root and writes
  only under `~/.local/{bin,share,state}`, `~/.config/remo` and `~/.remo-version`.
  (Spec 043 amends it again: missing prerequisites are offered through your
  package manager, installed only after your yes.) Deacon can mount those tools read-only. The reference
  Dev Containers CLI copies them into the container through `tar`, which must
  be available in the image.
- **Migration.** A machine whose own Zellij sessions run projects defers the
  switch until they end (`zellij kill-session NAME`, then `remo local setup`
  again). A person's own Zellij sessions that are not remo projects never
  block it. After the switch the Zellij binary is left in place, unused, and
  remo removes only the Zellij files it wrote itself.

When the session ends, remo stops the devcontainer only under the rules in
[When remo stops a project's devcontainer](../README.md#when-remo-stops-a-projects-devcontainer),
which apply to every remo host alike.

## Browser editor

`remo ide local -p PROJECT` opens the project's browser editor
([guide](../README.md#browser-editor)). On this machine there is no SSH hop and
no remote install: remo uses the Caddy it detected on `PATH`
(`remo local check` shows `caddy >= 2.11` and, when it is missing, offers to
install it like any other prerequisite; `remo local setup` records its path in
`~/.local/state/remo/local.env`). Without Caddy, `remo ide` says so and
everything else keeps working.

- The editor and its login door run on this machine; the door listens on a
  `127.0.0.1` port that `remo ide` chooses, and the browser opens
  `http://<project>.<host id>.localhost:<port>/`. Any local process can reach
  that port, but the door answers only to the right host name and a valid
  login (a single-use secret in the link remo opens).
- A project needs the `.remo-ide` marker and a devcontainer run by `deacon`.
- **Linux**: the editor listens on a unix socket shared with the container.
- **macOS**: Docker Desktop and OrbStack cannot share a unix socket with the
  container, so the editor listens on the container's own loopback and the
  door reaches it through a relay that runs `docker exec`. This path has not
  been run on a Mac yet ([support matrix](support-matrix.md#optional-components)).
- `remo ide local --stop` stops the editors and the door; they also stop by
  themselves after 30 minutes with no browser connected.

## Reach this machine from another one

The machine you set up with `remo local setup` is the same host whether you sit
at it or reach it over SSH from another workstation.

1. **Turn on Remote Login** on the machine (macOS: System Settings > General >
   Sharing > Remote Login; Linux: your distribution's `sshd`).
2. From the other workstation: `remo add NAME user@host`, then
   `remo shell NAME`. A bare `remo shell` opens the same project menu you get at
   the desk, no `remo configure` needed. (The menu start rides on the
   pre-connect version check, so it is skipped with `--no-update-check` and you
   get a plain login shell instead.)
3. **Sessions are shared.** A project you started at the desk is the one you
   reattach to over SSH, and the other way round: a project's terminals live in
   one tmux server per project, in remo's own socket folder, whichever way you
   arrive.
4. **Tools just work over SSH.** `remo local setup` records the directories of
   the tools it found (Homebrew and friends) so `ssh host <command>` shells,
   which start with a bare system PATH on macOS, still find tmux, fzf and the
   container tooling. No rc file is edited.
5. **Updating the machine** is done on the machine: `remo local setup`. From
   another workstation, `remo shell` says so instead of offering `remo
   configure`, and `remo configure NAME` refuses ("managed by `remo local
   setup`") before changing anything.

### Resume over SSH (opt-in, needs sudo)

`remo resume` forwards a per-tab key to the host, which the SSH server only
accepts if it is told to. This is the one step that changes system-wide
configuration, so it is explicit:

```bash
remo local setup --allow-ssh-resume      # add /etc/ssh/sshd_config.d/remo-accept-env.conf
remo local setup --no-allow-ssh-resume   # remove it again
```

It shows what it will write, asks before using `sudo`, validates the result with
`sshd -t` (and puts the old file back if sshd rejects it), and does nothing,
without asking for sudo, when the file is already in the wanted state. Without
`--yes` it refuses to change anything when run non-interactively and prints the
manual steps instead. If your `sshd_config` has no `Include` for
`sshd_config.d/*`, it prints the line to add by hand. Without the opt-in,
everything else works; only `remo resume` over SSH falls back to the picker.

### Projects from either side: `remo projects`

```bash
remo projects list HOST
remo projects add HOST '~/code/app' --name app  # in place; the quoted ~/ is expanded on HOST
remo projects remove HOST app                   # the folder is untouched
```

Quote a `~/` path (or give HOST's absolute path): an unquoted `~` is expanded
by *this* machine's shell to *this* machine's home before remo sees it, which
names the wrong folder when the two homes differ (`/Users/you` vs `/home/you`).

`HOST` is resolved like `remo shell HOST` (the `local` host included), so you can
add a checkout on the machine you are reaching without logging in. A host whose
tools predate this says so and names the command to update it.
`remo projects list` shows `0` for stopped containers and `?` when a count is unavailable.

To move a project between this machine and a server (either way), keeping its
uncommitted work: `remo projects move NAME --to HOST`. See
[moving-projects.md](moving-projects.md).

## How it differs from a remote host

| | Remote host | Local host |
|---|---|---|
| Transport | SSH | none: the scripts run on your own terminal |
| `remo cp` | works | refused: copy files directly |
| `remo shell -L PORT` | tunnels a port | refused: the ports are already on this machine |
| `remo configure NAME` | installs tools over SSH | refused: use `remo local setup` (also refused from another workstation that reaches this machine with `remo add`) |
| `remo web push` / `remo web sync` | mirrored to the console | never sent or accepted (a deployment cannot reach your machine); a `local` entry received from a deployment is ignored with a warning |
| Upgrading tools | `remo <type> upgrade` / `remo configure` | `remo local setup` (offered automatically when `remo shell` finds older scripts; other commands warn) |
| Deregister | `remo remove NAME` | `remo remove local` — scripts, the project list and the projects folder stay; `remo local setup` registers it again |

An older remo that does not know the `local` host type keeps its registry entry
untouched.

## Retiring a VM

If you were using an OrbStack/Colima VM only to get remo, move to the local host
project by project:

1. For each project, clone it on your Mac (or copy the checkout) and
   `remo local add <path>`.
2. Check `remo local list` and `remo shell`.
3. Deregister the VM host: `remo remove <vm-name>` (this only edits your
   registry; the VM itself is untouched).

## Troubleshooting

- `remo local setup has not completed on this machine` — run `remo local setup`.
- `the remo scripts on 'local' are vX, older than this remo (vY)` — upgrading
  remo (`remo self-update`) does not refresh the scripts `remo local setup`
  installed, so a fix that lives in them does not apply yet. Run
  `remo local setup` after every upgrade. remo says this once per command, on
  stderr, and carries on; `remo local check` shows the scripts version.
- `required tools are missing` — accept the offered install, or install what the
  table lists by hand, then re-run.
- `The install command failed (exit status N)` — the package manager's own output
  above says why (for apt, a stale package list: `sudo apt update`); fix it and
  re-run.
- A project shows `missing` — the folder moved; re-add it with the new path.
- Sessions that start in a plain shell instead of the devcontainer — start the
  container engine; `remo shell` prints the hint.

See also: [README](../README.md), [web console](web-session-interface.md) (deprecated)
(the local host is never part of it).
