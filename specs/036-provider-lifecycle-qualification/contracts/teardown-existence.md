# Contract: teardown existence checks

The rule is "absent" only on a definitive not-found. "Could not ask" is
always a failure.

## Incus (`ansible/roles/incus_container_teardown`)

- `incus info <name>` is registered with `failed_when: false`.
- `exists = rc | default(1) == 0`
- `absent = rc | default(1) != 0 and (stderr | default('')) is search('(?i)not found')`
- Neither: the play fails with
  `Cannot determine whether container '<name>' exists: <stderr>`.

## Proxmox (`ansible/roles/proxmox_container_teardown`)

- Precheck: `test -d /etc/pve/lxc && test -r /etc/pve/lxc && test -x /etc/pve/lxc`.
  On failure: `Cannot read /etc/pve/lxc as <ansible_user>; Proxmox teardown needs root (or a user that can read pmxcfs) on the node — see #75.`
- The lookup runs grep without `|| true`. rc 0 means a match, rc 1 means
  absent, and rc ≥ 2 fails.
- An explicit `proxmox_container_vmid_input` (every registered entry has
  one) skips the hostname lookup but is checked, not trusted (review fix):
  it must be numeric; the precheck above applies; `<vmid>.conf` missing on
  the node means absent; a config whose `hostname:` is not the container's
  fails the play (the VMID was reused; FR-005) and nothing is destroyed.
- Before either path reports absent, `/etc/pve/nodes/*/lxc/` is searched:
  a config for the container on another cluster node fails the play.

## Hetzner, EC2

API modules with `state: absent` are idempotent. Auth and API errors fail
the play. This is an audit only, recorded in the evidence.

Structural tests (`tests/ansible/test_teardown_existence.py`) render the
`when`/`failed_when` expressions with Jinja against these cases:

- rc 0
- rc 1 with `Error: Instance not found`
- rc 1 with `Error: permission denied`
- a skipped (undefined) result

They also check that the Proxmox lookup no longer swallows errors.
