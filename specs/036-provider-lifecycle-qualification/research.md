# Research: Provider Lifecycle, Persistence and Registry Safety

The source audit was done on `main` at `bc1c32a`.

## R1 — #288 has two causes, one of which is already fixed

- **Decision**: Do not re-solve #288b's main cause. PR #325 made EC2
  `snapshot list/delete/restore` resolve only instances in `pending`,
  `running`, `stopping` or `stopped` (`_live_instances_named`). The failing
  job was a *re-run*, which reuses `INSTANCE_NAME=ci-<run_id>-aws`, so the
  lookup found the first attempt's terminated instance. That instance has
  no `BlockDeviceMappings`, which produced "Could not locate root volume".
  Spec 035's evidence records the same mechanism. On top of #325, add a
  bounded retry (`_get_root_volume_info`). It re-describes while a *live*
  instance has no root mapping (about 6 attempts with backoff, about 30 s in
  total, with injectable `sleep`). On exhaustion it raises a message that
  names the instance and its state.
- **#288a** (`dest '/tmp/ansible.XXXX' must be an existing dir`): the
  `tempfile` directory vanished between `get_url` and `unarchive`. That
  fits a reboot or tmp cleaning on the EC2 host during configuration,
  which is the same window as the SSM `TargetNotConnected` drop under
  investigation (#328, out of scope). **Decision**: download and extract
  into a fixed staging directory, `/var/cache/remo-deacon-<version>`
  (review fix: originally `/var/tmp`, where any local user could pre-create
  the fixed path and keep owning what root extracts and installs; the parent
  must be root-owned and the directory root-only, `0700`). Create
  it with `file: state=directory` before the download, *re-assert* it
  immediately before `unarchive`, and remove it in `always:`. `/var/cache`
  survives reboot. Re-asserting the directory makes a
  vanished directory recoverable. `get_url` with `checksum` re-downloads a
  file that is missing or does not match. Keep the digest pin.
- **Alternatives**: `retries:` on `unarchive` alone cannot recreate the
  directory. Moving the download to the controller would change the
  role's trust model (rejected).

## R2 — Destroy must not equate "failed" with "gone"

- **Finding**: `core/lifecycle.run_destroy` removes the registry entry in a
  `finally`, so the entry goes even when teardown raises or the user hits
  Ctrl-C. A paid resource can then keep running with no remo record.
  Spec 018 chose this to preserve pre-018 behavior. It conflicts with this
  spec's FR-002.
- **Decision**: Remove the entry only after `teardown()` returns. On an
  exception, the entry stays and the exception propagates unchanged, so
  `provider_command` maps it to the same exit code. Add one hint line
  ("'<name>' is still registered; re-run `remo <type> destroy` when <the
  provider> is reachable, or `remo remove <name> --forget` if it is
  permanently gone"). This uses `type_name` and `provider_label`, which
  `run_destroy` already receives, so no literal is needed. The hint is
  printed with `print_warning` before the re-raise. `KeyboardInterrupt`
  takes the same path, because `except BaseException` re-raises.
- **Alternatives**: a descriptor flag per provider to opt into keeping the
  entry (rejected as needless variation; the safe behavior is universal),
  or removing the entry when teardown reports "absent" (that case already
  returns normally, so the entry is removed).

## R3 — Teardown existence checks (FR-003)

- **Incus**: `incus info <name>` with `failed_when: false` treated *any*
  non-zero rc as "does not exist". **Decision**: the container is absent
  iff `rc != 0` and `stderr` matches `not found` (case-insensitive; Incus
  prints `Error: Instance not found` / `Error: Not Found`). Any other
  non-zero rc fails the play, with the stderr in the message.
- **Proxmox**: the VMID lookup greps `/etc/pve/lxc/*.conf` with `2>/dev/null
  … || true`, so an unreadable pmxcfs (a non-root node user) looks like
  "not found". **Decision**: first assert that `/etc/pve/lxc` is a readable
  directory (`test -r` and `test -x`). If it is not, fail with a message
  that names the node user and #75. Keep "no match" (grep rc 1) as absent.
  Treat grep rc ≥ 2 as an error.
- **Hetzner/EC2**: their teardown uses the provider APIs with
  `state: absent` (idempotent) and fails on auth or API errors. That needs
  only an audit; record it in the evidence.

## R4 — Forget path (FR-004)

- **Decision**: Add `remo remove NAME --forget`. The existing
  `providers/added.remove` refuses provider-managed entries; with
  `forget=True` it accepts them and confirms with
  `default=False`: "Forget '<name>' (<type>) from the local registry only?
  remo will not contact <type>; if the instance still exists it keeps
  running (and billing) and `remo <type> sync --all` can re-adopt it."
  `--yes` skips the prompt. `ssh` and `local` entries keep their existing
  paths. `--forget` on them is accepted and behaves exactly as today.
  Unknown names give the same not-found error, and the exit codes stay the
  same (0, or 1 on decline/not-found).
- **Alternatives**: `destroy --forget` would need a generated option on
  every provider, so it touches the factory (rejected). Hand-editing the
  JSON breaks Principle VII's single writer.

## R5 — Registry/reconcile qualification is mostly traceability

The audit found that the guarantees already exist:

| Guarantee | Implementation |
|---|---|
| Lock and atomic write | `registry_lock`, `_atomic_write_text`, `core/atomic_file.py` |
| Concurrency | `tests/integration/test_registry_concurrency.py` |
| Lock timeout | `test_registry_locking.py` |
| Migration | `test_registry_migration.py` |
| Newer version | `RegistryNewerVersionError` |
| Incomplete probe means no removals | `build_plan` |
| Plan/write race | `ReconcileConflictError` |
| Duplicate name in a probe | `AmbiguousPlanError` |
| Scope | `SyncScope.in_update_scope` / `in_removal_scope` |

**Decision**: Write a traceability table (FR → existing test id) in
`evidence.md`. Add tests only for the gaps the implementer confirms
missing. The candidates:

- a corrupt or truncated `registry.json` is byte-identical after a failed
  read and a failed mutate;
- the documented `known_hosts.v1.bak` restore round-trips;
- a serialized entry carries only the allowed non-secret keys;
- same short name in two incus hosts and two EC2 regions: sync of one
  scope never touches the other;
- a generic probe conformance check: for every registered descriptor's
  scope, an incomplete `ProbeResult` yields zero removals and a raising
  probe exits 1 with the registry unchanged. This runs at engine level,
  parametrized over `builtin_descriptors()`, with no provider literals in
  the assertion logic.

## R6 — Hetzner paid lane for #96

- Hetzner `resize` grows the persistent volume only (`resize_dimensions =
  (VOLUME_SIZE,)`; `hetzner_resize.yml` refuses to shrink).
- **Decision**: After `info`, add the step `remo hetzner resize
  "$INSTANCE_NAME" --volume-size 21` (default 20 GB, so the cost delta is
  negligible). Assert that `info` shows `Volume: 21 GB`. Then add a "fresh
  interpreter" phase: `uv venv "$RUNNER_TEMP/remo-fresh"` and
  `uv pip install --python "$RUNNER_TEMP/remo-fresh/bin/python" . ./plugins/hetzner`.
  Assert that `import hcloud` works there; it comes only from the plugin's
  declared dependency, never from create's pip fallback, because that
  interpreter never ran `create`. Run `resize --volume-size 22` and
  `destroy --yes --remove-volume` from that interpreter, and assert
  success. The existing `if: always()` Teardown stays as the safety net and
  tolerates an already-removed entry (`|| true`).
- **Disposition**: #96 stays open until a `main` run passes. Then Spec 019
  T059 can be checked.

## R7 — Incus memory limit (#19)

`remo incus create --memory N` already applies `limits.memory` through the
resize playbook after create, and `remo incus resize --memory N` changes it
live. No unit test pins the create path. **Decision**: add a unit test
(create forwards `memory` to `_run_resize_playbook`; a create-time resize
failure raises the "created but resizing failed" error). On the free PR
lane, create with `--memory 6144` and assert that `incus config get
ci-test limits.memory` equals `6144MiB`. Then `resize --memory 8192` and
assert again; raising the limit is safer than lowering it before the
devcontainer step. Document the recommendation in `docs/incus.md`.

## R8 — SSH readiness after auto-start (#10)

**Decision**: add `core/ssh.wait_for_tcp_port(host, port=22, timeout=120.0,
*, interval=2.0, connect=socket.create_connection, sleep=time.sleep,
clock=time.monotonic) -> bool`. It is provider-neutral. `connect` failures
(`OSError`) retry until `timeout`. In `auto_start_aws_if_stopped`, call it
only when the refreshed host's `access_mode` is not `ssm` and a public IP
exists. When it returns False, `print_warning` and continue. SSM mode keeps
the existing agent-online wait. sshd behind SSM cannot be probed without
opening a session, and that path belongs to spec 037's transport
qualification.

## R9 — Proxmox #75

Root (or `/etc/pve`-readable) node SSH, with Spec 035's verified host
identity, is sufficient for *secure* support today. The REST migration is
a robustness and least-privilege improvement, not a security blocker.
**Decision**: record Proxmox as limited scope in the docs and evidence
(no CI lane, node SSH as a user that can read `/etc/pve`). FR-003's fail-
closed teardown keeps the root-SSH model from silently mis-reporting. #75
stays open.
