# Hetzner Cloud Setup

Spin up a cloud VM with full dev tooling and persistent storage.

## Prerequisites

- Python 3.8+
- SSH key pair (`~/.ssh/id_rsa`)
- [Hetzner Cloud](https://www.hetzner.com/cloud) account + API token

## Quick Start

Hetzner support is the `remo-provider-hetzner` plugin, installed with remo's
`hetzner` extra (remo 4.5.0+; before that it was built in):

```bash
# Install remo with the Hetzner provider (already installed? re-run it: it adds hetzner)
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh \
  | bash -s -- --with hetzner

# Set your Hetzner API token
export HETZNER_API_TOKEN=your-hetzner-api-token

# Provision server
remo hetzner create

# Connect
remo shell
```

`remo providers` should list `hetzner` with source `remo-provider-hetzner`. If
you upgrade remo without the extra, `remo hetzner` disappears but your
registered Hetzner servers are kept untouched in the registry (with a warning)
until the plugin is installed again.

## Configuration

Set the `HETZNER_API_TOKEN` environment variable. Get your token from the [Hetzner Cloud Console](https://console.hetzner.cloud/) under Security → API Tokens.

```bash
# Add to your shell profile (~/.bashrc, ~/.zshrc, etc.)
export HETZNER_API_TOKEN=your-hetzner-api-token
```

## CLI Commands

```bash
# Create server with defaults
remo hetzner create

# Create with custom options
remo hetzner create --name my-server --type cx32 --location fsn1

# List registered servers
remo hetzner list

# Refresh dev tools on existing server (NAME is positional and required)
remo hetzner upgrade my-server

# Refresh only specific tools
remo hetzner upgrade my-server --only tmux --only fzf

# Refresh but skip specific tools
remo hetzner upgrade my-server --skip docker --skip nodejs

# Grow the persistent volume (and the filesystem) in place
remo hetzner resize my-server --volume-size 100

# Apply the remo-managed API label (no-op if already tagged)
remo hetzner tag my-server

# Inspect resources on an existing server (type, cores, memory, volume size)
remo hetzner info

# Destroy server (keeps persistent volume)
remo hetzner destroy --yes

# Destroy server AND volume (removes all data)
remo hetzner destroy --yes --remove-volume
```

### Create Options

| Option | Default | Description |
|--------|---------|-------------|
| `--name <name>` | `remo` | Server name |
| `--type <type>` | `cx22` | Server type (see [Hetzner pricing](https://www.hetzner.com/cloud)) |
| `--location <loc>` | `hel1` | Datacenter: `fsn1`, `nbg1`, `hel1`, `ash`, `hil` |

### Upgrade Options

`remo hetzner upgrade` refreshes dev tools only. It makes zero provider-side
writes.

| Option | Description |
|--------|-------------|
| `--only <tool>` | Only refresh specified tool (can repeat) |
| `--skip <tool>` | Skip specified tool (can repeat) |
| `NAME` | Positional, required. Server name. |
| `-v` | Verbose output |

Available tools: `docker`, `user_setup`, `nodejs`, `devcontainers`, `github_cli`, `fzf`, `tmux`, `ide`


> **Terminals and tmux.** remo's sessions are tmux's now, on every host
> type: `--only tmux` / `--skip tmux` select it (`--only zellij` is refused with a
> message naming `tmux`). If a host has live Zellij sessions of its projects, the
> switch is deferred until they end ([upgrading to tmux](upgrading-to-tmux.md)). A
> project's dev container whose image has no init process leaves zombie processes
> behind long-running terminals; set `"init": true` in its `devcontainer.json`.

### Resize Options

`remo hetzner resize` grows the persistent volume only (including the
in-guest filesystem). It never runs the dev-tools refresh play.

| Option | Description |
|--------|-------------|
| `--volume-size <GB>` | Required. Grow the persistent Hetzner volume to this size and grow the ext4 filesystem in place. Hetzner only supports growing. |
| `NAME` | Positional, required. Server name. |
| `-v` | Verbose output |

Resize semantics:

- **Grow only.** Hetzner volumes cannot shrink, so a smaller `--volume-size`
  is refused. The server type (CPU and memory) is not changed by `resize`.
- **Order-independent.** `resize` and `destroy` work on an existing server
  whatever ran before them, from any remo installation with the Hetzner
  plugin. They do not depend on the environment that ran `create` (the
  `hcloud` library comes from the plugin's own dependency).
- **Destroy keeps the volume** unless you pass `--remove-volume`; a resized
  volume is kept at its new size.

The paid smoke lane (push to `main`, weekly and manual runs, never pull
requests) grows the volume, then repeats `resize` and runs `destroy` from a
fresh interpreter that never ran `create`.

### Tag

`remo hetzner tag` writes the remo-managed API label only. If the server is
already tagged, it's a reported no-op (exit `0`, zero writes); if the write
fails, that's a hard error (unlike `create`'s best-effort label application).

| Option | Description |
|--------|-------------|
| `NAME` | Positional, required. Server name. |

### Destroy Options

| Option | Description |
|--------|-------------|
| `--yes`, `-y` | Skip confirmation prompt |
| `--remove-volume` | Also delete the persistent volume (destroys all data) |

### Snapshots

`remo hetzner snapshot create|list|restore|delete` work as described in the
README. A Hetzner snapshot is an image of the server's own disk: Hetzner images
never include attached volumes, and Hetzner offers no snapshots of volumes. So
`/home/remo`, which is on the `<name>-home` volume, is not captured, and a
restore leaves it as it is: a restore rolls the system back and keeps your
work. `snapshot create` and `snapshot restore` print this as a note. Snapshots
cost € per GB-month until you delete them.

### Sync

```bash
# Reconcile the registry with every server in the Hetzner Cloud project
remo hetzner sync

# Also adopt servers without the remo label
remo hetzner sync --all

# Skip the removal confirmation prompt
remo hetzner sync --yes

# Preview the plan without changing the registry or prompting
remo hetzner sync --dry-run
```

`sync` reconciles the registry against every server in the project (Hetzner
has no per-node/per-region boundary to scope to). Servers still present in
the project are never removed just because they lack the `remo` label —
only a server that has genuinely disappeared, in a fully-paginated listing,
is proposed for removal, and that removal always requires confirmation (or
`--yes`) first. `--dry-run` prints the same plan without prompting or
changing anything, and always exits `0`.

By default only servers carrying the `remo` label are *added*; `--all`
widens that to every server in the project for this run only — Hetzner has
no naming convention to narrow to, so `--all` here is deliberately broad.

The `remo` label is applied automatically at `create` time. A server created
before this label existed (or one whose label was somehow lost) can be
backfilled permanently — without disturbing any of its other labels — by
running `remo hetzner tag <name>`.

| Option | Description |
|--------|-------------|
| `--all` | Also register servers without the managed label (this run only) |
| `--yes`, `-y` | Skip the removal confirmation prompt |
| `--dry-run` | Show what would change without writing to the registry |

## Features

| Feature | Description |
|---------|-------------|
| **Persistent Volume** | `/home/remo` mounted on a separate volume that survives server teardown |
| **Strict Firewall** | SSH-only access (port 22) |
| **Browser editor** | `remo ide` ([guide](../README.md#browser-editor)): code-server inside a project's Dev Container, reached through an SSH forward — no extra port is opened. Installed with the host tools (`--skip ide` leaves it out) |
| **Ubuntu 24.04** | Latest LTS with automatic security updates |

## Server Types

| Type | vCPU | RAM | Disk | Price |
|------|------|-----|------|-------|
| `cx22` | 2 | 4 GB | 40 GB | ~€4/month |
| `cx32` | 4 | 8 GB | 80 GB | ~€8/month |
| `cx42` | 8 | 16 GB | 160 GB | ~€16/month |

See [Hetzner Cloud pricing](https://www.hetzner.com/cloud) for full list.

## Locations

| Code | Location |
|------|----------|
| `fsn1` | Falkenstein, Germany |
| `nbg1` | Nuremberg, Germany |
| `hel1` | Helsinki, Finland |
| `ash` | Ashburn, USA |
| `hil` | Hillsboro, USA |

## GitHub Actions (Alternative)

Fork this repo and use GitHub Actions to provision without local setup:

1. **Add secrets** in Settings → Secrets → Actions:
   - `HETZNER_API_TOKEN`, `SSH_PRIVATE_KEY`, `SSH_PUBLIC_KEY`

2. **Run**: Actions → Provision Server → Run workflow → type `yes`

## Troubleshooting

**Hetzner API errors?**
Verify your API token has read/write permissions in the Hetzner Cloud Console.

**SSH connection refused?**
The server may still be initializing. Wait 1-2 minutes after provisioning.

**Volume not mounting?**
Check the volume exists in Hetzner Console and is in the same location as the server.
