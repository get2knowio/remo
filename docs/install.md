# Installing remo

Use the same installer for stable and pre-release versions that have a
`manifest.json` on GitHub Releases. Which workstations it supports (Linux,
macOS; WSL2 on Windows, native Windows refused) is in the
[support matrix](support-matrix.md#workstation).

```bash
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh | bash
```

## How it works

The release artifact set includes the `remo-cli` wheel, one wheel per
first-party provider plugin, and a `manifest.json` listing each wheel with its
SHA-256. The installer performs these steps.

1. Select the latest manifest-backed stable release, or honor the requested
   version or pre-release channel.
2. Download that release's `manifest.json` and require the wheel URLs to point
   to that release.
3. Download the requested wheels and verify each digest with `sha256sum` or
   `shasum -a 256`. Stop if neither tool is available.
4. Install from those files using one `uv tool install` command, or
   `pipx install` followed by one `pipx inject` per addition.
5. Record the installation in `install.json`.

If a digest does not match, nothing is installed.

## Channels

| You want | Command (after `\| bash -s --`) |
|---|---|
| Latest stable with a manifest | (nothing) |
| A specific stable release | `--version 5.0.0` |
| Newest pre-release with a manifest | `--prerelease` |
| A specific pre-release | `--prerelease 5.0.0rc1` (or `--version 5.0.0rc1`) |

Stable releases use `v<version>` tags. Pre-releases use `rc-<version>`
tags and the GitHub pre-release flag. GitHub Releases is the only package
channel for current Remo releases and first-party plugins.

Releases are staged as GitHub drafts, which the installer cannot see, and
published only once every asset and `manifest.json` is attached. A published
release may still lack a manifest because it predates the installer (or the
draft staging of stable releases), or was published by hand. If the newest
stable release has no manifest, the installer checks the 20 most recent
entries in GitHub's release list for a stable release with one. It reports the
version it selects or stops if none is available. `--prerelease` selects a
manifest-backed pre-release from the same list. Tool releases such as
`tmux-3.8-r1` are outside both channels.

The latest stable release at the time of this update is `v4.4.2`, which
predates the manifest. Check the [latest stable release](https://github.com/get2knowio/remo/releases/latest)
for `manifest.json` under Assets. Keep an existing stable installation until a
stable release includes the required assets. Choose `--prerelease` to evaluate
an RC or use a [source checkout](../README.md#other-ways) for features on `main`.

If a version named with `--version` or `--prerelease <version>` has no
manifest, the installer stops. `remo self-update` and the passive update
notice look for newer releases with a manifest on the recorded channel.

Both lookups use GitHub's API, which allows 60 unauthenticated requests per hour per IP; if that is exhausted the
installer says so and you can name the version instead.

## `--with`: web and plugins

```bash
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh \
  | bash -s -- --with ec2,web
```

- `web` is the browser console (the `remo-cli[web]` extra). It is deprecated and frozen: see
  [the web console notice](web-session-interface.md).
- Every other name is a provider plugin listed in the release's manifest today:
  `ec2` and `hetzner`. The accepted names come from the manifest, so a new
  first-party plugin needs no installer change. An unknown name stops the run
  before anything is downloaded and lists the accepted names.
- `--with` is repeatable and comma-separated; `REMO_WITH` is its environment twin
  (a flag wins).

### What a default install carries

A plain install (no `--with`) has no provider SDK and no provider Ansible
collection. Each first-party provider brings its own:

| Install | Python packages it adds | Ansible collections it adds on first use |
|---|---|---|
| default | `click`, `InquirerPy`, `ansible-core` | `ansible.posix`, `community.general`, `community.crypto` |
| `--with ec2` | `remo-provider-ec2`, `boto3` | `amazon.aws`, `community.aws` |
| `--with hetzner` | `remo-provider-hetzner`, `hcloud` | `hetzner.hcloud` |

Collections are installed the first time a playbook that needs them runs, each
plugin's under its own marker, so a machine that never uses EC2 never gets the
AWS collections. Without a plugin its command does not exist, and remo says how
to add it:

```text
$ remo ec2 create
Error: No such command 'ec2': the 'ec2' provider plugin is not installed. Install it with: curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh | bash -s -- --with ec2 (from a source checkout: uv sync --extra ec2)
```

## Additive, remembered installs (`install.json`)

After a successful install the installer writes `~/.config/remo/install.json`
(under `$REMO_HOME` if set, else `$XDG_CONFIG_HOME/remo`): the repo, channel,
version, installer and the sets of extras, plugins and third-party additions.

A later run installs the union of what is recorded and what you ask for, so
`--with hetzner` on a machine that already has `ec2,web` ends with all three.
`--without NAME` (or `REMO_WITHOUT`) removes an entry; removing something that is
not installed is a note, not an error. Re-running the same set changes nothing but
the timestamp. A dry run or a failed install never writes the record, and an
unreadable record is ignored with a warning.

## Third-party plugins

```bash
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh \
  | bash -s -- --with-pkg some-remo-plugin==1.2 \
      --with-url https://example.com/other_plugin-1.0-py3-none-any.whl
```

`--with-pkg` installs from an index; `--with-url` takes an https wheel URL. Both
are passed to uv/pipx as-is (they are not checksummed by remo), recorded, and kept
by later runs. Values may only contain letters, digits and `._:/@+=,~%-`.

Third-party plugins are **explicitly trusted by you**: they are not listed in
the release manifest, not covered by its checksums and not attested by remo's
release workflow. The installer says so whenever `--with-pkg` or `--with-url`
is in the install set. A plugin that fails to load never breaks the CLI;
`remo providers` lists it under "Skipped plugins" with the reason.

## Keeping up to date

```bash
remo self-update            # newest release on your channel, same set
remo self-update --check    # only report
remo self-update --yes      # no confirmation prompt
```

For a recorded install, `self-update` fetches `install.sh` from the release it is
moving to (`https://raw.githubusercontent.com/get2knowio/remo/<tag>/install.sh`)
and runs it with your recorded `--with`, `--with-pkg` and `--with-url`, so the
installer always matches the manifest format of the release it installs. The
passive "update available" notice after a command follows the same channel. A
source checkout is told to `git pull && uv sync`.

## Verifying a download

Beyond the manifest's digests, each wheel is attested with GitHub build
provenance:

```bash
gh attestation verify remo_cli-5.0.0-py3-none-any.whl -R get2knowio/remo
```

Each release also carries `sbom.cdx.json`, a CycloneDX inventory of the runtime
dependencies pinned in the release's `uv.lock`, attested the same way. The full
manual procedure is in [SECURITY.md](../SECURITY.md#how-to-verify-a-release).

## Trust model

| What | How it is trusted |
|---|---|
| `install.sh` itself | Fetched over HTTPS from the repository's `main` branch (or, for `remo self-update`, from the tag being installed). It is not signed; read it before piping it to `bash` if that matters to you. |
| uv bootstrap | If neither uv nor pipx is present, the installer runs uv's official HTTPS installer. Install uv or pipx yourself first to skip that step. |
| remo and first-party plugin wheels | Downloaded from the release, checked against `manifest.json`'s SHA-256 before anything is installed, and covered by build-provenance attestations. Release assets are never overwritten, and the release workflow refuses to publish a wheel whose file name was already published elsewhere with different bytes. |
| Third-party dependencies (click, boto3, …) | Resolved by uv/pipx from the package index **within the ranges the wheels declare**, at install time. They are not pinned to the release's lockfile; `sbom.cdx.json` records what the release was built and tested with. |
| Third-party plugins (`--with-pkg`, `--with-url`) | Installed as given, on your explicit request. Not checksummed or attested by remo. |

A failed install leaves the previous one in place: uv keeps the existing tool
environment when an install fails, and the install record is only rewritten
after success. pipx cannot undo `pipx install --force` once a later
`pipx inject` fails, so with pipx the installer copies the existing tool
environment aside before it starts and moves that copy back if any step fails,
together with the links pipx keeps in its bin folder. It says
`Restored the previous install (<version>)` and exits non-zero. If it cannot
take or restore the copy (pipx does not report its folders, or the copy fails),
it says so and prints the exact command that restores the previously recorded
version and set instead.

## Compatibility

The manifest pins plugins to the build they were released with, so an installer
run gives a coherent set. The runtime guard is unchanged: each plugin declares a
`REMO_PROVIDER_API_VERSION`, and remo skips a plugin whose version it cannot host,
with a reason in `remo providers`.

## Switching from a PyPI install

Earlier versions of `remo-cli` were published on PyPI. PyPI no longer receives
remo releases: the last version there stays frozen, so `uv tool upgrade remo-cli`
or `pipx upgrade remo-cli` will never find anything newer, and
`remo self-update` cannot move a PyPI install. A PyPI install still tells you
after a command when a newer GitHub release exists, and points here.

Once a stable release includes a manifest, run the installer to switch. A
successful install replaces the PyPI copy and removes any copy under the
other tool manager. Subsequent updates use `remo self-update`.

```bash
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh \
  | bash -s -- --with ec2,web
```

Choose the `--with` list from what you had (`remo providers` shows the plugins).

## Notes

- Bash 3.2 (stock macOS) is enough; the installer needs no `jq` or `python3`.
- `remo cp` needs GNU rsync 3.0.0 or newer on the workstation (3.2.4+
  recommended). macOS ships `openrsync`, which `remo cp` refuses: run
  `brew install rsync` ([copy rules](transports.md#copy-rules)).
- Parity with try-hola/hola's `cli-install.sh`: `--version`, `--prerelease`
  (alias `--pre-release`), `REMO_VERSION`, `REMO_PRERELEASE`, `REMO_REPO_SLUG`.
- remo 5 needs Python 3.13 or later on the workstation (ansible-core 2.22,
  the first release that runs on Python 3.15, requires it). With uv this
  costs nothing: uv fetches a suitable Python when the system one is older.
  pipx installs into the Python it runs on, which for a distribution's pipx is
  the system Python (3.11 on Debian 12, 3.12 on Ubuntu 24.04). The installer
  warns when it can tell; point pipx at a newer Python with
  `PIPX_DEFAULT_PYTHON=/path/to/python3.13`, or install uv and run the
  installer again. Hosts are unaffected: ansible-core 2.22 still manages hosts
  with Python 3.9 or later, so Ubuntu 22.04 and Debian 12 hosts keep working.
- Windows shells (Git Bash, MSYS2, Cygwin) are refused; use WSL2.
- `--dry-run` reads release metadata and the manifest, then prints the install
  commands using wheel URLs in place of local files. It skips wheel downloads
  and installation.
