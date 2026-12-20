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
- Called by discovery only for a host that did not answer its probe, within the host's remaining budget (abandoned at the deadline like the probe itself).
- `PROVIDER_API_VERSION` stays `1`. A plugin that wants to load on an older core sets it with `dataclasses.replace` only when `"state_hook" in ConnectionSpec.__dataclass_fields__` (same pattern as `cost_notice`).
- A host is offered "Start and open" only when its provider declares both `state_hook` and `pre_connect_hook`; starting goes through `pre_connect_hook` after the person's consent (billable providers: the page shows `cost_notice` first). Billable, startable and consent required are decided in one place, `core/start_consent`, which `remo shell`/`remo ide` auto-start use too (#379).
- First-party implementation: `remo_provider_ec2.provider.instance_state` (`describe_instances` only; `pending`/`running` → `running`, `stopped`/`stopping` → `stopped`, else `unknown`).
