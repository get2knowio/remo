# Quickstart: Validating Transport Qualification

Part A runs anywhere (no cloud, no Docker). Part B is spec 025's live gate
(SC-008), written as a checklist; it is **NOT RUN** in this change and states
the access each step needs.

## Part A — Local validation (real SSH server, no cloud)

Prerequisites: `/usr/sbin/sshd` (openssh-server), `ssh`, `rsync` 3.x, `uv`.

```bash
uv sync --all-extras --no-extra hetzner --no-extra ec2
# Real local sshd qualification (fails instead of skipping when the tools are missing):
REMO_REQUIRE_SSHD_FIXTURE=1 uv run --no-sync pytest \
  tests/integration/test_transport_forwarding.py \
  tests/integration/test_transport_copy.py \
  tests/integration/test_resume_slow_connect.py -v
# Unit + doc gates touched by this feature:
uv run --no-sync pytest tests/unit/core/test_ssh_tunnels.py tests/unit/core/test_rsync.py \
  tests/unit/core/test_resume.py tests/unit/core/test_host_access_ssh_baseline.py \
  tests/unit/providers/test_connector_enroll.py tests/unit/cli/test_connector_cmd.py \
  tests/unit/cli/test_cp.py tests/unit/test_docs_transport_claims.py \
  tests/ansible/test_ssm_connector_role.py tests/unit/test_docs_structure.py
```

Expected: every test passes; none skipped.

What the integration suite proves (see [contracts/cli-transports.md](contracts/cli-transports.md)):

| Check | Expected |
|-------|----------|
| forward reaches a service on the host's loopback | HTTP 200 through `127.0.0.1:L` |
| `GatewayPorts yes` in the user SSH config | listener on `127.0.0.1` only |
| session ends, no prior master | port closed ≤ 2 s |
| session ends, master pre-existing | port closed ≤ 2 s; master unaffected |
| local port occupied | refused before connecting, exit 1 |
| download dir without `-r` | named refusal, exit 1, files alongside copied |
| known-hosts path with a space; file names with spaces and `"` | copy succeeds, exact paths |
| modes | preserved; ownership not forced |
| 6 s connection delay | resume lookup succeeds |

Manual spot-check (optional, same fixture idea): register the local sshd with
`remo add`, then `remo shell NAME -L 18080` with a `python3 -m http.server 18080
--bind 127.0.0.1` on the host side; exit and confirm `curl 127.0.0.1:18080` now
fails.

## Part B — SC-008 live connector gate (spec 025) — NOT RUN

**Status: blocked.** Running any step needs, all at once:

- an **authorized AWS test account** and an operator identity allowed to
  `ssm:CreateActivation`, `ssm:CreateDocument`, `ssm:StartSession`,
  `ssm:TerminateSession`, `ssm:DeregisterManagedInstance`, `iam:CreateRole`/
  `iam:PutRolePolicy` (activation service role, caller policy) and to set
  Session Manager preferences (Run As);
- the **account owner's explicit approval** for Session Manager cost on
  hybrid-activated nodes (advanced-instances tier where required) and for the
  account changes above;
- a **Proxmox host** with an unprivileged Debian/Ubuntu LXC (shape a), a
  **Hetzner host** (shape b; owner approval for its cost), and at least one
  **non-AWS host reachable only from the connector**;
- a workstation with the AWS CLI and the Session Manager plugin, and a remo
  build that implements `remo connector host-key-policy` (today: `--remo-source`
  with a git ref; no published release yet carries it).

Record each result (date, remo version/commit, pass/fail, sanitized output — no
activation codes, account ids or node ids in public text) in issue #207 and in
`docs/ssm-connector.md`'s evidence table.

| # | Step | Expected | Status |
|---|------|----------|--------|
| B1 | Create a hybrid activation tagged `remo:role=connector`, registration limit 1 | activation id + code | NOT RUN (2026-09-29 owner lab run: done, pre-tmux) |
| B2 | Least-privilege caller policy from docs/ssm-connector.md; Run As preference set to the connector's run-as user | policy attached | NOT RUN (2026-09-29: done) |
| B3 | `remo connector document` → `aws ssm create-document` | document `remo-attach` v1 | NOT RUN (2026-09-29: done) |
| B4 | Shape (a): `remo connector enroll` on the LXC, exposing itself and one other host | node Online; status lists both pairs | NOT RUN (2026-09-29: self only) |
| B5 | Enroll re-run with the same inputs, **no code** | no prompt; no changes | NOT RUN (new in 037) |
| B6 | Attach to the exposed self project | lands in the project's **tmux** session (same as `remo shell -p`) | NOT RUN (2026-09-29: Zellij, pre-tmux) |
| B7 | Attach to the exposed **other** host | lands in its tmux session | NOT RUN |
| B8 | Resize the client window | remote redraws at the new size | NOT RUN |
| B9 | Unicode round-trip (`printf 'ü → 日本'`, type it back) | identical bytes | NOT RUN |
| B10 | Full-screen TUI (`vim`, `htop`) | renders and exits cleanly | NOT RUN |
| B11 | Kill the client; re-attach | session survived; re-attach resumes it | NOT RUN (2026-09-29: survive proven on Zellij) |
| B12 | Unexposed project; unexposed host | exactly one `remo-connector-error: not-exposed …` line each | NOT RUN (2026-09-29: project case proven) |
| B13 | Malformed / raw target; wrong `v` | rejected by the document pattern / `bad-target` / `unsupported-version` | NOT RUN |
| B14 | Run As: confirm sessions run as the run-as user, never `ssm-user`/root | agent log `RunAsUser` = run-as user | NOT RUN (2026-09-29: proven for the custom document) |
| B15 | Caller policy denies other documents, `AWS-StartPortForwardingSession`, `AWS-StartSSHSession`, EC2 targets | AccessDenied each | NOT RUN (2026-09-29: proven) |
| B16 | Restart the LXC | agent Online, same node id, `/etc/machine-id` unchanged | NOT RUN |
| B17 | Shape (b): connector on a Hetzner host exposing itself (`localhost`) | attach works | NOT RUN |
| B18 | Self-target reached through a NAT'd non-22 port | documented limitation reproduced or not | NOT RUN |
| B19 | `remo connector unenroll`; deregister the node; enroll again **with a new activation** | fresh node id; old code rejected if retried | NOT RUN |
| B20 | Cleanup: terminate sessions, deregister nodes, delete activation/document/policy, destroy hosts | nothing left billable | NOT RUN |

Until B4–B19 pass on the current release line, the connector stays labelled
**preview** (spec 037 FR-016).
