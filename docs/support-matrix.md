# Support matrix

What remo supports, and what each statement rests on. Every row names its
evidence: a CI job (`lane:<workflow>#<job>`, the job id in
`.github/workflows/<workflow>.yml`), a committed qualification record, a test,
or an issue. A combination that is not listed is not supported.
`tests/unit/test_docs_support_matrix.py` checks that every link and job named
here exists.

| Status | Meaning |
|---|---|
| **Supported** | Maintained, and its main path is exercised by a CI job or a recorded qualification run. Known gaps are listed in the row. |
| **Preview** | Available and usable, but its main path has only partial or one-off live evidence. Behavior or wording may change. |
| **Unverified** | Offered by the docs or expected to work by design, but nothing has run it: NOT RUN, with the issue that tracks the run. |
| **Unsupported** | Refused, or known not to work. |
| **Planned** | Not built yet. |
| **Deprecated** | Still works; frozen; will be removed (see the row). |

Release-level evidence (which release, which assets, which runs) is in the
readiness ledgers: [release baseline](../specs/034-release-readiness-baseline/baseline.md)
and [release qualification](../specs/038-release-supply-chain/qualification.md).

## Workstation

The machine you type `remo` on.

| Combination | Status | Evidence | Notes |
|---|---|---|---|
| Linux x86-64 | **Supported** | `lane:ci#test`, `lane:ci#tier2-install`, `lane:ci#wheel-install`; [release baseline](../specs/034-release-readiness-baseline/baseline.md) | Installed with `install.sh` (uv or pipx). |
| Linux arm64 | **Supported** | `lane:ci#tier2-install` | Install, upgrade and rollback of the real wheels run on GitHub's `ubuntu-24.04-arm` runner, with uv and with pipx (advisory, not a merge gate). That runner's pipx is on Python 3.12, so the job puts a 3.13 on `PATH` first, as `install.sh`'s own warning asks a user to; other arm64 distributions have not been run (#429). |
| macOS (Apple silicon) | **Supported** | `lane:ci#tier2-install`, `lane:ci#host-scripts-macos` | Install, upgrade and rollback of the real wheels run on `macos-latest`, and so do the real-sshd `remo cp` and `remo shell -L` suites with Homebrew GNU rsync; the rest of the test suite runs on Linux only. Run by hand on one Mac (macOS 27.2, Apple silicon, OpenSSH 10.5p1, Homebrew GNU rsync 3.5.2): `remo cp`, `remo shell -L` and `remo resume -L` against an Ubuntu 24.04 host over direct SSH. Not run: tmux-based hosts, Intel Macs, other macOS versions, EC2, the browser tab `-L` opens ([details](transports.md#macos-workstation)). `remo cp` refuses Apple's own `openrsync` and needs `brew install rsync` (#404); `openrsync` on the host differs slightly (#406). |
| Windows (WSL2) | **Unverified** | NOT RUN — #342; [README](../README.md#windows) | The documented route on Windows: install inside the Linux distribution. Keys must live on the Linux filesystem. |
| Windows (native) | **Unsupported** | [platform gate test](../tests/unit/cli/test_platform_gate.py); [install notes](install.md#notes) | The first `remo` command exits with a pointer to WSL2; the installer refuses Git Bash, MSYS2 and Cygwin. |

## Hosts

The machine a project runs on.

| Combination | Status | Evidence | Notes |
|---|---|---|---|
| Remote Ubuntu 24.04 host, x86-64, created by a provider | **Supported** | `lane:smoke-test#incus`, `lane:smoke-test#hetzner`, `lane:smoke-test#aws`; [provider evidence](../specs/036-provider-lifecycle-qualification/evidence.md) | Ubuntu 24.04 is every provider's default image. |
| Remote Ubuntu 24.04 host, x86-64, registered with `remo add` and set up with `remo configure` | **Preview** | `lane:ci#test` ([configure play contract](../tests/ansible/test_ssh_configure_connection.py)); `lane:smoke-test#incus` (the tool install it shares) | `remo configure` runs its own play (`ansible/ssh_configure.yml`), which installs the tools through the same `tasks/configure_dev_tools.yml` as the provider plays; no CI lane or recorded run configures a live added host. |
| Remote host on Ubuntu 22.04 or Debian 12 | **Supported** | `lane:smoke-test#incus` (push to `main`, schedule, manual; [first passing run](https://github.com/get2knowio/remo/actions/runs/52877702695)) | Offered as image choices in [Incus](incus.md) and [Proxmox](proxmox.md). The Incus lane creates an x86-64 Ubuntu 22.04 and a Debian 12 host from the `images:` cloud images and runs the whole smoke job on each; pull requests run only the Ubuntu 24.04 host. Proxmox templates for these releases have not been run (#429). |
| Remote host on arm64 | **Supported** | `lane:smoke-test#incus` (push to `main`, schedule, manual; [first passing run](https://github.com/get2knowio/remo/actions/runs/52877702695)); `lane:tmux-build#build` | The Incus lane creates an arm64 Ubuntu 24.04 host on GitHub's `ubuntu-24.04-arm` runner and runs the whole smoke job on it, with the `aarch64` tmux build. Other arm64 releases and Hetzner or EC2 arm64 servers have not been run (#429). |
| Remote host on another distribution | **Unsupported** | [README](../README.md#register-an-ssh-reachable-host) | The configure play requires Debian/Ubuntu with `python3` and sudo. |
| This machine as a host, Linux (`remo local`) | **Supported** | `lane:ci#test` ([local setup play test](../tests/unit/test_local_setup_playbook.py)); [local guide](local.md) | Setup runs end to end in a temporary home in CI. |
| This machine as a host, macOS (`remo local`) | **Preview** | `lane:ci#host-scripts-macos`; #278 | Host scripts, the real `remo local setup` play, the local prerequisite checks and the editor's macOS bridge path are tested on BSD userland with the runner's GNU tar hidden, and `remo local setup`'s downloads are also unpacked under a tar that reports itself as BSD tar on Linux (5.0.0rc6 failed there on a real Mac: "GNU tar required"). A live tmux session inside a devcontainer on one Mac (5.0.0rc14, tools mounted, one terminal) reloaded a changed config and kept its terminal ([evidence](../specs/033-tmux-terminals/evidence.md)); several terminals, Intel Macs and other container engines have not been run. |
| This machine as a host, WSL2 | **Unverified** | NOT RUN — #342 | |
| Installing missing prerequisites on this machine (`remo local check`/`setup`, through Homebrew, apt, dnf or pacman) | **Preview** | [offer tests](../tests/unit/providers/test_local_install_offer.py); [catalog tests](../tests/unit/providers/test_local_packages.py); [evidence](../specs/043-local-prereq-install/evidence.md) | Asks first (or `--yes`); package managers are faked in tests. No real install has been run on any platform yet (owner checks in the evidence file). |

## Container engine and devcontainer runtime

| Combination | Status | Evidence | Notes |
|---|---|---|---|
| Docker Engine on a Linux host | **Supported** | `lane:smoke-test#incus` (devcontainer project step) | Installed by the configure play on remote hosts. |
| Docker Desktop, OrbStack or Colima on a macOS local host | **Unverified** | NOT RUN — #278, #216, #172 | OrbStack has known nested-filesystem problems (#172). |
| devcontainer runtime selection `auto` (deacon, or the reference CLI where the kernel refuses nested overlayfs) | **Supported** | `lane:smoke-test#incus`; [runtime doc](nested-overlayfs.md#the-deacon-runtime) | The lane does not assert which runtime it selected. Live gates for the switch and legacy hosts: #217. deacon on nested-overlayfs hosts is not verified (#216). |
| Reference devcontainer CLI kept on an upgraded legacy host | **Unverified** | NOT RUN — #217 | Kept by design on hosts that already use it. |

## Providers

| Combination | Status | Evidence | Notes |
|---|---|---|---|
| Incus | **Supported** | `lane:smoke-test#incus` (pull requests that change the CLI, plugins or Ansible); [provider evidence](../specs/036-provider-lifecycle-qualification/evidence.md) | Create, resize, upgrade, snapshots, devcontainer project, shell, forwarding and copy. |
| Hetzner Cloud (`remo-cli[hetzner]` plugin) | **Supported** | `lane:smoke-test#hetzner` (push to `main`, schedule, manual); `lane:ci#plugin-hetzner` | Paid lane; not a merge gate. Full paid checklist: #330. |
| AWS EC2 (`remo-cli[ec2]` plugin) | **Supported** | `lane:smoke-test#aws` (push to `main`, schedule, manual); `lane:ci#plugin-ec2` | Paid lane; not a merge gate. Full paid checklist: #330. The lane has failed intermittently on recent `main` pushes (#410). |
| Proxmox VE | **Preview** | [provider evidence](../specs/036-provider-lifecycle-qualification/evidence.md) (unit and playbook tests only); live run NOT RUN — #330 | No CI lane: needs a disposable Proxmox node. remo reaches the node over SSH as root (#75 proposes the REST API instead). |
| Third-party provider plugins | **Supported** | `lane:ci#test` ([plugin fixture e2e](../tests/integration/test_fixture_plugin_e2e.py)); [plugin guide](provider-plugins.md) | The loading contract is supported; each plugin's own behavior is its author's. |

## Transports

Full capability table: [transports](transports.md).

| Combination | Status | Evidence | Notes |
|---|---|---|---|
| Direct SSH (shell, resume, `-L`, `remo cp`) | **Supported** | `lane:ci#test` (real `sshd` fixture); `lane:smoke-test#incus`; [transport evidence](../specs/037-transport-qualification/evidence.md) | Host keys: [SSH host trust](ssh-host-trust.md). |
| SSH over SSM (`ec2` hosts) | **Supported** | `lane:smoke-test#aws`; [transport evidence](../specs/037-transport-qualification/evidence.md) | `-L` and `remo cp` use the same SSH command as direct SSH; not run live over SSM. |
| Local host (no network hop) | **Supported** | `lane:ci#test` | `-L` and `remo cp` are refused: the ports and files are already local. |

## Python

| Combination | Status | Evidence | Notes |
|---|---|---|---|
| Python 3.13, 3.14, 3.15 | **Supported** | `lane:ci#test`, `lane:ci#plugin-hetzner`, `lane:ci#plugin-ec2` | Runs `ansible-core` 2.22. The images use Python 3.15. |
| Python 3.11, 3.12 | **Unsupported** | #271 | `ansible-core` 2.22, the first release that supports Python 3.15, needs Python 3.13 or later on the workstation. The installer's uv fetches a newer Python by itself; see [install notes](install.md#notes) for pipx. remo 4.x still runs on 3.11 and 3.12. |

## Optional components

| Combination | Status | Evidence | Notes |
|---|---|---|---|
| SSM connector (reach an exposed project through AWS Systems Manager) | **Preview** | [what has been verified](ssm-connector.md#what-has-been-verified); #207, #331 | Verified live once, for one deployment shape, before the switch to tmux. Shell only. |
| Browser IDE in the dev container (`remo ide`), remote Linux host | **Preview** | [host and CLI tests](../tests/unit/test_remo_ide_host.py); [role tests](../tests/ansible/test_ide_role.py); [evidence](../specs/032-browser-session/evidence.md); #335 | Offline tests against a fake runtime and a real door. NOT RUN on a live host with a real browser and the real code-server (#335). The pinned code-server release digests match the publisher's own (owner check, 2026-12-17; evidence record). `deacon` runtime only (#337). |
| Browser IDE on this machine (`remo local`), Linux | **Preview** | [loopback door tests](../tests/unit/test_remo_ide_host.py); [local setup test](../tests/unit/test_local_setup_playbook.py); #336 | Needs Caddy 2.11 or later on `PATH` (detected; `remo local setup` offers to install it with consent, not through apt). No live run recorded (#336). |
| Browser IDE on this machine (`remo local`), macOS | **Preview** | [bridge tests](../tests/unit/test_ide_bridge.py); owner check on a Mac with 5.0.0rc10 ([evidence](../specs/032-browser-session/evidence.md#owner-checks-run)) | Reaches the editor through a host-side relay rather than a published port. The first real Mac run (5.0.0rc7) stopped at a Linux-only uid check; with 5.0.0rc10 the editor opened on the owner's Mac. One recorded run: a crashing editor and a killed supervisor have not been run on a Mac (#373, #374). |
| Home launcher (`remo home`), Linux workstation | **Preview** | `lane:ci#test` ([loopback tests](../tests/integration/test_home_loopback.py)); [evidence](../specs/042-remo-home/evidence.md) | Loopback-only browser list of every host's projects; opens a project in its browser editor through the `remo ide` path. Real hosts and browsers are owner checks (see the evidence file). |
| Home launcher, macOS workstation | **Unverified** | NOT RUN — #377; [evidence](../specs/042-remo-home/evidence.md) | Written to be platform-neutral; never run on a Mac. |
| Web console (`web` extra, `remo web`, `remo-web` image) | **Deprecated** | `lane:ci#frontend`, `lane:ci#docker-image`; [console guide](web-session-interface.md) | Frozen: security and breakage fixes only. Removal policy below. |

## Versions and compatibility

**Host protocol.** The CLI talks to each host through the `remo-host` script
the configure play installs. This CLI speaks host protocol version `1`. When a
host answers with another version, every command that reads `remo-host`
output (`remo list`, `remo projects`, `remo jobs`, `remo doctor`) refuses that
answer, and `remo doctor NAME` reports an unsupported host protocol together
with the upgrade command. Fix it by upgrading the host's tools, or by moving
the CLI to a release that speaks the host's version:

```bash
remo doctor mybox          # names the host's protocol version and the upgrade command
remo configure mybox       # a host you added with remo add
remo incus upgrade dev1    # a provider-created host: remo <provider> upgrade NAME
```

Changes inside protocol version 1 are additive: the host's `capabilities`
answer announces new operations in its `operations` list and new features as
flags (for example `tmux`, which came with the terminal switch), and the CLI
checks for one before it uses it. `remo-host projects list --json` gained
additive per-project `container` and `ide` fields for [`remo home`](home.md)
under protocol `1`; older consumers ignore them, and a host that predates them
reports the container state as unknown.

**Plugins.** Each provider plugin declares the provider API version it was
built for; remo skips one it cannot host and says why in `remo providers`
([install compatibility](install.md#compatibility)).

**Migrations from earlier versions:**

| From | To | Guide |
|---|---|---|
| A `remo-cli` install from the package index | GitHub Releases through `install.sh` | [Switching from a PyPI install](install.md#switching-from-a-pypi-install) |
| Zellij project sessions | tmux sessions with several terminals | [Upgrading to tmux](upgrading-to-tmux.md) |
| The browser web console | `remo shell` for terminals. `remo ide` for a browser editor on eligible hosts. | [Web console (deprecated)](web-session-interface.md), [browser editor requirements](../README.md#browser-editor) |
| The built-in `aws` provider | the `ec2` plugin | [Upgrading from the built-in aws provider](ec2.md#upgrading-from-the-built-in-aws-provider) |
| The colon-separated `known_hosts` registry | `registry.json` (format v2) | Automatic on first run; the old file is kept as `known_hosts.v1.bak`. [Registry backup and recovery](providers.md#registry-backup-and-recovery) |

**Web console removal policy.** The web console will not be removed before the release after the one that ships a working browser IDE for every kind of host remo supports, and only after a check that nothing else depends on it; at least one release announces the removal in the changelog first.
