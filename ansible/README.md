# Ansible Playbooks

This directory contains the Ansible automation for provisioning and configuring development environments.

## Playbooks

Hetzner's and AWS EC2's playbooks and roles (`hetzner_server`, `aws_server`) are
no longer here: they ship inside the `remo-provider-hetzner` and `remo-provider-ec2`
plugins (`plugins/hetzner/src/remo_provider_hetzner/ansible/`,
`plugins/ec2/src/remo_provider_ec2/ansible/`, together with the `hetzner.hcloud`
and `amazon.aws`/`community.aws` collections they need), each of which runs them through `core/ansible_runner.run_playbook(playbook_dir=...)` from this
directory, so this `ansible.cfg`, these shared roles, `tasks/` and `group_vars/all.yml`
still apply to them. See [docs/provider-plugins.md](../docs/provider-plugins.md#shipping-ansible-playbooks).

### Incus Containers

| Playbook | Description |
|----------|-------------|
| `incus_site.yml` | Complete workflow: provision + configure |
| `incus_provision.yml` | Create container with SSH access |
| `incus_configure.yml` | Install dev tools on existing container |
| `incus_teardown.yml` | Destroy container |
| `incus_bootstrap.yml` | Install and configure Incus on a host |

### Shared Configuration

Every configure playbook (including the Hetzner and EC2 plugins', via `remo_core_ansible_dir`) uses the same shared task file (`tasks/configure_dev_tools.yml`) to install:
- Docker (with docker-compose plugin)
- Node.js LTS
- a devcontainer runtime: deacon (default for new hosts) or @devcontainers/cli (the reference CLI — kept on legacy hosts, nested-overlayfs hosts, and by explicit request; see `tasks/resolve_devcontainer_runtime.yml`)
- GitHub CLI (gh)
- fzf
- tmux terminals: remo's own pinned static build (several terminals per project session), plus the switch from Zellij

### tmux and the switch from Zellij (spec 033)

- `roles/tmux` downloads `tmux-<release>-linux-<arch>.tar.gz` from this
  repository's `tmux-<release>` GitHub release (built by
  `.github/workflows/tmux-build.yml`) and **verifies its SHA-256 against
  `tmux_sha256` before unpacking**. The role requires pins for both x86_64
  and aarch64. It stops before downloading anything if a pin is missing or
  malformed, or if the host architecture is unknown or unsupported.
  Remote hosts get the host build in `~/.local/share/remo/tmux/<release>/`.
  Both local and remote setups install the container build in
  `~/.local/share/remo/container-tools/<release>/`.
- Deacon mounts the tools read-only at `/opt/remo` when creating a container.
  For existing containers without the mount, Remo streams the tools into
  `/tmp/remo-tools/`. The reference Dev Containers CLI 0.92.0 rejects the
  read-only mount option, so it always uses the stream and needs `tar` in
  the image.
- `tasks/multiplexer_switch_probe.yml` runs before installing the host scripts
  in `user_setup` and `local_setup.yml`. A live Zellij session named after
  one of the host's projects sets `remo_switch_deferred`. The play leaves
  the host scripts, `host-info`, `.bashrc` and `.bash_profile` unchanged,
  continues unrelated setup and explains how to end the sessions.
  Once `host-info` says `multiplexer=tmux`, the probe is skipped.
  `roles/user_setup/tasks/switch_from_zellij.yml`
  removes remo's own former Zellij files only when their SHA-256 is in
  `roles/user_setup/files/zellij-legacy.sha256`, and never the Zellij binary.
- On a remote host, run `user_setup` and `tmux` together for the first switch.
  Using `--skip tmux` or `--only user_setup` before then leaves the launchers
  and login files unchanged. After the switch, `--only user_setup` can refresh
  the scripts on its own.

## Running Playbooks

### Incus

```bash
# Full workflow (provision + configure)
./run.sh incus_site.yml -e container_name=dev1

# Or step by step
./run.sh incus_provision.yml -e container_name=dev1
./run.sh incus_configure.yml -e container_ip=<ip>

# Teardown
./run.sh incus_teardown.yml -e container_name=dev1

# Bootstrap Incus on a host (prerequisite)
./run.sh incus_bootstrap.yml -i "host," -e "target_hosts=all ansible_user=user"
```

## Roles

| Role | Description |
|------|-------------|
| `incus_bootstrap` | Installs and configures Incus with storage and networking |
| `incus_container` | Creates and configures an Incus container |
| `incus_container_teardown` | Destroys an Incus container |
| `docker` | Installs Docker CE and docker-compose plugin |
| `user_setup` | Creates user with sudo and docker access |
| `nodejs` | Installs Node.js LTS from NodeSource |
| `devcontainers` | Installs @devcontainers/cli globally (the reference runtime; selected on legacy/nested-overlayfs hosts or by `--devcontainer-runtime devcontainer`) |
| `deacon` | Installs the pinned deacon devcontainer runtime (the default for new hosts since spec 026; `--devcontainer-runtime auto`) |
| `github_cli` | Installs GitHub CLI (`gh`) |
| `fzf` | Installs fzf fuzzy finder |
| `tmux` | Installs remo's pinned static tmux (host build + the read-only container tools folder with `tmux.conf`, `remo-term` and terminal descriptions), verifying a SHA-256 committed in `defaults/main.yml` before unpacking; prunes release folders no running server uses. The Zellij role is gone (spec 033) |

## Configuration

### Incus Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `container_name` | (required) | Name of the container |
| `container_image` | `images:ubuntu/24.04/cloud` | Cloud image to use |
| `container_domain` | (empty) | Domain for FQDN, enables DHCP hostname registration |
| `container_ssh_user` | `remo` | SSH user created in container |
| `container_ip` | (required for configure) | IP address of container to configure |

### Local host (`local_setup.yml`)

`local_setup.yml` backs `remo local setup` ([docs/local.md](../docs/local.md)):
`hosts: localhost`, `connection: local`, `become: false`, no facts, and no
rc-file tasks. It renders the same host scripts a remote host gets by running
`roles/user_setup/tasks/host_scripts.yml` (shared by the remote role and this
play; owner/group are omitted when `remo_local_install` is true) into `$HOME`,
and writes `~/.local/state/remo/local.env` (`REMO_BASH` and
`REMO_PROJECTS_DIR`, verbatim `KEY=value` lines) and `~/.remo-version`. The scripts
include `remo-lib.sh` (per-host project index and macOS portability helpers)
and `remo-session-shell` (brings the devcontainer up and runs the tmux viewer
inside it; for a plain project, on the host). A second run reports `changed=0`
(`tests/unit/test_local_setup_playbook.py`).

## Project Structure

```
ansible/
├── incus_site.yml            # Incus: full workflow
├── incus_provision.yml       # Incus: create container
├── incus_configure.yml       # Incus: install dev tools
├── incus_teardown.yml        # Incus: destroy container
├── incus_bootstrap.yml       # Incus: install Incus on host
├── local_setup.yml           # remo local setup: this machine, no SSH, no become
├── tasks/
│   ├── configure_dev_tools.yml  # Shared dev tools configuration
│   ├── multiplexer_switch_probe.yml     # live Zellij sessions of projects defer the switch to tmux
│   └── multiplexer_switch_deferred.yml  # the deferral warning (task names are what the CLI shows)
├── roles/
│   ├── incus_bootstrap/
│   ├── incus_container/
│   ├── incus_container_teardown/
│   ├── docker/
│   ├── user_setup/
│   ├── nodejs/
│   ├── devcontainers/
│   ├── github_cli/
│   ├── fzf/
│   └── tmux/                 # remo's tmux, remo-term and tmux.conf (replaces the zellij role)
├── inventory/
│   └── hosts.yml
└── group_vars/
    └── all.yml
```

## Adding New Dev Tools

To add a new tool to every environment (the Hetzner plugin included):

1. Create the role in `roles/mytool/tasks/main.yml`

2. Add it to `tasks/configure_dev_tools.yml`:
   ```yaml
   - name: Install mytool
     ansible.builtin.include_role:
       name: mytool
     when: configure_mytool | default(true) | bool
   ```

Both environments will automatically get the new tool.
