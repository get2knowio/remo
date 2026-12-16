# Contract: lifecycle evidence matrix (`evidence.md`)

There is one row per (provider, verb). The providers are `incus`,
`proxmox`, `hetzner` and `ec2`. The verbs are the ones each descriptor
generates:

- create, destroy, upgrade, resize, list, info, sync
- tag, where `supports_managed_marker`
- snapshot create/list/restore/delete
- extra and host commands (`ec2 stop/start/reboot`, `incus host bootstrap`,
  …)

| Column | Allowed values |
|---|---|
| Evidence | `lane:<workflow>#<job>/<step>` · `run:<run-id or link>` · `NOT RUN — needs <approval>` · `limited — <reason> (#issue)` |
| Local tests | test module(s) that cover the verb's logic and failure paths |

Rules:

- A row never says "pass" without a reference.
- A new lane step added by this spec is `lane:` evidence for the
  *workflow*. Its result is NOT RUN until the lane runs on `main`, and the
  row says so.
