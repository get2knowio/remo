# Transports

How Remo reaches a host, what each way in can do, and what has actually been
tested. Ordinary SSH is Remo's primary transport. **SSM is optional**: nothing
in Remo needs an AWS account unless you choose an EC2 host or enroll an SSM
connector. The status of each transport alongside every other component is in
the [support matrix](support-matrix.md#transports).

| Transport | Used for | Status |
|-----------|----------|--------|
| **Direct SSH** | Every non-EC2 host: Hetzner, Incus, Proxmox, any server you added | Supported |
| **SSH over SSM** | `ec2` hosts: SSH tunnelled through an SSM session by a `ProxyCommand` | Supported |
| **SSM connector** | Reaching an exposed project from the AWS CLI through an enrolled connector ([docs/ssm-connector.md](ssm-connector.md)) | **Preview** |
| **Local host** | `remo local`: this machine, no network hop ([docs/local.md](local.md)) | Supported |

## What each transport can do

Each cell says what works and where the evidence comes from. "Unit" means
argv/behaviour tests in the automated suite. "Real sshd" means the automated
integration tests in `tests/integration/` that run against a real OpenSSH
server on loopback and run in CI. "PR smoke" and "Paid smoke" are jobs in
`.github/workflows/smoke-test.yml`: the Incus job runs on every pull request that changes the CLI, plugins or Ansible,
the AWS and Hetzner jobs run on pushes to `main`, weekly, and on demand.

| Capability | Direct SSH | SSH over SSM (EC2) | SSM connector (preview) | Local host |
|------------|------------|--------------------|-------------------------|------------|
| Shell / attach (`remo shell`) | Works. Real sshd, PR smoke (Incus), paid smoke (Hetzner: SSH connection) | Works. Unit (same SSH argv plus `ProxyCommand`); paid smoke (AWS) proves the SSH-over-SSM connection | Connector attach through `remo-attach` only. Verified live once, 2026-09-29, one shape, **before the tmux switch** ([what has been verified](ssm-connector.md#what-has-been-verified)) | Works. Unit |
| `remo resume` | Works. Unit | Works. Unit; real sshd behind a slow `ProxyCommand` standing in for SSM (connection setup alone takes longer than the 5 s lookup budget). Not run live on EC2 | Not offered | Works. Unit |
| Port forwarding (`-L`) | Works. Real sshd, PR smoke (Incus) | Same SSH argv as direct SSH. Unit. Not run live | **Not offered** | Refused: the ports are already on this machine |
| File copy (`remo cp`) | Works. Real sshd, PR smoke (Incus) | Same `rsync -e ssh …` command as direct SSH. Unit. Not run live | **Not offered** | Refused: copy files directly |
| Editor / IDE | No Remo claim | No Remo claim | **Not offered**: no browser or IDE path | No Remo claim |

### macOS workstation

What has been run from a Mac (issues #332 and #406), on one machine: macOS
27.2 on Apple silicon, OpenSSH 10.5p1, Homebrew GNU rsync 3.5.2 and Apple's
own `openrsync`:

- **Real-sshd suites on the Mac.** The forwarding suite passed 9 of 9. The
  copy suite passed 17 of 18 with GNU rsync at both ends, and 13 to 16 of 18
  with Apple's `openrsync` at one or both ends (see the host-side
  differences under [Copy rules](#copy-rules); `remo cp` now refuses
  `openrsync` on the workstation, #404). Part of that run was the test fixture's own fault: a
  login shell that rebuilt `PATH` made the far side use the wrong rsync,
  which the fixture now prevents. CI now runs both suites, with GNU rsync at
  both ends, in the `host-scripts-macos` job on GitHub's `macos-latest`
  runner.
- **Live, over direct SSH to one Ubuntu 24.04 host:** `remo cp` works with
  GNU rsync on the Mac, and `remo shell -L` and `remo resume -L` work — the
  forward listens on loopback only, a busy local port is refused, the port
  closes when the connection drops, and resume returns to the same session.

Not run: a host running the tmux-based host tools (the live host had the
earlier Zellij-based tools), Intel Macs, other macOS versions, SSH over SSM
(EC2), and the browser tab `-L` opens.

## Reachability

- **Direct SSH**: your workstation dials the host's SSH port. The host needs
  that one inbound port reachable from you.
- **SSH over SSM (EC2)**: the instance's SSM agent dials AWS over outbound
  HTTPS and the SSH session rides an SSM session (`AWS-StartSSHSession`). The
  instance needs no inbound port; your workstation needs the AWS CLI and the
  Session Manager plugin ([docs/ec2.md](ec2.md#ssm-session-manager)).
- **SSM connector (preview)**: the caller's AWS CLI dials AWS; SSM Agent on
  the connector dials AWS outbound; the connector then dials each exposed
  host over ordinary SSH. That the connector itself needs no inbound port has
  been verified for one shape only — an LXC exposing itself
  ([evidence](ssm-connector.md#what-has-been-verified)). Reaching any other
  exposed host has not been verified yet.
- **Local host**: no network hop.

## Authentication

- **Direct SSH and SSH over SSM**: your SSH key, and a host key verified
  before first use ([docs/ssh-host-trust.md](ssh-host-trust.md)).
  A changed host key stops the connection. SSH over SSM additionally needs AWS credentials allowed to start an SSM
  session on the instance.
- **SSM connector (preview)**: AWS IAM authorizes the caller (a
  least-privilege policy limits them to the `remo-attach` document on
  connector nodes) and Session Manager **Run As** picks the OS user on the
  connector. The connector then uses its own SSH identity and its own
  verified host-key pins for each exposed host — never the caller's keys
  ([docs/ssm-connector.md](ssm-connector.md#reachability-authentication-and-limits)).
- **Local host**: your own user on this machine.

## Port forwarding guarantees

`remo shell -L PORT` and `remo shell -L LOCAL:REMOTE` (also on `remo resume`)
forward a port on your machine to the host's own loopback. On every SSH
transport (direct and EC2):

- The forward listens on `127.0.0.1` only, even if your SSH configuration
  sets `GatewayPorts yes`, and the browser tab remo opens uses
  `http://127.0.0.1:PORT`. A client that tries `localhost` as `::1` first
  falls back to `127.0.0.1` unless another program answers on `::1`.
- The forward ends when the session ends. A session with forwards gets its
  own SSH connection instead of sharing Remo's background connection (or one
  your own SSH configuration shares), so the forward cannot outlive
  `remo shell`.
- A forward that cannot be set up stops the connection before the session
  starts, and a `ClearAllForwardings yes` in your SSH configuration does not
  drop it. Remo first checks each local port by binding it itself and refuses
  a port that is in use, needs administrator rights, or is named twice, with
  a one-line message — before anything connects (no instance start, version
  check or resume lookup first); SSH then refuses to start the session if the
  port is taken in the moment between that check and the connection. A port
  held only by the finished connections of an earlier forward is free again.
- A malformed `-L` value is a one-line error with exit status 1.

## Copy rules

`remo cp` runs `rsync` over the same SSH connection settings `remo shell`
uses (`:path` is the current host, `name:path` names one).

- **This machine needs GNU rsync 3.0.0 or newer.** Before anything connects,
  `remo cp` checks `rsync --version` and refuses Apple's `openrsync` (the
  `/usr/bin/rsync` on recent macOS), a GNU rsync older than 3.0.0, or an rsync
  it does not recognise, with one line and exit status 1. On macOS install GNU
  rsync with `brew install rsync` and put it ahead of `/usr/bin` on `PATH`.
  The reason: these rsyncs pass host paths with spaces, quotes or other
  special characters to the host unprotected, so a file can land in the wrong
  place while the copy exits 0.
- GNU rsync 3.2.4 and newer protect host paths by default, and `remo cp`
  runs them unchanged (it never passes on `RSYNC_OLD_ARGS`, which would turn
  that off). With GNU rsync 3.0.0–3.2.3, `remo cp` adds `--protect-args`,
  which needs GNU rsync on the host as well; a host that runs `openrsync`
  needs GNU rsync 3.2.4 or newer on this machine.
- A host's full registered name works as well as its short one:
  `remo cp ./a.txt node/dev:/tmp/` and `remo cp ./a.txt dev:/tmp/` copy to
  the same host. A `dir/file:1` argument is a local path unless `dir/file` is
  a registered host's full name; write `./dir/file:1` to be sure.

- A directory needs `-r` in **both** directions. Without it the copy fails
  with exit status 1, names the directory, and copies no directory.
- `remo cp -r ./site :/srv/` creates `/srv/site`; `remo cp -r ./site/ :/srv/`
  copies the contents of `site` into `/srv/`.
- File modes are kept; ownership is not (files belong to the receiving user).
- Host paths with spaces, quotes or other special characters arrive exactly
  as typed, and so does a known-hosts file in a directory whose name contains
  spaces. A path that starts with `-` is always
  a path, never an rsync option (`remo cp -- -notes.txt :/tmp/`).
- Failures exit non-zero with a hint: rsync missing or unsuitable on this
  machine, rsync missing on the host, a missing source, a missing destination parent, a destination
  path that runs through a file, permission denied at the destination, or a
  failed SSH connection. The SSH hint is given for rsync's exit 255 and also
  for exit 12 when the error text is ssh's own (`Connection refused`,
  `Could not resolve hostname`, `Permission denied (publickey)` and the
  like): rsync sometimes reports a failed SSH connection as 12.

**When the host's `rsync` is `openrsync`** (a macOS host, for example),
two things differ from GNU rsync on the host. The copy is still correct;
only these outcomes change:

- A missing destination parent is created, and the copy succeeds (exit 0),
  instead of failing with the "create its parent first" hint.
- A directory refused for lack of `-r` is named by its full path on the
  host (`'/srv/www/site' is a directory`) rather than as you typed it
  (`'site' is a directory`). The refusal and its exit status 1 are the same.

## Known open issues

- **Intermittent SSM `TargetNotConnected` on EC2 SSH-over-SSM.** Right after
  Docker installs on a new EC2 instance, the SSM agent sometimes stops
  answering for a while and the next connection fails with
  `TargetNotConnected`. The cause is not yet known. The AWS smoke job has a
  failure-only "Diagnose SSM connectivity" step that waits for SSM to come
  back and prints what the instance saw. It is not fixed yet.
- **The SSM connector is a preview.** Its live checklist is listed in
  [specs/037-transport-qualification/quickstart.md](../specs/037-transport-qualification/quickstart.md)
  (Part B) and has not been run since the switch to tmux.
