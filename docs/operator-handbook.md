# Operator handbook

The rules for running remo day to day, one topic per section. Each section
states the rule in a few lines and links to the page that has the full
procedure; it does not repeat it. What is supported, and how well it is
tested, is in the [support matrix](support-matrix.md).

## SSH host trust

Accept a host key only after checking it. Before the first connection to a
host you added yourself, read its key fingerprint from a channel you already
trust (the provider console, the machine's own screen) and compare it with
what OpenSSH shows. For hosts a provider creates, remo establishes the key
itself: through the authenticated management connection on Incus and Proxmox,
and through a one-time bootstrap key that `create` pins on Hetzner and EC2.
After a rebuild, remove the old entry only once the new key is verified the
same way.

```bash
remo add mybox user@mybox.example --verify   # checks host identity and login
```

Full procedure, custom ports, aliases and key rotation:
[SSH host trust](ssh-host-trust.md). Dev Container configuration from a
cloned project is a second trust decision: [workspace trust](workspace-trust.md).

## Credentials

remo stores no secrets. The registry holds host names, addresses and provider
fields only ([registry](providers.md#registry-backup-and-recovery)). Cloud
credentials stay where each provider's own tools read them:

- Hetzner: the `HETZNER_API_TOKEN` environment variable
  ([Hetzner configuration](hetzner.md#configuration)).
- AWS: the standard AWS credential chain, ideally a named profile or SSO, with
  the least-privilege policy in [IAM permissions](ec2.md#iam-permissions).
- SSH: your own key pair. Hosts get only the public key.

Never paste a token into a bug report; `remo doctor` output is sanitized and is
what to attach instead.

## Local provisioning

Your own machine can be a host: no VM, no SSH server. remo detects the
prerequisites and offers to install the missing ones through your package
manager, asking first (`--yes` for scripts; without a terminal it only prints
the command). Setup's own files go only under your home directory, and it is
safe to re-run.

```bash
remo local check
remo local setup
```

Prerequisites per platform and how a local host differs from a remote one:
[local host](local.md).

## Remote provisioning

Two ways to get a remote host: register any Debian/Ubuntu machine you can SSH
to and install the tools on it, or let a provider create one.

```bash
remo configure mybox --dry-run   # what the tools install would change
remo configure mybox
```

Registering and configuring: [README](../README.md#register-an-ssh-reachable-host).
Provider guides: [Incus](incus.md), [Proxmox](proxmox.md),
[Hetzner](hetzner.md), [AWS EC2](ec2.md). Configuring grants the registered
account passwordless sudo and applies system updates; it never reboots a host
remo did not create.

## Costs

Cloud hosts bill while they exist, and some storage bills after the host is
gone. remo prints a cost notice when it creates a billable host or starts a
stopped one, never stops or destroys anything on a timer, and leaves the
decision to you.

What costs money, stop versus destroy, and how to keep the bill down:
[costs](costs.md).

## Snapshots and restore

Take a snapshot before a risky change on any provider; restore rolls the host
back in place. What a snapshot covers differs: on AWS and Hetzner the home
directory lives on a separate volume that a snapshot does not capture and a
restore does not touch, so your work survives a rollback; on Incus and
Proxmox it is inside the snapshot and rolls back with it.

```bash
remo incus snapshot create dev1 --name before-upgrade
remo incus snapshot list dev1
```

Commands, per-provider timing and cost: [README snapshots](../README.md#snapshots);
what is captured: [what a snapshot captures](providers.md#what-a-snapshot-captures).
Paid snapshots keep billing until deleted; `destroy` offers to delete them.

## Registry backup

The registry is one file, `~/.config/remo/registry.json`; a copy of it is a
complete backup. remo refuses to read or write a damaged or newer file and
leaves it unchanged, so a bad file never costs you entries.

Backup, restore and rebuilding entries from what providers actually have:
[registry backup and recovery](providers.md#registry-backup-and-recovery).

## Upgrades

Two things upgrade separately: remo itself on your workstation, and the tools
on each host. Neither happens behind your back; `remo shell` offers a host
upgrade and waits for an answer, and other host commands warn (once, on
stderr) when a host's scripts are older than remo. Upgrading remo alone never
refreshes a host's scripts: run the host upgrade afterwards (`remo local setup`
for this machine). Every upgrade is safe to re-run, so an
interrupted one is finished by running it again.

```bash
remo self-update --check
remo self-update
remo incus upgrade dev1 --dry-run
```

Channels and pinning: [install](install.md#keeping-up-to-date). Host
upgrades: [keeping hosts current](getting-started.md#keeping-hosts-current-and-recovering).
Version-specific steps (the package index, the Zellij to tmux switch, the
renamed EC2 provider): [versions and compatibility](support-matrix.md#versions-and-compatibility).

## Teardown

`destroy` asks first. What survives differs by provider: on Hetzner and AWS
your home directory lives on a separate volume that is kept (and still billed)
unless you pass the removal flag; on Incus only host-mounted directories are
kept; on Proxmox the container's disk is always deleted. If teardown fails or is interrupted, the registry
entry is kept so you can re-run it; `remo remove NAME --forget` drops an entry
locally without contacting the provider. Uninstalling remo destroys nothing.

```bash
remo remove dev1 --forget
```

Retention rules, storage flags and where data lives:
[destroy and data safety](providers.md#destroy-and-data-safety);
uninstalling: [README](../README.md#uninstalling).

## Container stop rule

When a session's shell exits, remo stops the project's Dev Container only if
remo started it, no other session or editor is using it, no keep-running
marker exists, and no terminal is left in it. If remo cannot tell, it leaves
the container running. Nothing is stopped on a timer.

The full rule and the keep-running markers:
[when remo stops a project's devcontainer](../README.md#when-remo-stops-a-projects-devcontainer).

## IDE network boundary

The browser editor (`remo ide`, [guide](../README.md#browser-editor)) keeps every
editor off the network. Its status is in the
[support matrix](support-matrix.md#optional-components); the design is in the
[spec](../specs/032-browser-session/spec.md).

- The editor runs inside the project's Dev Container and listens only on a unix
  socket the host shares with it. A door on the host (Caddy plus a small
  Python helper) checks a login before anything reaches an editor, and it too
  listens only on a unix socket in a folder only you can enter.
- The workstation reaches the door through an SSH port forward bound to
  `127.0.0.1` on a free port. It uses the same SSH trust as `remo shell`, and
  needs `AllowStreamLocalForwarding` on the host's SSH server; if that is
  disabled, `remo ide` says so and does not fall back to anything wider.
- A login link carries a single-use secret that is never logged or stored,
  and never printed unless you run `remo ide --print-link` (which warns that
  whoever opens it first is logged in; it still works once and expires after
  two minutes). It is exchanged for a cookie scoped to one project's address;
  each project is its own browser origin, so one editor cannot read another's
  cookie. `remo ide HOST --logout` invalidates every login.
- Where the browser lands after login (`/`, or the project's workspace file
  or folder) is chosen by the host when it mints the link; the browser cannot
  supply it. `remo ide --browser NAME` opens the link in a named browser: on
  macOS the link goes to it on stdin, elsewhere on that browser's command
  line, as the default browser's does.
- The container gets four extra mounts, for a project with the `.remo-ide`
  marker only: the editor, its per-project data folder, its socket folder and
  the extension that shows the project's terminals. It gets no engine socket.
- On a local host (`remo local`) there is no SSH hop: the door listens on a
  `127.0.0.1` port, so any local process can reach the door itself, but it
  answers only to the right host name and a valid login.
- The editor stops after 30 minutes with no browser connected; `--stop`
  stops it now.

- `remo home` ([guide](home.md)) is a separate loopback listener on the
  workstation. It owns at most one such forward per host, closes only those on
  exit, and never binds an address other than `127.0.0.1`.

The deprecated web console is a different boundary: it has no login, so bind
it only to a trusted network and never expose it to the internet
([security boundary](web-session-interface.md#security-boundary)).

## Troubleshooting

Start with `remo doctor`: it checks the workstation and each named host,
changes nothing, and prints a fix for every problem it finds. Its JSON output
is safe to attach to an issue.

```bash
remo doctor
remo doctor mybox --json
remo list
```

Then: [README troubleshooting](../README.md#troubleshooting), the provider
guides' troubleshooting sections, [local host
troubleshooting](local.md#troubleshooting), and for scripts
[automation](automation.md) (exit codes, JSON, no prompts). To report a bug,
see [reproducing an issue](../CONTRIBUTING.md#reproducing-an-issue).
