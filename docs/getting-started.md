# Getting started

This guide takes you from nothing to a running project session, then shows the
everyday loop: run something detached, come back to it, and keep the host
current. The first two paths need no cloud account. Before you pick a path,
the [support matrix](support-matrix.md) says which workstations, hosts and
providers are supported, in preview or not yet verified. For day-two work
after this guide, see the [operator handbook](operator-handbook.md).

| Path | You need | Costs money? |
|---|---|---|
| [This machine](#path-a-this-machine) | macOS or Linux, Docker (for dev containers) | no |
| [A machine you can SSH to](#path-b-an-ssh-host) | SSH access with sudo on the target (Ubuntu/Debian) | no |
| [A cloud or hypervisor host](#path-c-a-provider-host) | the provider's account or hypervisor, and its plugin for cloud providers | cloud providers: yes, see [costs](costs.md) |

## 1. Install

Use this command once a stable release includes `manifest.json` under Assets.
See [release channels](install.md#channels) for availability and pre-releases.

```bash
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh | bash
```

Add a cloud provider plugin only if you will use one
(`| bash -s -- --with ec2` or `--with hetzner`). Incus and Proxmox are built in.

The rest of this guide follows `main`. To try its commands before they appear
in a published build, [set up a checkout](../README.md#other-ways) and run the
commands from that checkout with `uv run remo` in place of `remo`.

## 2. Check your workstation

```bash
remo doctor
```

Every line is `ok`, `warn` or `fail`; anything but `ok` names the command or
document that fixes it. `remo doctor` never changes anything. Later, check a
host as well with `remo doctor NAME` (or every host with `remo doctor --all`).

## 3. Get a host

### Path A: this machine

```bash
remo local check          # which prerequisites are present (offers to install missing ones)
remo local setup          # install remo's host scripts here and register `local`
remo local add ~/code/app # add an existing checkout, in place
```

More: [using this machine as a host](local.md).

### Path B: an SSH host

```bash
remo add mybox dev@192.0.2.10 --verify   # register it (checks SSH first)
remo configure mybox                     # install remo's tools on it (asks first)
remo projects add mybox '~/code/app'     # add a folder on the host as a project
```

`remo configure` upgrades the system packages and installs Docker, tmux and
remo's host tools; it asks before it starts (`--yes` skips the question).
Unsure what host keys mean here? See [SSH host trust](ssh-host-trust.md).

### Path C: a provider host

```bash
remo incus create --host my-incus-server   # or: remo proxmox create, remo ec2 create, remo hetzner create
```

Cloud providers print what keeps costing money before they create anything.
Provider pages: [Incus](incus.md), [Proxmox](proxmox.md), [EC2](ec2.md),
[Hetzner](hetzner.md); all of them: [providers](providers.md).

## 4. See what you have

```bash
remo list              # every host, whether it answers, and its projects
remo list --offline    # no network: the registry plus what was seen last time
```

`remo list` probes each host in parallel (5 seconds each by default,
`--timeout` changes it) and only reads: it never starts a stopped machine.
A host whose tools are too old says `needs-upgrade` and names the command.

## 5. Open a session

```bash
remo shell                 # pick a host and project from a menu
remo shell mybox -p app    # straight into app's session
```

You land in the project's tmux session — inside its dev container when it has
one. `Ctrl-] d` detaches and leaves the terminals running. The keys and the
rest: [persistent sessions](../README.md#persistent-sessions-and-several-terminals).

## 6. Run something detached, follow it up

```bash
remo shell mybox -p app --detach --exec 'make test'
remo jobs list mybox                  # status and exit code of each job
remo jobs show mybox JOB_ID           # plus the end of its log
remo jobs cancel mybox JOB_ID         # asks first
```

## 7. Come back after a dropped connection

```bash
remo resume    # in the same terminal tab: back to the project it was in
```

## 8. Editors

`remo list` shows whether each host advertises IDE support (`IDE` column,
`ide` in `--json`): `available`, `unavailable`, or `unknown` when the host
did not answer. Where a host advertises it, `remo ide HOST -p PROJECT` opens a
browser editor inside the dev container
([README](../README.md#browser-editor)); otherwise, or if you prefer your own
editor, use its remote-SSH support against the host you registered.

## Keeping hosts current, and recovering

```bash
remo configure mybox --dry-run          # what an upgrade would do; changes nothing
remo incus upgrade dev1 --dry-run       # the same for a provider host
remo configure mybox --skip docker      # leave one tool as it is
```

- An upgrade is safe to re-run: every step checks before it changes, so an
  interrupted run is recovered by running the same command again.
- Connecting never upgrades a host behind your back: `remo shell` offers the
  upgrade and waits for your answer (no answer counts as no).
- `remo self-update` updates remo itself on your workstation. It does not
  refresh the scripts on your hosts: after an upgrade, run the host's upgrade
  (`remo local setup` on this machine, `remo configure NAME` for an added host,
  `remo TYPE upgrade NAME` for a provider host). Until you do, remo prints one
  warning on stderr naming the host, both versions and that command, then
  carries on: on this machine for every command that runs its scripts, and on
  another host for the commands that already ask it what it supports
  (`remo ide`, `remo projects move`, `remo projects backups`). `remo shell`
  offers the upgrade instead.

When something is off, start with `remo doctor NAME`. Scripting remo (JSON,
exit codes, no prompts): [automation](automation.md).
