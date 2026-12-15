# Quickstart: verify provider lifecycle, persistence and registry safety

## 1. Local verification (no cloud, no cost)

```bash
# Core suite, no plugins installed (as CI)
uv sync --all-extras --no-extra hetzner --no-extra ec2
uv run --no-sync pytest tests/unit/core/test_lifecycle.py tests/unit/cli/providers/test_incus_snapshot.py \
  tests/unit/providers/test_added_update_remove.py tests/unit/core/test_reconcile.py \
  tests/unit/core/test_registry_qualification.py tests/unit/core/test_ssh_wait.py \
  tests/unit/providers/test_incus_create_memory.py tests/ansible/test_deacon_role.py \
  tests/ansible/test_teardown_existence.py tests/unit/test_smoke_test_scope.py
uv run --no-sync pytest                      # full core suite (long; remote CI is the authority)

# Plugin suites
uv sync --all-extras
uv run --no-sync pytest plugins/ec2/tests plugins/hetzner/tests

# Lint, types, format, wheels (Tier 2; roles are package data)
uv run ruff check src/remo_cli plugins/ec2/src plugins/hetzner/src
uv run mypy src/remo_cli
uv run ruff format --check plugins/hetzner plugins/ec2
uv build --wheel --all-packages -o dist && scripts/check_plugin_wheels.sh dist
```

Expected results:

- Destroy keeps the registry entry on any teardown failure, and removes it
  after success ([contract](contracts/destroy-and-forget.md)).
- `remo remove NAME --forget` deregisters a provider entry only after
  confirmation.
- The teardown existence expressions classify not-found as absent and any
  other error as a failure
  ([contract](contracts/teardown-existence.md)).

Optional disposable checks (no cost):

- **Ansible**: run the deacon role against `localhost` in a throwaway
  container. Delete the staging directory between download and extract (or
  run the role twice) and confirm it recovers and cleans up.
- **Incus**: if Incus is available locally, run `remo incus create --name
  q036 --memory 2048`. Check `incus config get q036 limits.memory`, run
  `remo incus resize q036 --memory 3072`, check again, then run
  `remo incus destroy --name q036 --yes`. Then stop the Incus daemon (or
  remove the user from `incus-admin`) and confirm that `remo incus destroy`
  fails **and the registry still lists the entry**.

## 2. Free PR lane

The `incus` job of `smoke-test.yml` runs on every PR touching provisioning
paths. This spec adds the create-time memory limit and resize assertions.
The result comes from that PR's CI run.

## 3. Paid qualification checklist (NOT RUN; needs approval)

Every item below creates or changes billable resources. Each needs
explicit maintainer approval and the CI test account (or a disposable
personal one). Use a `ci-q036-*` name so `smoke-test-cleanup.yml` reaps
leftovers. When finished, run the billable audit in 3.6 and record run
ids in `evidence.md`.

### 3.1 Hetzner (on the scheduled lane after merge; first `main` run is the evidence)

The new steps run on push to `main`:

1. `resize --volume-size 21`, then check `info` for `Volume: 21 GB`.
2. Build a fresh interpreter and `import hcloud` in it.
3. From the fresh interpreter, `resize --volume-size 22`, then
   `destroy --yes --remove-volume`.

When they pass, check off Spec 019 T059 and close #96.

### 3.2 Hetzner snapshot restore (approval: Hetzner test project spend)

```bash
N=ci-q036-hz; remo hetzner create --name $N
ssh remo@<ip> 'echo before | sudo tee /var/tmp/marker; echo before > ~/marker'
remo hetzner snapshot create $N --name s1      # wait until list shows available
ssh remo@<ip> 'echo after | sudo tee /var/tmp/marker; echo after > ~/marker'
remo hetzner snapshot restore $N s1 --yes
ssh remo@<ip> 'cat /var/tmp/marker ~/marker'   # expect: before (server disk), after (home volume, not in the snapshot; #329)
remo hetzner snapshot delete $N s1 --yes; remo hetzner destroy --name $N --yes --remove-volume
```

### 3.3 EC2 stop/start, auto-start readiness, resize, restore (approval: AWS test account spend)

```bash
N=ci-q036-aws; remo ec2 create --name $N
remo ec2 stop --name $N --yes && remo ec2 start --name $N    # SSM-agent wait
remo ec2 stop --name $N --yes && remo shell $N               # auto-start before connecting; exit the menu
remo ec2 resize $N --volume-size <n+2>; remo ec2 info --name $N
remo ec2 snapshot create $N --name s1      # wait until list shows available; same two markers as 3.2 first
remo ec2 snapshot restore $N s1 --yes      # expect: root-disk marker before, home marker after (#329)
remo ec2 snapshot delete $N s1 --yes; remo ec2 destroy --name $N --yes --remove-storage
```

The port-22 readiness wait (#10) applies only to direct-access entries.
`remo ec2 create` provisions SSM access; a direct-access instance needs
the provisioning playbook's `aws_access_mode=direct` variable (advanced).
To exercise the wait, repeat the stop/start and stop/shell lines against
such an instance and check for `Waiting for SSH on <ip>:22...` before the
connection.

### 3.4 Destroy failure retention against a real provider (approval: as above)

Revoke the API credential mid-run, for example by pointing
`HETZNER_API_TOKEN` at an invalid token. Confirm that `destroy` fails and
the entry is kept. Restore the token, re-run `destroy`, and confirm the
entry is removed.

### 3.5 Proxmox (approval: access to a disposable Proxmox VE node)

Run `create`, `info`, `list`, `sync`, `upgrade`, `resize`, `snapshot
create/list/restore/delete` and `destroy` on a throwaway node. Then repeat
`destroy` as a node user that cannot read `/etc/pve`. Expect the fail-
closed error, with the entry kept.

### 3.6 Billable resource audit (read-only; approval: read access to the test accounts)

```bash
aws ec2 describe-instances --filters Name=tag:remo_resource_name,Values='ci-*' \
  Name=instance-state-name,Values=pending,running,stopping,stopped --query 'Reservations[].Instances[].InstanceId'
aws ec2 describe-snapshots --owner-ids self --filters Name=tag:remo,Values=true --query 'Snapshots[].[SnapshotId,Tags]'
aws ec2 describe-volumes --filters Name=tag:remo_resource_name,Values='ci-*' --query 'Volumes[].VolumeId'
curl -fsSL -H "Authorization: Bearer $HETZNER_API_TOKEN" 'https://api.hetzner.cloud/v1/servers?name=ci-'      # and /volumes, /images?type=snapshot
```

The expected result is an empty list for every query, apart from
resources of runs that are still in progress.
