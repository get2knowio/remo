# Release baseline

Observed 2026-12-12. Source SHA [`01d631cca298d9d2e90f6cccad31274022ca5906`](https://github.com/get2knowio/remo/commit/01d631cca298d9d2e90f6cccad31274022ca5906).
The package metadata and release-please manifest say `4.4.2`.

## Source and artifacts

| Ref | Observed evidence | Qualification |
| --- | --- | --- |
| [`v4.4.2`](https://github.com/get2knowio/remo/releases/tag/v4.4.2) | GitHub's latest stable; tag commit `18d0e13aaf0819f52ff7e33f88703962ce404f26`; no assets | BLOCKED for the Spec 031 default install, exact pin, and stable migration/upgrade |
| [`rc-5.0.0rc3`](https://github.com/get2knowio/remo/releases/tag/rc-5.0.0rc3) | Pre-release; tag commit `acb88d8d61bbeb902c1cd8e654caabb955e3f588`; one manifest, CLI and both provider wheels | PASS on Linux x86-64 with uv for clean install and legacy-to-RC migration |
| [`tmux-3.8-r1`](https://github.com/get2knowio/remo/releases/tag/tmux-3.8-r1) | Helper release at the source SHA above, two tarballs and SHA256SUMS, no product manifest | PASS classification, excluded from product release lookup |

GitHub reports these RC3 asset digests. The installer verified the selected
wheel files against their manifest during both live installs.

| Asset | SHA-256 |
| --- | --- |
| `manifest.json` | `c5c8b547b21c0fef306afa648b1f86e980fb144588aa91afdc7181a83bb5f826` |
| `remo_cli-5.0.0rc3-py3-none-any.whl` | `132f79769405941ad483e3fe487aa866bebf901014934c7f2eea00c9dc0bc1ff` |
| `remo_provider_ec2-0.1.0-py3-none-any.whl` | `b435b5cd570ddf1d0185ba6ddca84b513295d4fa10411bdd907d4dc3aab0c652` |
| `remo_provider_hetzner-0.1.0-py3-none-any.whl` | `d4eaee9d26e4b46247af052cd78257faadaf11358c742cbc2a315d7025c75065` |

[Spec 031](../031-install-path/spec.md) owns installer and update code.
[Spec 033](../033-tmux-terminals/spec.md) has a helper artifact on main and
pending terminal qualification ([#311](https://github.com/get2knowio/remo/issues/311),
[#314](https://github.com/get2knowio/remo/issues/314)).
[Spec 032](../032-browser-session/spec.md) is a draft and follows Spec 033.
[#52](https://github.com/get2knowio/remo/issues/52) was still open at review.
[PR #229](https://github.com/get2knowio/remo/pull/229) fixed its original
report, and the current workflow regression test exercises the fix.

## Tests and scope

- [Main CI](https://github.com/get2knowio/remo/actions/runs/47651019324)
  passed 15 jobs at the source SHA, including core and EC2 and Hetzner on
  Python 3.11–3.13, Linux wheel-install smoke, macOS host scripts, fish,
  frontend, Docker architectures, lint and types.
- [Provider smoke](https://github.com/get2knowio/remo/actions/runs/47894516824)
  passed EC2, Hetzner and Incus at that SHA.
  [CodeQL](https://github.com/get2knowio/remo/actions/runs/47859099733)
  passed at the same SHA. The Incus PR lane and the paid main/scheduled lanes
  remain distinct.
- In a Linux x86-64 container with uv 0.13.9, the default install dry run
  and `--version 4.4.2` both exited 1 with no release manifest.
  `--prerelease --with ec2,hetzner --dry-run` selected RC3.
  An exact RC3 install succeeded, reported `remo 5.0.0rc3` and loaded
  both provider plugins. `remo self-update --check` exited 0 on RC3. A separate
  pinned RC2 install upgraded through `remo self-update --yes` to RC3 and
  retained both providers.
- An isolated index install of `remo-cli==4.4.2` survived a failed default
  stable install. Explicit migration to RC3 then succeeded with both plugins.
- On the feature branch, 326 targeted tests passed, including installer,
  update, manifest, release classification and docs checks. Both provider
  suites passed (EC2 144, Hetzner 143), as did the wheel-install smoke,
  Ruff, mypy and Bash syntax. The full local core suite did not complete
  within four minutes and reported errors in Docker-backed fixtures. An
  independent build of the fixture package layer reproduced an Alpine
  repository TLS trust failure. Branch CI is required before merge.
- NOT RUN here: macOS and WSL2 live installs, pipx live migration, SSM
  enrollment, Proxmox and paid providers, interactive terminal and IDE
  qualification, and an upgrade or rollback against a complete stable
  product release. Main CI and prior smoke are evidence for their own runs.
  Native Windows is outside the supported workstation scope.

## Stable promotion blocker

An approved installer-focused stable release could restore the stable wheel
install independently of the tmux and IDE changes. Version and promotion
remain pending owner approval. Claims about shared SSH and browser IDE
sessions depend on Spec 032 and its real environment tests.

Before approval, qualify an exact RC with clean installs, upgrade from a
legacy index install, rollback, and the intended platform matrix. Use
release-please for stable promotion. Confirm the stable GitHub release has
the full CLI and first-party plugin wheel set, SHA-256 manifest and
attestations. Repeat default and pinned installation and self-update with
those assets. Publication remains outside this verification run.
