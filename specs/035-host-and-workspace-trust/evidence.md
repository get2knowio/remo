# Trust verification

The source audit used `main` at `94dd3e64a8f93189980bd298c3058da60f65047b`.
Local checks ran on Linux with Python 3.12 and OpenSSH 10.0p2.

## Baseline review

- [#299](https://github.com/get2knowio/remo/issues/299) applies to the shared
  confirmation helper. EOF now declines the requested action.
- [#306](https://github.com/get2knowio/remo/issues/306) and
  [#310](https://github.com/get2knowio/remo/issues/310) apply to the executable
  downloads and the reference runtime. See the provisioning role defaults
  for the exact artifact versions and digest pins.
- [#8](https://github.com/get2knowio/remo/issues/8) and
  [#9](https://github.com/get2knowio/remo/issues/9) refer to the original Bash
  provider implementation. Current provider tooling builds argv in Python.
  This change also quotes all host-protocol arguments where SSH and the
  local host transport reassemble the command for a shell.
- [#33](https://github.com/get2knowio/remo/issues/33) tracks a separate
  credential-broker branch. The broker code is absent from the reviewed
  source. Existing registry validation and web log redaction remain in use.

## Local verification

| Area | Evidence |
| --- | --- |
| Prompt consent | 206 tests passed across confirmation, shell, resume, and self-update. |
| Host command rendering and log redaction | 197 tests passed across host-protocol wrappers, project operations, and web log redaction. |
| OpenSSH identity | Ansible refused an unknown server key, ran a harmless command with the pinned key through an SSH alias and a custom port, and refused the rotated key. The server listened on loopback and used an isolated known-hosts file. |
| Provisioning assets | All four pinned binary archives and the reference npm package matched their published digests. Fourteen targeted tests passed with one pre-existing skip. Disposable Ansible runs verified refusal before replacing an existing tool and installation of the pinned tools. Deacon and the reference CLI reran without changes. |
| Workspace trust | 282 launcher and workspace tests and 84 console, adoption and redaction tests passed. A disposable run of the checksum-verified Deacon binary refused an unapproved host hook and recorded an explicit approval in its own scratch store. No container was started in that run. |
| Core regression suite | 3,774 passed and 21 skipped across unit, Ansible and image checks. SSH configuration and connector role checks ran in the separate SSH suite (139 focused tests passed). |
| Provider and wheel checks | 144 EC2 and 143 Hetzner tests passed. All three wheels built, plugin-install smoke passed, and Ruff and mypy passed. |

## Deployment qualification

- Live Incus, Proxmox, Hetzner, EC2 and SSM provisioning checks were NOT RUN.
  Qualified provider paths require a test account or a separately managed host.
- Local Docker-backed SSH integration requires host access to the Docker
  bridge. The loopback test provides live OpenSSH coverage here. The branch
  still requires the GitHub CI matrix and the Incus pull-request smoke job.
- Fresh EC2 and Hetzner instances need a verified host key before the
  configuration stage. This change merged without that bootstrap, and the
  paid EC2 and Hetzner smoke jobs on `main` failed at provisioning from its
  merge onward. The follow-up gives each new server a one-time host key
  through cloud-init, pins it, and replaces it with the server's own key over
  the first verified connection (docs/ssh-host-trust.md). A loopback OpenSSH
  run of the shared tasks verified the bootstrap pin, the promotion, the
  retirement of the bootstrap key, the replacement of a stale pin for a
  reused address, and a resumed run. A manually dispatched paid smoke run on
  the follow-up's branch ([run 49448636945](https://github.com/get2knowio/remo/actions/runs/49448636945))
  passed every Hetzner step on a new server: bootstrap pin, promotion to its
  own Ed25519 key, retirement of the bootstrap key, strict SSH, `info`,
  snapshots and teardown. On EC2 the first attempt completed the same
  bootstrap, promotion and retirement, then lost its SSM session
  (`TargetNotConnected`) at the Docker service step, as a run on `main` had
  before this change. The re-run passed provisioning, strict SSH over SSM
  and `info`, then failed at `snapshot list`. That command resolved the
  reused instance name to the first attempt's terminated instance, because
  its name lookup, like `snapshot delete` and `snapshot restore`, does not
  exclude terminated instances. This is a separate defect that only a
  re-run within about an hour of a teardown hits.
- [Deacon v0.5.0](https://github.com/get2knowio/deacon/releases/tag/v0.5.0)
  predates the [upstream dependency updates](https://github.com/get2knowio/deacon/pull/810) for
  RUSTSEC-2026-0649, RUSTSEC-2026-0650 and RUSTSEC-2026-0659. Validation of the
  version and download digest does not qualify that release for security.
  Review a patched upstream release before qualifying Deacon. The reference
  runtime is available as an explicit per-host choice.
- tmux and browser IDE deployment qualification stays with Specs 033 and 032.
