# Data Model

There is no schema change. These are the entities this spec qualifies or
records.

## Registry entry (unchanged; registry v2)

| Field | Notes |
|---|---|
| `type` | Provider type, or the `ssh`/`local` pseudo-type |
| `name` | Unique per type; HOST_SCOPED providers use `<host>/<name>` |
| `host`, `user`, `instance_id`, `access_mode`, `region` | Connection metadata |
| provider-nested fields | e.g. `host_user`, driven by `descriptor.registry_fields` |

**Invariant (FR-011)**: The entry holds no secret, token, password or
private key. A test enumerates the keys a serialized entry may carry.

**Identity**: (`type`, `name`). The same short name under a different host,
region or type is a different entry (FR-010).

## Probe result (unchanged)

`ProbeResult{hosts, complete, incomplete_reason, warnings}`. A probe that
cannot ask at all raises `ProbeError`.

**Rule (FR-009)**: only `complete=True` may produce removals.

## Destroy outcome (behavior change, FR-002)

| Teardown result | Registry entry | Exit |
|---|---|---|
| returns (including "nothing to tear down") | removed | 0 |
| raises `ProviderError` | **kept**, re-run hint printed | the error's code (1) |
| interrupted (`KeyboardInterrupt`) | **kept**, re-run hint printed | interrupt propagates |
| declined, or EOF at the prompt | kept, teardown never ran | 3 |

## Teardown existence (FR-003)

| Probe observation | Classification | Teardown |
|---|---|---|
| Resource present | present | proceed |
| Definitive "not found" | absent | no-op, succeed |
| Any other error (auth, permission, daemon, unreadable state) | unknown | **fail** |

## Lifecycle evidence row (FR-012)

`provider × verb → kind ∈ {lane, run, not-run, limited}` plus a
reference. A `lane` row names a workflow job and step. A `run` row names a
recorded run id. A `not-run` row names the approval it needs. A `limited`
row names the scope limit and its tracking issue.
