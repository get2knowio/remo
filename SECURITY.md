# Security Policy

## Supported versions

**Status: rolling.** The latest release is supported.

Security fixes ship in a new release on the latest supported line. We do not backport them unless a table here says so.

Which platforms remo supports, and the evidence behind each row, is in
[docs/support-matrix.md](docs/support-matrix.md).

## Security model

remo is a workstation CLI that provisions and configures development hosts
over SSH. The older web console (`remo web`), which opens terminals on those
hosts from a browser, is deprecated and frozen: it gets only fixes for security
problems and breakage, and the points below about it apply to existing
installations.

### What remo trusts

- **The operator**: the account that runs remo on the workstation. remo acts
  with that account's SSH keys and provider credentials.
- **Registered hosts, once their SSH host key is verified.** A host that remo
  provisions or configures gives the `remo` user passwordless `sudo`, so remo
  treats each host as belonging to the operator.
- **Provider APIs** (Hetzner Cloud, AWS, Incus, Proxmox), reached with the
  operator's own credentials.
- **A project's Dev Container configuration, only after the operator approves
  that workspace.** Registering, cloning or adopting a project does not grant
  that trust; see [docs/workspace-trust.md](docs/workspace-trust.md).
- **For `remo web`: anyone who can reach it on the network.** It has no login
  screen; see [its security boundary](docs/web-session-interface.md#security-boundary).

### What it protects, and from whom

- **Host identity, against an impostor or a machine in the middle.** SSH host
  keys are checked strictly. A first connection needs a verified key, and a
  changed key stops the connection. A Hetzner server or EC2 instance that remo
  creates is pinned to a one-time bootstrap key before the first connection;
  see [docs/ssh-host-trust.md](docs/ssh-host-trust.md).
- **Releases, against tampered downloads.** See
  [How to verify a release](#how-to-verify-a-release).
- **The operator's secrets, against the web console and its logs.**
  `remo web push` sends the registry and verified host keys and authorizes the
  console's own SSH key; the operator's private key and provider credentials
  stay on the workstation. The console redacts keys, AWS credentials and tokens
  from its logs and from errors sent to the browser. Terminal tokens are
  single-use, expire after 30 seconds by default, and never appear in a URL.
- **The console's setup API, against callers without a pairing code.** It
  answers `404` unless an operator has opened a pairing session, and each
  pairing code is short-lived and single-use.
- **Hosts behind an SSM connector, against over-broad callers.** IAM limits
  callers to the `remo-attach` document, and the connector reaches each host
  with its own SSH identity, never the caller's; see
  [docs/ssm-connector.md](docs/ssm-connector.md).

### What it does not protect against

- **Anyone who can reach `remo web`.** Network access to it is equivalent to
  SSH access to every registered host. Run it only on a network you trust, or
  behind a reverse proxy you control.
- **A compromised workstation or operator account.** remo runs with that
  account's keys and credentials.
- **Other users and processes on a host.** A host is not a sandbox between
  projects: sessions run as the `remo` user, which has passwordless `sudo`.
- **A trusted project's own code.** Once a workspace is approved, its host-side
  hooks run as the host account and can use that account's files and
  credentials.
- **Dependencies and plugins remo does not pin.** Third-party dependencies are
  resolved from the package index within the ranges the wheels declare, and
  plugins added with `--with-pkg` or `--with-url` are installed as given; see
  the [trust model](docs/install.md#trust-model). `install.sh` itself is not
  signed.

### Where secrets and credentials live

- **SSH keys** stay in the operator's `~/.ssh` and are used through OpenSSH.
  Verified host keys are pinned in `~/.ssh/known_hosts`.
- **Provider credentials** stay where each provider's tooling keeps them:
  `HETZNER_API_TOKEN` in the environment, and the standard AWS credential chain
  (`~/.aws`, `AWS_PROFILE` or environment variables). remo does not copy them.
- **The registry** (`~/.config/remo/registry.json`) lists hosts, addresses and
  SSH users. It holds no credentials.
- **`remo web`** uses its own SSH key pair in its state volume (adopted mode),
  or read-only mounts of the operator's SSH key and, optionally, `~/.aws`
  (bind-mount mode); see
  [what each mount is for](docs/web-session-interface.md#what-each-mount-is-for).

### How to verify a release

`install.sh` already checks every wheel's SHA-256 against `manifest.json` and
installs nothing on a mismatch. To verify by hand:

```bash
TAG=v5.0.0   # or rc-5.0.0rc1
gh release download "$TAG" -R get2knowio/remo -p manifest.json -p 'remo_cli-*.whl'
sha256sum remo_cli-*.whl            # macOS: shasum -a 256 remo_cli-*.whl
grep remo_cli manifest.json         # the sha256 must match

gh attestation verify remo_cli-*.whl --repo get2knowio/remo
```

`gh attestation verify` succeeds only for a file whose digest was attested by
this repository's release workflow. The same command works for each plugin
wheel and for `sbom.cdx.json`. How a release is built and published is in
[Release integrity](#release-integrity).

## Release integrity

remo is distributed only through GitHub Releases, never through PyPI or
TestPyPI. Every release (stable `vX.Y.Z` tags created by release-please, and
pre-releases tagged `rc-X.Y.Z…`) is published by GitHub Actions in this order,
and any failed step stops the run before the release becomes installable:

1. **Qualify** (stable releases): the required checks listed in
   `.github/required-checks.json` must have passed on the exact tagged commit.
   A missing, pending or failed check blocks publication.
2. **Check**: no wheel name that was already published on any earlier release
   is rebuilt with different bytes, and (stable releases) the release metadata
   is consistent (tag, project version, lockfile).
3. **Upload** the wheels and `sbom.cdx.json` (a CycloneDX inventory of the
   runtime dependency closure pinned by `uv.lock`). Assets are **never
   overwritten**: a re-run skips an asset whose bytes are identical and fails on
   one that differs.
4. **Attest**: build-provenance attestations are created for every wheel and
   the SBOM.
5. **Verify** the uploaded assets: every listed wheel is present, every digest
   matches the manifest, and every attestation's subject digest matches.
6. **Attach `manifest.json` last.** The manifest is the installability marker:
   `install.sh` only installs a release that has one, so a run that stops early
   leaves nothing installable behind.

Every release, stable and pre-release, is staged as a draft and published
only after step 6, so a run that stops early leaves no public release. Release
assets of the separate helper-tool releases (for example the tmux builds) are
not part of this pipeline. Publishing a stable release always needs explicit
maintainer approval (merging the release-please pull request).

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues.**

Instead, use GitHub's private vulnerability reporting:

1. Go to the [Security tab](https://github.com/get2knowio/remo/security) of this
   repository.
2. Click **Report a vulnerability** to open a private advisory.

Please include:

- A description of the vulnerability and its impact.
- Steps to reproduce, or a proof of concept.
- The affected version(s) and, if known, any suggested remediation.

The maintainer, [@pofallon](https://github.com/pofallon), acknowledges every report within 7 days. Once a report is confirmed, we share a plan for the fix; we do not promise a fix date. We follow a 90-day coordinated-disclosure window.

## Repository governance

How changes reach `main` and releases (protected refs, required checks,
workflow permissions, action pinning, dependency updates, tracked files) is
described in [docs/governance.md](docs/governance.md).
