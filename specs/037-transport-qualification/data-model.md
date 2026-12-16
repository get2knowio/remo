# Data Model: Transport Qualification

No persisted schema changes (registry, connector state files, `remo-attach`
contract and remo-host protocol are unchanged). The entities below are in-memory
values and the documented evidence record.

## TunnelSpec (core/ssh.py)

| Field | Type | Rule |
|-------|------|------|
| `local_port` | int | 1–65535 (`validate_port`); unique within one invocation |
| `remote_port` | int | 1–65535 |

- Parsed from `PORT` (local = remote) or `LOCAL:REMOTE`; anything else
  (empty, non-integer, more than one `:`) → `PreconditionError`.
- Rendered as `-L 127.0.0.1:<local_port>:localhost:<remote_port>`.
- Lifecycle: checked free on `127.0.0.1` before connecting → bound by the
  session's own ssh process → released when that process exits.

## TunnelSession argv (core/ssh.py + core/host_access.py)

`ssh <build_ssh_opts(host, multiplex=False)> -o ControlPath=none -o ExitOnForwardFailure=yes
-L 127.0.0.1:L:localhost:R … [-o SendEnv=REMO_TAB_KEY] [-tt] <target> [remote_cmd]`

Invariant: present **iff** at least one TunnelSpec; otherwise the argv is the
pre-037 multiplexed argv, byte for byte.

## CopyOutcome (core/rsync.py)

| Field | Type | Meaning |
|-------|------|---------|
| `returncode` | int | rsync's exit code, or 1 when rsync returned 0 but skipped directories |
| `skipped_dirs` | list[str] | names from `skipping directory NAME` lines (non-recursive mode) |
| `hint` | str \| None | one actionable line for a recognised failure (research R9) |

`transfer(...)` keeps returning an `int` to its caller (`cli/cp.py`); the outcome
fields drive what it prints. Invariant: `skipped_dirs` non-empty ⇒ non-zero exit.

rsync argv: `rsync -az --no-owner --no-group [--no-recursive] [--progress]
-e <rsync_e_command(ssh_opts)> <sources…> <dest>` where `rsync_e_command` is
`ssh` followed by each option wrapped in `"…"` with inner `"` doubled.

## RegistrationState (providers/connector.py)

`REGISTERED` | `UNREGISTERED` — the only two values a successful probe yields.
Anything else (NOSUDO, unexpected output, ssh failure, timeout) is not a state: it
is a `PreconditionError` raised before any prompt.

| State | Activation code |
|-------|-----------------|
| `REGISTERED` | not requested, not read from stdin, not written to the vars file |
| `UNREGISTERED` | required (prompt/stdin); empty → `PreconditionError` before automation |

Transitions: `UNREGISTERED --enroll(code)--> REGISTERED --unenroll--> UNREGISTERED`
(unenroll deletes the registration file, so the next enroll needs a fresh code).

## ConnectorPin (providers/connector.py + core/connector.py)

| Input | Resolution |
|-------|-----------|
| `--remo-source SPEC` | install SPEC (Tier 1 testing); no release lookup |
| `--remo-version V` | V must parse, must be `> LAST_RELEASE_WITHOUT_CONNECTOR_INSTALL_CONTRACT`, must resolve via the GitHub release manifest (checksum) |
| neither, origin `RECORDED`/`PYPI` | V = this CLI's version, then as above |
| neither, origin `SOURCE`/`UNKNOWN` | `PreconditionError` naming both flags |

`LAST_RELEASE_WITHOUT_CONNECTOR_INSTALL_CONTRACT = "5.0.0rc3"`: the newest
published release known (2026-12-15) not to implement
`remo connector host-key-policy`. Ordering: PEP 440 for the accepted grammar
`N.N.N[(a|b|rc)N | .devN]` (dev < a < b < rc < final).

## Evidence record (docs/transports.md)

| Field | Values |
|-------|--------|
| transport | direct SSH · SSH over SSM (EC2) · SSM connector · local host |
| capability | shell/attach · resume · `-L` forwarding · `remo cp` · connector attach |
| support | supported · not supported (with reason) |
| evidence | automated unit test · real local sshd test · provider smoke (PR incus / main+weekly paid) · live lab run (date, remo version) · NOT RUN (+ access needed) |
