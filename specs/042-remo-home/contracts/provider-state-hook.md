# Contract: `ConnectionSpec.state_hook` (provider API, additive)

```python
ConnectionSpec(
    ...,
    pre_connect_hook="my_provider.provider.start_if_stopped",
    state_hook="my_provider.provider.instance_state",   # new, optional
)
```

- Signature: `(host: KnownHost) -> str`, returning `"running"`, `"stopped"` or `"unknown"`. Any other value is treated as `"unknown"`.
- MUST be read-only: it never starts, stops or modifies an instance and never prompts.
- MAY raise any exception; the caller treats it as `"unknown"`.
- Called by discovery for every host whose provider declares it, at the same time as the host's probe and within the same per-host deadline (abandoned at the deadline like the probe itself); its answer is used only for a host that did not answer its probe (amended 2026-12-22, #381; see below).
- Also called by `remo shell` / `remo ide` / `remo resume`, once per connect and before `pre_connect_hook`, for a host whose provider is billable (`cost_notice`) and startable (both hooks); never for any other host (owner decision 2026-12-21, see below).
- `PROVIDER_API_VERSION` stays `1`. A plugin that wants to load on an older core sets it with `dataclasses.replace` only when `"state_hook" in ConnectionSpec.__dataclass_fields__` (same pattern as `cost_notice`).
- A host is offered "Start and open" only when its provider declares both `state_hook` and `pre_connect_hook`; starting goes through `pre_connect_hook` after the person's consent (billable providers: the page shows `cost_notice` first). Billable, startable and consent required are decided in one place, `core/start_consent`, which `remo shell`/`remo ide` auto-start use too (#379).
- A provider MAY declare `state_hook` without `pre_connect_hook` (#378). Its stopped host is shown as stopped, never offered "Start and open"; the next step is `remo TYPE start NAME` when the provider has a `start` command, `remo shell NAME` when it has a `pre_connect_hook`, else none (the reason says to start it with the provider's own tools).
- Bounded: one short attempt (connect/read timeouts of a few seconds, no retries); an SSH-based query uses `BatchMode=yes` and no stdin so it cannot prompt.
- First-party implementations:
  - `remo_provider_ec2.provider.instance_state` (`describe_instances` only; `pending`/`running` → `running`, `stopped`/`stopping` → `stopped`, else `unknown`). Has a `pre_connect_hook`.
  - `remo_provider_hetzner.provider.server_state` (one `GET /servers?name=`, 3 s; `running`/`initializing`/`starting` → `running`, `off`/`stopping` → `stopped`, else `unknown`; no token → `unknown`). No `pre_connect_hook`.
  - `remo_cli.providers.incus.instance_state` (`incus list NAME --format=json` on the Incus host, locally or over SSH; `Running` → `running`, `Stopped` → `stopped`, else `unknown`). No `pre_connect_hook`.
  - `remo_cli.providers.proxmox.instance_state` (`pct status VMID` on the node, locally or over SSH; `running`/`stopped`, else `unknown`; no recorded VMID → `unknown` without asking). No `pre_connect_hook`.

## Amendment 2026-12-21 (owner decision): cost notice on a CLI start

`remo shell`, `remo ide` and `remo resume` still start a stopped host without a prompt (naming it is the request, `confirmed=True`), but they now print the provider's `cost_notice` on stderr, once, before the start. `core/start_consent.notice_before_start(decision, host)` decides, so the CLI and Home share the words and the rule: a notice only when the host is billable and startable and `state_hook` reports `"stopped"`; nothing for `"running"`, nothing for `"unknown"` (the provider's `pre_connect_hook` still decides whether to start, and a notice could announce a start that does not happen), and no state query at all for a non-billable or non-startable provider. Never on stdout; `remo ide --stop` / `--logout` neither query nor print.

Latency: one extra bounded `state_hook` call per connect to a billable, startable host (EC2: one `describe_instances`, 3 s connect/read timeout, one attempt), running or not. There is no cheaper route under the current hook API: the state is known only inside `pre_connect_hook`, which prints its own progress, so learning it there would need a new hook signature or return value.

## Amendment 2026-12-22 (#381): the state query runs alongside the probe

Discovery used to call `state_hook` only after a host's probe failed. A stopped instance reached by direct SSH (not a tunnel that fails fast) makes the probe hang to its full timeout, so the query got only the deadline slack (`DEADLINE_SLACK_S`), often too little, and the host showed "no answer" instead of stopped, losing "Start and open".

`collect_inventory` now starts the query for every host whose provider declares `state_hook` (`core/ssh.declares_state_hook`, which reads the descriptor only) at the same time as that host's probe, on its own bounded worker pool, inside the same per-host deadline (`timeout + DEADLINE_SLACK_S`). The probe still decides: a host that answers is reachable, whatever the query said. A host that does not answer is stopped when the query said `"stopped"`, both when its probe fails and when its probe is still hanging at the deadline. A query still running at the deadline is abandoned and counts as `"unknown"`; it never holds up the page or another host. A host whose provider declares no `state_hook` is never queried.

Cost: one bounded read-only query per discovery for each host of a provider that declares `state_hook`, running or not (EC2: one `describe_instances`), where before only a silent host was asked. It never starts anything.
