# Evidence: browser editor, slices 1 to 3 (032)

What was checked, how, and what was **not** run. Nothing here is a live run
with a real browser, a real code-server or a real host: those are the owner
checks T049 and T064 in [tasks.md](tasks.md).

## Pins (T040, #334)

| Artifact | Architecture | SHA-256 | Compared with the publisher |
|---|---|---|---|
| code-server 4.150.0 | x86_64 | `d3f85e164e984c41c763fe15583a3c12644849fa353f10a04c48e96a5a4ff210` | matched GitHub's per-asset digest on the release page (owner check, 2026-12-17) |
| code-server 4.150.0 | aarch64 | `be3c30e6e4269081324c52347035f1cb50a9f2f7ff22ede7fe5a20a9a8894b59` | matched GitHub's per-asset digest on the release page (owner check, 2026-12-17) |
| Caddy 2.11.9 | x86_64 | `5b8cb7faf8726a2028ad96a66e54e6e81e8f361bc6175e5d22bbd997cc5177fb` | matched the checksums file published with the release (SHA-512 file, verified) |
| Caddy 2.11.9 | aarch64 | `5e377cff994fc9362a6fcf695c53f226cfca3a3ef85bd3a3687cf252d6310165` | matched the checksums file published with the release (SHA-512 file, verified) |

The code-server digests were computed from the downloaded release assets and
then matched by the owner, on 2026-12-17, against the per-asset digest GitHub
shows on the v4.150.0 release page. The pins live in
`ansible/roles/ide/defaults/main.yml`; the install verifies SHA-256 before
unpacking and refuses a placeholder.

## What the tests cover (offline)

| Area | Tests |
|---|---|
| Role: pinned download, digest check, idempotence, remote unix-socket door, local loopback door without a Caddy download | `tests/ansible/test_ide_role.py`, `tests/unit/test_ide_pins.py`, `tests/unit/test_local_setup_playbook.py` |
| Host launcher against a fake runtime and the real door helper | `tests/unit/test_remo_ide_host.py` (every skip and fail path: no marker, reference runtime, unsupported image, uid mismatch, not installed, recreate needed, other door mode, no engine) |
| Protocol surface (`capabilities.ide`, `ide.*` operations, dispatch, `projects delete` clean-up) | `tests/unit/test_remo_host_ide_surface.py`, `tests/unit/models/test_capability.py` |
| `projects move` retire clean-up (`remo-ide forget` on the source, marker kept in the backup; #371) | `tests/unit/test_host_move_verbs.py` |
| FR-031 mounts on every `up`, rebuild and launch | `tests/unit/test_ide_mounts_on_up.py`, `tests/unit/test_terminals_host_scripts.py` |
| macOS relay | `tests/unit/test_ide_bridge.py` |
| macOS readiness: `open` succeeds only once code-server answers HTTP through the bridge and relay; a crashed, mute or hanging-up editor, or a bridge that dies, fails `open` with status 5 and mints nothing (#374). Emulated: the harness's fake code-server answers (or not) on a local port and the fake runtime's `exec` relays to it | `tests/unit/test_ide_bridge.py` (`--probe`), `tests/unit/test_remo_ide_host.py` (macOS readiness section) |
| The launcher's locks are the kernel's (`flock`), released when a holder ends however it ends, so a live lock is never broken and none is inherited by the door, Caddy or a supervisor (#375) | `tests/unit/test_remo_ide_host.py` (`ide_lock` section) |
| A supervisor killed with SIGKILL: its watchdog ends the host editor, the in-container editor and the macOS bridge within seconds; the next `open` or `stop` reaps an orphan whose watchdog died too; `forget` reaps a supervisor it had to kill (#373) | `tests/unit/test_remo_ide_host.py` (SIGKILL section) |
| Workstation client (forward argv, probe, secret never printed) | `tests/unit/core/test_ide.py`, `tests/unit/providers/test_ide.py`, `tests/unit/cli/test_ide_cmd.py` |
| Local prerequisite (`caddy >= 2.11`) | `tests/unit/providers/test_local.py` |

## Owner checks run

- **Local host on macOS (part of T064), 5.0.0rc10.** The owner opened a
  project's browser editor on their Mac with `remo local` and reported that it
  worked: the macOS path (the host-side relay into the container's loopback,
  with a real code-server in a real container) ran end to end, and the editor
  opened in a browser. This is the owner's report of a single run. It does not
  cover the failure paths listed under "Not run".

## Not run

- A real code-server 4.150.0 serving a real workbench, through the door, in a
  real browser, on a Hetzner, EC2, Incus or Proxmox host (T049).
- A local host on Linux (T064).
- On a Mac, beyond the run above: a code-server that crashes at start, seen
  through the readiness probe (#374), and a supervisor killed with SIGKILL
  ending the bridged editor (#373).
- A sshd with `AllowStreamLocalForwarding` disabled: the refusal path is tested
  against a stub, not a real server.
