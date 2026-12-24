# SSM Connector

> **Preview** (Amendment, spec 037). The connector has been verified live for
> one deployment shape only — a connector in an unprivileged LXC exposing
> itself, before Remo moved from Zellij to tmux. Read
> [What has been verified](#what-has-been-verified) before relying on it.
> SSM is an optional transport: ordinary SSH stays Remo's primary way in
> ([Transports](transports.md)).

Reach a Remo project session through AWS Systems Manager (SSM) without a VPN.
A **connector** is a Linux machine remo already manages, enrolled as an SSM
**hybrid-activated managed node** in your own AWS account. Starting an SSM
session against it with Remo's session document (`remo-attach`) is designed to
land the caller in the same tmux/devcontainer project session that `remo shell
-p <project>` reaches, on any host/project pair the connector was explicitly
told to expose. The connector needs **no inbound ports** — it only dials out —
which has been verified for the self-target LXC shape described below; the
other shapes are not yet verified (Amendment, spec 037).

The connector is a **transport**, orthogonal to compute providers: a Proxmox
container stays a Proxmox container, and the connector is simply a way in.
It is not a resident Remo daemon — SSM Agent is AWS's own agent, installed
only on machines you explicitly enroll as connectors.

## Architecture

```
AWS CLI (Session Manager plugin)
        │  aws ssm start-session --document-name remo-attach --parameters target=<encoded>
        ▼
 AWS Systems Manager  ──(outbound-only)──  SSM Agent on the connector
                                                   │
                                          remo connector attach -- <encoded>
                                                   │  decode + validate + exposure check
                                                   ▼
                                          exec ssh -tt <exposed host>
                                          "remo-host sessions attach --project P"
                                                   │
                                                   ▼
                                    the SAME tmux/devcontainer session
                                    `remo shell -p P` reaches on that host
```

By design the connector never opens an inbound port: it dials out to AWS over
HTTPS (SSM Agent) and dials out to each exposed host over SSH (outbound from
the connector's own network position — which is what is meant to let it reach
a Proxmox host behind home NAT that a workstation cannot). Reaching a host
*other* than the connector itself has not been verified yet (see below).

## Reachability, authentication and limits

(Amendment, spec 037.)

- **Who dials whom.** The caller's AWS CLI dials AWS; SSM Agent on the
  connector dials AWS (outbound HTTPS only); the connector dials each exposed
  host over ordinary SSH. Nothing dials the connector, and an exposed host
  needs only to accept SSH from the connector's network position.
- **Authentication.** The caller is authorized by AWS IAM: the
  least-privilege policy below limits them to the `remo-attach` document on
  connector-tagged nodes, and Session Manager **Run As** decides the OS user
  the session runs as on the connector. From there the connector uses its own
  SSH identity and its own verified Ed25519 host-key pins (spec 035) for each
  exposed host — never the caller's keys.
- **Limits.** The connector carries an interactive **shell/attach** only. It
  offers no port forwarding, no file copy (`remo cp`), no `remo resume`, and
  no editor or IDE transport. The `remo-attach` document is an
  `InteractiveCommands` document, which AWS supports from the AWS CLI's
  Session Manager plugin only.
- **Optional.** Nothing else in Remo needs an AWS account or SSM; hosts keep
  working over ordinary SSH whether or not a connector exists.

## Not a browser IDE transport

(Amendment, spec 037.) The SSM connector is a shell transport and nothing
more. No browser-direct SSM editor path exists or is assumed: a browser
data-channel client cannot use an `InteractiveCommands` document today. An
IDE that connects over SSH tunnelled through SSM is not supported and has not
been tested. See the [support matrix](support-matrix.md#optional-components)
for the status of `remo ide` on other host and transport combinations.

## The v1 contract

Full contract: [`specs/025-ssm-connector/contracts/session-document.md`](../specs/025-ssm-connector/contracts/session-document.md).

- The document is `InteractiveCommands`, PTY-backed, with exactly one
  parameter, `target`: the unpadded base64url encoding of
  `{"v":1,"host":"<host>","project":"<project>"}`.
- The `allowedPattern` (`^[A-Za-z0-9_-]{1,1000}$`) admits only the base64url
  alphabet, so a raw (unencoded) name — which may legitimately contain
  spaces, Unicode, quotes, or a leading dash — can never reach the launcher
  as a literal string. SSM itself rejects anything else before any command
  runs.
- The document's command is fixed: `exec /opt/remo-connector/bin/remo
  connector attach -- {{ target }}`. It invokes only the launcher, with only
  that one parameter; there is no general shell.
- On any pre-attach failure the launcher prints exactly one line —
  `remo-connector-error: <code> <message>` — and exits non-zero. The
  documented codes: `bad-target`, `unsupported-version`, `invalid-name`,
  `not-exposed`, `run-as-not-in-effect`, `config-unreadable`, `ssh-missing`.
  Once the launcher `exec`s into `ssh`, SSH's own output is the failure
  signal — the launcher never probes reachability first, so a normal attach
  costs no extra round-trip.

## Creating the document

Anyone with an installed `remo` can print and create the exact shipped
document, unchanged:

```bash
remo connector document > remo-attach.json
aws ssm create-document --name remo-attach --document-type Session --content file://remo-attach.json
```

A change to the contract ships as a new `v`/document version, and the
release notes of the tagged release that ships it name the version.

## Hybrid activation

Create an activation scoped with the `remo:role=connector` tag so a
least-privilege policy can target connector nodes specifically:

```bash
aws ssm create-activation \
  --region eu-central-1 \
  --iam-role SSMServiceRole \
  --registration-limit 1 \
  --tags Key=remo:role,Value=connector
```

Note the **activation ID** (not secret) and the **activation code** (secret,
consumed once at enrollment — see below).

## Least-privilege caller policy

Scope a caller to start sessions only through `remo-attach`, only against
connector-tagged nodes:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "ssm:StartSession",
      "Resource": "arn:aws:ssm:REGION:ACCOUNT:managed-instance/*",
      "Condition": {
        "StringEquals": { "ssm:resourceTag/remo:role": "connector" },
        "BoolIfExists": { "ssm:SessionDocumentAccessCheck": "true" }
      }
    },
    {
      "Effect": "Allow",
      "Action": "ssm:StartSession",
      "Resource": "arn:aws:ssm:REGION:ACCOUNT:document/remo-attach"
    },
    {
      "Effect": "Allow",
      "Action": ["ssm:TerminateSession", "ssm:ResumeSession"],
      "Resource": "arn:aws:ssm:*:*:session/${aws:userid}-*"
    },
    {
      "Effect": "Allow",
      "Action": "ssmmessages:OpenDataChannel",
      "Resource": "arn:aws:ssm:*:*:session/${aws:userid}-*"
    }
  ]
}
```

`ssm:SessionDocumentAccessCheck` makes the `StartSession` grant honor the
document-level check too, so a caller who can start sessions on connector
nodes still can't use a *different* document against them.

## Run As: why not `ssm-user`

Configure **Session Manager Run As** — either the per-region preference
(an OS user name) or, per-principal, the `SSMSessionRunAs` IAM tag, which is
checked first. Set it to exactly the name `remo connector status` reports
(default: `remo-connector`). With Run As enabled, a session never falls back
to `ssm-user`; **the launcher itself refuses to run as `ssm-user` or as
uid 0** (`run-as-not-in-effect`), so a misconfigured account fails closed
instead of silently granting broader access than intended. AWS's own
documentation does not state whether the preference's Run As user applies to
a *custom* `InteractiveCommands` document the way it does to the built-in
ones — this is exactly the situational risk the manual gate (below) records.

**Run-as isolation protects the connector host, not the target session.**
The target host's Remo user (the account `remo shell -p` would land you in)
has passwordless administrative rights by design, same as every other Remo
target. Run As only constrains what the *connector* process itself can do.

## Enrollment

Turn a host remo already manages into a connector from your workstation:

```bash
remo connector enroll lab \
  --activation-id <id> --region eu-central-1 \
  --expose lab/remo --expose lab/blog
```

You are prompted for the activation code on a hidden, non-echoing prompt
(pipe it on stdin instead for scripting: `echo "$CODE" | remo connector
enroll ...`). The code is never a flag and never an environment variable; it
travels to Ansible only through a private, owner-only (`0600`) temporary
vars file, deleted on every exit path, and every task that touches it sets
`no_log: true`. On the operator's workstation the code never appears in a
process argument, shell history, log line, or automation output. **One
documented residual**: AWS's own `amazon-ssm-agent -register` command takes
the code as a process argument for the seconds it runs — visible in `ps` —
but only *on the connector itself*, a machine you control; neither AWS tool
reads the code from stdin.

Enrollment installs/verifies SSM Agent, registers the node, creates the
dedicated non-admin run-as user, installs a pinned `remo` for that user with
its own private registry, exposure file, and SSH identity, and authorizes
that identity on every exposed host. Before provisioning the connector,
enroll each exposed host in the workstation's SSH trust store. Enrollment
reads its Ed25519 public host key through that verified SSH connection.
The connector checks that it sees the same key from its own network before
recording it. Attach uses the connector's dedicated Ed25519 pins. Re-run
enrollment for a connector with only legacy key types to add a verified
Ed25519 pin. A changed Ed25519 pin requires explicit rotation. See
[SSH host trust](ssh-host-trust.md).
Re-running enrollment with the same inputs is a no-op; re-running with a
different `--expose` set converges the exposure file to that set. To add or
remove a single pair without re-running enrollment, see
[Changing what is exposed](#changing-what-is-exposed).

**Re-running needs no activation code** (Amendment, spec 037). Activation
codes are single-use, so enrollment first asks the connector, over SSH,
whether it is already registered. If it is, enrollment says so and does not
prompt or read stdin; any code you pipe in anyway is never written anywhere.
Only an unregistered connector — a new one, or one you unenrolled, which
removes the registration — needs a **fresh** activation and its code.
Enrollment refuses, before asking for anything, when it cannot tell (for
example when SSH to the connector fails, or its SSH user lacks passwordless
sudo).

**Self-target port (known limitation)**: when the connector exposes itself,
its registry entry is `localhost` with the port *you* registered for the
connector. If you reach the connector through a NAT or port-forward (say
2222 forwarded to 22), `localhost:2222` will not answer on the connector
itself; register the host with its real local port, or wait for the
`--self-port` follow-up tracked in the manual-gate issue (#207).

`--remo-version` selects an exact GitHub release. Enrollment checks the
release manifest, verifies the wheel checksum, and checks the candidate's
host-key policy before replacing the connector CLI. It checks the installed
policy again before writing enrollment state. An older installation with
the same version string still needs to pass these checks. The connector is
only ever installed from a GitHub release (or the explicit source below) —
never from a package index.

For an unreleased build, use `--remo-source` with an explicit PEP 508 or Git
source. It still has to provide the required host-key policy. The options
are mutually exclusive.

**Which release gets installed** (Amendment, spec 037):

- With neither option, enrollment installs the release this CLI *is* — but
  only when this CLI is an installed release. From a source checkout (or an
  install whose release cannot be determined) it refuses and asks you to
  choose `--remo-version X.Y.Z` or
  `--remo-source 'remo-cli @ git+https://github.com/get2knowio/remo@<ref>'`,
  instead of silently pinning a release that differs from your working tree.
- Releases up to and including `5.0.0rc3` predate the connector's install
  contract (`remo connector host-key-policy`) and are refused before anything
  runs. The first release that carries it is `5.0.0rc4`, so from a source
  checkout `--remo-version 5.0.0rc4` (or any newer release) works, and both
  refusals name it. Release candidates are GitHub pre-releases (tag
  `rc-<version>`), never published to a package index; enrollment installs
  them from the release manifest exactly like a final release.

### Changing what is exposed

```bash
remo connector expose lab lab/docs      # expose one more host/project pair
remo connector unexpose lab lab/blog    # stop exposing one pair
```

These edit the connector's exposure file in place over SSH (with `sudo -n`,
like `status`) and change nothing else: no automation runs, the agent, the
pinned `remo`, the identity and the registration are untouched, and no
activation code is involved. `HOST/PROJECT` is checked exactly as
`enroll --expose` checks it (split on the last `/`, the project name
validated, and for `expose` the host must be registered here and directly
reachable). The file is rewritten atomically — a temporary file in the same
directory, owner-only (`0600`), owned by the connector's run-as user, renamed
over the old one — in the same format enrollment writes, so a later
enrollment with the same set reports no change. The connector's own
`python3` (which enrollment's automation already needs) runs the edit.

- Exposing a pair that is already exposed, or unexposing one that is not,
  says so, changes nothing and exits 0.
- `expose` works only for a host the connector can already reach — one that
  was exposed at enrollment, even if all its projects have since been
  unexposed. A new host also needs the connector's identity authorized on it
  and its host key pinned from the connector's network, which only
  enrollment does: re-run `remo connector enroll ... --expose` with the full
  set.
- A connector that is not enrolled, or whose exposure file is missing,
  unreadable or not a valid version-1 exposure file, is refused and the file
  is left exactly as it was. Re-run enrollment to rewrite it.
- `unexpose` stops new sessions to the pair; a session already attached keeps
  running until it ends (cut it off with `aws ssm terminate-session`, below).
- `--json` prints one document:
  `{"schema": 1, "exposure": {"connector", "host", "project", "outcome",
  "changed", "exposures": [{"host", "projects"}]}}`, where `outcome` is
  `exposed`, `already-exposed`, `unexposed` or `not-exposed` and `exposures`
  is the connector's exposure list after the command.

`enroll --expose` stays the way to set the whole list at once, and to recover
from drift.

### Status and revocation

```bash
remo connector status lab      # agent state, managed-node id, region, exposed pairs
remo connector unenroll lab    # stop + disable the agent, remove local state
```

`unenroll` never touches your AWS account — it prints the exact
`aws ssm deregister-managed-instance` command to run afterward, and notes
that an already-registered node stays registered even after its activation
expires, so deregistration is a deliberate, separate step.

To immediately cut off an active session rather than wait for it to end:

```bash
aws ssm terminate-session --session-id <id>
```

## What has been verified

(Amendment, spec 037 — this section replaces the earlier "Reference
deployment shapes" table and scopes every claim to its evidence.)

**Verified live, 2026-09-29, on an owner's connector lab** (recorded on issue
#207), for one shape: an unprivileged Ubuntu 24.04 LXC on Proxmox 9.1,
enrolled by hybrid activation, **exposing itself** (self-target). That run
predates the switch from Zellij to tmux (spec 033), so it attached to a
Zellij session. It showed:

- enrollment by hybrid activation; SSM Agent 3.3 registers and stays Online;
  an idempotent re-run;
- **Run As honored for the custom `InteractiveCommands` document** (agent log
  `RunAsEnabled: true, RunAsUser: remo-connector`; `ssm-user` never created);
- a `remo-attach` session landing in the project's session; killing the
  client left that session running;
- an unexposed project answered with exactly one
  `remo-connector-error: not-exposed` line;
- every other document, a plain shell, SSH and port-forwarding documents,
  and EC2 targets denied by the caller policy.

**Not yet verified** — each is a step of the live checklist in
[specs/037-transport-qualification/quickstart.md](../specs/037-transport-qualification/quickstart.md)
(Part B), recorded NOT RUN until an authorized AWS test account is used:

- attaching to the same **tmux** session after the tmux switch, with resize,
  Unicode and a full-screen TUI;
- reconnecting to a session after a dropped client;
- reaching an exposed host **other than** the connector;
- the self-target shape on a **Hetzner** host, and a self-target registered
  on a forwarded (non-22) port;
- registration and `/etc/machine-id` surviving an LXC restart;
- cleanup, then re-enrollment with a **fresh** activation (activation codes
  are single-use and are never reused).

Until those pass, the connector stays a preview (lifting it is tracked in
issue #331).

## Cost

Session Manager sessions on hybrid-activated (non-EC2) managed nodes are
billed per AWS's published pricing — see
<https://aws.amazon.com/systems-manager/pricing/> for current rates; this
document does not hardcode a number.

## Troubleshooting by error code

| Code | Cause | Fix |
|------|-------|-----|
| `bad-target` | The `target` value didn't decode to the v1 JSON shape | Re-encode it: `base64.urlsafe_b64encode(json.dumps({"v":1,"host":H,"project":P}, separators=(",",":")).encode()).rstrip(b"=")` |
| `unsupported-version` | The client sent a newer `v` than this connector's `remo` speaks | Update `remo` on the connector, or use a client that speaks the connector's document version |
| `invalid-name` | The decoded host or project fails Remo's own validators, or the project exceeds the 255-byte contract cap | Fix the name |
| `not-exposed` | The host/project pair (or the whole exposure set) isn't exposed on this connector | `remo connector expose <connector> HOST/PROJECT` (a host not exposed at enrollment: `remo connector enroll <connector> ... --expose HOST/PROJECT`) |
| `run-as-not-in-effect` | The session ran as uid 0 or `ssm-user` — Run As isn't taking effect | Configure Session Manager Run As (preference or `SSMSessionRunAs` tag) to the connector's run-as user, exactly as `remo connector status` reports it |
| `config-unreadable` | A connector state file is missing, unreadable, or malformed (path named in the message) | Re-run `remo connector enroll` |
| `ssh-missing` | No `ssh` executable on the connector's `PATH` | `apt install openssh-client` on the connector |

`InteractiveCommands` session documents are documented by AWS as supported
only from the AWS CLI's Session Manager plugin (not a browser data-channel
client) — see [Not a browser IDE transport](#not-a-browser-ide-transport);
tracked in issue #209.

## Docker (deferred)

Running the connector itself in Docker is unsupported. The enrollment role
expects systemd to enable and start `amazon-ssm-agent`, and the node must
retain its SSM registration across restarts. Use a systemd-based Debian
or Ubuntu node for enrollment. See the [connector Docker issue](https://github.com/get2knowio/remo/issues/208).
