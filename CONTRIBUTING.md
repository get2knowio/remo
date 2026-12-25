# Contributing to Remo

## Development Setup

```bash
# Clone the repo
git clone https://github.com/get2knowio/remo.git
cd remo

# Install the dev tools; this is the environment the core tests run in
uv sync --all-extras --no-extra hetzner --no-extra ec2
```

## Making Changes

1. Create a feature branch from `main`
2. Make your changes, with tests and docs in the same change
3. Run the tests as CI does (below)
4. Submit a pull request; the template lists the checks it must pass

### Pull-request titles

A squash merge uses the pull-request **title** as the commit message, and
release-please builds the version bump and `CHANGELOG.md` from those messages.
So every pull-request title must be a
[Conventional Commit](https://www.conventionalcommits.org/) header,
`type(scope): summary` (scope optional, `!` after it for a breaking change),
for example `fix(cli): keep --json errors on stdout`. `pr-title.yml` checks it
on every title change; `update stuff` fails.

Allowed types: `feat`, `fix`, `perf` and `revert` (these reach the release
notes), and `docs`, `refactor`, `test`, `build`, `ci`, `chore` and `style`
(these do not). `feat` bumps the minor version, `fix` the patch, and `!` or a
`BREAKING CHANGE:` footer the major.

How `main` and releases are protected (required checks, pinned actions,
permissions, tracked files): [docs/governance.md](docs/governance.md).
Support claims in the docs must match [docs/support-matrix.md](docs/support-matrix.md),
whose rows need evidence: a CI job, a qualification record, or an issue that
says NOT RUN.

## Provider contract and entry point

A provider is a module of free functions plus one `ProviderDescriptor`
(metadata only: type name, verbs, options, connection hooks, registry fields).
The CLI generates its commands from the descriptor; nothing in `cli/` or
`core/` names a provider type. Built-ins register in
`src/remo_cli/providers/builtin.py`; a separate distribution registers through
the `remo.providers` entry point and declares the provider API version it was
built for. The conformance suite is the gate for both.

- Writing a provider, the error contract and the conformance suite:
  [docs/providers.md](docs/providers.md).
- Shipping one as a plugin (entry point, connection hooks, Ansible playbooks,
  renaming): [docs/provider-plugins.md](docs/provider-plugins.md).
- Failures raise the typed errors in `src/remo_cli/core/errors.py`; only the
  generated command wrapper turns them into exit codes.

## Generated types

The web console's TypeScript types are generated from the service's own
definitions and never edited by hand. After changing a service model or a
terminal control frame, regenerate and commit the four artifacts:

```bash
uv run python scripts/export_openapi.py
cd frontend && npm run generate:types
```

`tests/unit/test_schema_drift.py` and `npm run check:types-fresh` fail when they
are stale. Details: [docs/maintaining-generated-types.md](docs/maintaining-generated-types.md).
The console is frozen, so this matters only for security and breakage fixes.

## Running the tests as CI does

The core package and each first-party plugin are tested in separate
environments, so a core change cannot pass by accident on a plugin's
dependencies:

```bash
# core (what the `Tests` job runs on Python 3.13, 3.14 and 3.15)
uv sync --all-extras --no-extra hetzner --no-extra ec2
uv run --no-sync pytest

# each plugin, in its own environment
uv sync --all-extras
uv run --no-sync pytest plugins/hetzner/tests
uv run --no-sync pytest plugins/ec2/tests

# lint, formatting and types
uv run ruff check src/remo_cli scripts/release_manifest.py scripts/release_integrity.py
uv run ruff format --check --exclude src/remo_cli/web \
  src/remo_cli scripts/release_manifest.py scripts/release_integrity.py
uv run ruff format --check plugins/ec2 plugins/hetzner
uv run mypy src/remo_cli

# the docs gates alone (fast)
uv run --no-sync pytest tests/unit/test_docs_*.py tests/unit/test_architecture.py
```

Omit `--check` to apply Ruff formatting. The core formatting scope covers the
active Python CLI and release tools. The deprecated web console remains frozen.

- The transport tests start a real OpenSSH server on loopback; install
  `openssh-server` and `rsync` and set `REMO_REQUIRE_SSHD_FIXTURE=1` so a
  missing tool fails instead of skipping, as CI does.
- The tmux tests need tmux 3.4 or later (see "Test tmux Changes" below).
- The Tier 2 install suite runs the real built wheels through `install.sh`:
  `REMO_RUN_TIER2=1 uv run --no-sync pytest tests/tier2`.
- Frontend: `cd frontend && npm ci && npm run lint && npm run test && npm run build`.
- Provider smoke lanes create real hosts; only the Incus lane runs on pull
  requests. See the "Quality Gates" table in `CLAUDE.md`.

Some tests behave differently as root (permission checks pass that would fail
for a normal user). Run the suite as an ordinary user before trusting a
failure or a pass that involves file permissions.

## Reproducing an issue

A report a maintainer can act on has:

1. **Versions**: `remo --version`, and the host's tools version from
   `remo doctor NAME`.
2. **Where it ran**: workstation OS (and WSL2 if so), host kind (`remo local`,
   an added SSH host, or a provider and its region/node), and the transport
   (direct SSH, SSH over SSM, the SSM connector). Check the combination against
   [docs/support-matrix.md](docs/support-matrix.md) first.
3. **Exact steps** from a known state, the command you ran, what you expected
   and what happened.
4. **Diagnostics**: `remo doctor --json` (and `remo doctor NAME --json`) output;
   it is sanitized, so it is safe to paste. Add `-v` to the failing command for
   Ansible output if a host play failed. Never paste tokens, keys or
   `~/.config/remo/registry.json` contents you have not read.

Security problems are never reported in an issue: see [SECURITY.md](SECURITY.md).
The issue forms ask for all of the above.

## The web console is frozen

The in-repo web console (the `web` extra, `src/remo_cli/web/`, `frontend/`, `remo web ...`
and the `remo-web` image) is deprecated and frozen. Do not open pull requests that add features
to it; fixes for security problems and breakage are welcome. See
[docs/web-session-interface.md](docs/web-session-interface.md).

**Web console removal policy.** The web console will not be removed before the release after the one that ships a working browser IDE for every kind of host remo supports, and only after a check that nothing else depends on it; at least one release announces the removal in the changelog first.

Before the removal pull request, check that nothing else depends on the console: the
`web` extra and its entry in `install.sh --with`, the `remo-web` image and its Compose
example, `rc-image.yml`/`release.yml` image jobs, the `frontend/` CI job and the
generated-types gate, and any `remo web …` command named in other docs.

## Adding a Provider

Want to add a fifth cloud/host provider (DigitalOcean, Vultr, ...)? See
[`docs/providers.md`](docs/providers.md) — providers are a free-function
module + one descriptor registration, no existing CLI files to touch.

## Release Process

**remo is never uploaded to PyPI or TestPyPI** — not a stable release, not an
RC, not a plugin (Constitution IX). GitHub Releases is the only package channel:
every release is a GitHub release carrying the wheels, `manifest.json` and
build-provenance attestations, installed by `install.sh`. The GHCR `remo-web`
image is the only other published artifact (the in-repo web console it packages
is deprecated and frozen; see below).

Releases run through GitHub Actions in **two lanes**:

- **Stable releases** are automated by **release-please**. It watches
  Conventional Commits on `main` and maintains a "release PR" that bumps the
  version in `pyproject.toml` and updates `CHANGELOG.md`. **Merging that PR**
  creates the `vX.Y.Z` tag + a **draft** GitHub release, and the tag triggers
  `release.yml`, which publishes the draft once it is complete. One
  build produces the wheels (remo-cli plus every plugin) and `manifest.json`;
  those are attached to the GitHub release and attested. **The GitHub release
  assets are the release.** The image goes to GHCR. You never bump the version
  or tag a stable release by hand.
- **Pre-releases (RC/beta)** are **manual** — release-please stays out of them.
  Dispatch `dev-build.yml` with an explicit version to build the wheel in clean
  CI:

  ```bash
  gh workflow run dev-build.yml -f version=X.Y.ZrcN -f prerelease=true
  ```

  That attaches the wheels and `manifest.json` (the same artifact set a stable
  release carries) to a GitHub pre-release tagged **`rc-X.Y.ZrcN`**, which
  installs anywhere with no `gh` auth and no index, plugins included via `--with`:

  ```bash
  curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh \
    | bash -s -- --prerelease X.Y.ZrcN --with ec2,web
  ```

  Nothing is committed and nothing is uploaded anywhere but that pre-release.

### How a release is published (both lanes)

`release.yml` and `dev-build.yml` publish in the same fail-closed order (see
[SECURITY.md](SECURITY.md#release-integrity) for the user-facing summary):

1. **Qualify** (stable only): the `qualify` job runs
   `scripts/release_integrity.py required-checks --list release` against the
   tagged commit and waits up to 60 minutes for every check named in
   `.github/required-checks.json` to succeed. Missing, failed or still-pending
   after the wait → no release.
2. **Check**: `immutability` (no wheel file name already published on another
   release may change bytes) and, stable only, `check-metadata` (tag ↔
   `pyproject.toml` ↔ `uv.lock`; a pre-release stamps its version at build
   time, so its lockfile never matches). Then `sbom` writes
   `dist/sbom.cdx.json`.
3. **Upload** wheels + SBOM with `plan-uploads`: never `--clobber`; a re-run
   skips byte-identical assets and fails on a differing one.
4. **Attest** the wheels and the SBOM.
5. **Verify** the uploaded assets (`verify-release`).
6. **Attach `manifest.json` last** — the installability marker.

Both lanes stage the release as a **draft** and publish it (`--draft=false`)
only after step 6, so a failed run never leaves a visible, half-built release.
For a stable release, release-please creates the draft and the tag together
(`draft: true` + `force-tag-creation: true` in `release-please-config.json`,
#346): GitHub creates no tag for a draft until it is published, and without
the tag `release.yml` would never run. A stable run that fails leaves the
draft: fix the cause and re-run the failed `release.yml` jobs (a re-run reuses
the draft and skips byte-identical assets), or, with approval, delete the draft
and its tag.

**Plugin versions move in lockstep with remo-cli** (decided in #345). Every
release rebuilds every first-party plugin, and the `immutability` step refuses
a wheel file name that was already published with different bytes, so a plugin
cannot keep a version of its own. Each `plugins/*/pyproject.toml` therefore
carries remo-cli's version and requires `remo-cli>=` that same version; both
lines are marked `# x-release-please-version`, and release-please bumps them
with the root `pyproject.toml` (they are listed under `extra-files` in
`release-please-config.json`). `dev-build.yml` stamps a pre-release's version
into the plugins as well as remo-cli. `check-metadata` refuses a stable release
whose plugin wheels or `uv.lock` entries differ from the tag, and
`tests/unit/test_plugin_lockstep_version.py` catches drift on every pull
request. You never bump a plugin version by hand; a new first-party plugin
starts at remo-cli's current version and gets an `extra-files` entry.

Check the gates for any commit without publishing anything:

```bash
uv run python scripts/release_integrity.py required-checks \
  --repo get2knowio/remo --sha "$(git rev-parse HEAD)" \
  --contract .github/required-checks.json --list release --timeout 0
uv build --wheel --all-packages -o dist
uv run python scripts/release_integrity.py immutability --repo get2knowio/remo --dist dist
```

> **⚠️ The two tag namespaces are not interchangeable.** `release.yml` triggers on
> `tags: v*` and cuts a public, stable GitHub release + GHCR image (moving
> `latest`); `dev-build.yml` tags `rc-<version>` and publishes only a GitHub
> pre-release — it refuses to create a `v*` tag for exactly this reason. `v*`
> tags come only from release-please; never push one by hand.

> **⚠️ A stable release is public the moment its tag lands** — users and
> `remo self-update` pick it up straight away. Before merging a release PR,
> **validate the build locally first** (next section), and merge only with
> explicit approval.

### Test a release build locally (before releasing)

The released package version comes from **`pyproject.toml`** (via `uv build`) —
**not** from the git tag. So a local build produces the exact wheels that would
be released, and you can install and smoke-test them without publishing anything.

```bash
# 1. Set the version you intend to release in pyproject.toml, using the PEP 440
#    pre-release form (no separator before the suffix) when testing an RC, e.g.:
#        version = "2.3.0rc1"
#    This is what determines the wheel version.

# 2. Build every wheel (remo-cli + each plugins/* distribution) into dist/
uv build --wheel --all-packages -o dist

# 3. Install the built wheel into a throwaway environment (NOT your dev checkout)
#    and smoke-test it end to end:
uv venv /tmp/remo-rc
uv pip install --python /tmp/remo-rc/bin/python ./dist/remo_cli-2.3.0rc1-py3-none-any.whl
/tmp/remo-rc/bin/remo --version        # should print 2.3.0rc1
/tmp/remo-rc/bin/remo --help

# 4. If you were ONLY testing (not releasing yet), revert the version bump so it
#    doesn't accidentally land on main:
git checkout pyproject.toml
```

You can also hand a reviewer the built wheel directly (`dist/*.whl`), or let them
install a branch straight from git with **no build and no tag** at all:

```bash
# Install the tip of a branch (or main):
uv tool install --force "git+https://github.com/get2knowio/remo.git@<branch>"

# Or run it once, ephemerally, without installing anything:
uvx --from "git+https://github.com/get2knowio/remo.git@<branch>" remo --help
```

### Pre-release (RC/Beta) — manual

release-please does **not** cut RCs. An RC is always a GitHub pre-release made
by `dev-build.yml`; there is no other RC channel.

`dev-build.yml` builds the wheels in clean CI and attaches them to a GitHub
pre-release tagged `rc-<version>`. No local bump, nothing committed:

```bash
gh workflow run dev-build.yml -f version=2.3.0rc1 -f prerelease=true
# also publishes ghcr.io/get2knowio/remo-web:2.3.0rc1 (never `latest`);
# add -f image=false for a CLI-only RC
```

Testers install it by version, with no `gh` auth (add `--with ec2,hetzner,web` to
exercise the plugins and the console):

```bash
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh \
  | bash -s -- --prerelease 2.3.0rc1

# or the newest pre-release, whatever it is
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh \
  | bash -s -- --prerelease
```

This is reversible — delete the pre-release, re-cut the version. Verify the
published wheel afterwards:

```bash
URL=https://github.com/get2knowio/remo/releases/download/rc-2.3.0rc1/remo_cli-2.3.0rc1-py3-none-any.whl
uv venv /tmp/remo-rc && uv pip install --python /tmp/remo-rc/bin/python "remo-cli @ $URL"
/tmp/remo-rc/bin/remo --version    # should print 2.3.0rc1
```

> Prefer testing **without** publishing when you can — a local wheel or a
> `git+https://…@<branch>` install (see the local-test section) needs no tag at
> all.

### Stable Release — via release-please

You do **not** bump the version or push a tag by hand for stable releases:

1. Merge feature/fix work to `main` using Conventional Commits (`feat:`, `fix:`,
   `feat!:`/`BREAKING CHANGE:` for a major).
2. **release-please** opens (and keeps updating) a `chore(main): release X.Y.Z`
   PR that bumps `pyproject.toml` and `CHANGELOG.md`. Review it.
3. Before merging, validate the build locally at the PR's version (check out the
   release-please branch and run the local-test steps above).
4. **Merge the release PR** (with explicit approval). release-please tags
   `vX.Y.Z` + creates the GitHub release as a draft; the tag triggers
   `release.yml` to attach the wheels, `manifest.json` and attestations, publish
   the draft as its last step, and then publish the GHCR image and move
   `latest`.

Users install the stable release with:
```bash
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh | bash
```

See [docs/install.md](docs/install.md) for `--with`, pre-releases and `remo self-update`.

> **One-time setup — publish trigger:** the tag release-please creates must be
> authored by a token that can trigger workflows, or `release.yml` (wheels +
> Docker) won't fire (a tag made with the default `GITHUB_TOKEN` does **not**
> trigger `on: push: tags`). `release-please.yml` resolves the token in this
> order:
>
> 1. **GitHub App (recommended)** — set the org (or repo) Actions **variable**
>    `RELEASE_PLEASE_APP_ID` and the **secret** `RELEASE_PLEASE_APP_KEY` (the
>    App's private key). Install a GitHub App with **Contents: write** +
>    **Pull requests: write** on this repo. Short-lived, auto-minted, nothing to
>    rotate, tied to no personal account — and reusable across org repos.
> 2. **`RELEASE_PLEASE_TOKEN` PAT** — a personal access token (`contents` +
>    `pull-requests` write) as a fallback if you don't use an App.
> 3. **`GITHUB_TOKEN`** — automatic last resort: release PRs still open, but the
>    tag won't auto-publish until a maintainer re-pushes it.
>
> See `.github/workflows/release-please.yml`.
>
> **`uv.lock` is synced for you.** release-please bumps `pyproject.toml` but
> knows nothing about `uv.lock`, which records the project's own version too.
> The workflow now runs `uv lock` against the release branch and commits the
> result onto the release PR, and `tests/unit/test_lockfile_version.py` fails
> the build if the two ever disagree — so a drifted lockfile can't merge. If
> that test does fire, the fix is `uv lock` plus a commit.

### Version Numbering

We use [Semantic Versioning](https://semver.org/):

- **MAJOR.MINOR.PATCH** (e.g., `1.2.3`)
- **Pre-release**: append `-rc.N`, `-beta.N`, or `-alpha.N` (e.g., `1.2.3-rc.1`)

| Change Type | Version Bump |
|-------------|--------------|
| Breaking changes | MAJOR |
| New features (backward compatible) | MINOR |
| Bug fixes | PATCH |

### Required checks and auto-merge (maintainer action)

`.github/required-checks.json` is the deterministic pull-request gate: Python
3.13–3.15 tests (core and each plugin), Ruff + mypy, the frontend, the wheel
install smoke, Tier 2 install on Linux and macOS, the Docker image build, the
host scripts, fish completion, CodeQL and dependency review. Paid cloud smoke
tests and the scheduled cleanup run on `main`/schedule only and are never
required. `tests/unit/test_required_checks_contract.py` keeps the file in step
with the workflow job names.

The `main` ruleset currently requires only a subset. Applying the full list and
enabling auto-merge are repository-settings changes that only a maintainer can
make (tracked in #93):

```bash
# Show the ruleset and what it requires today
gh api repos/get2knowio/remo/rulesets
gh api repos/get2knowio/remo/rulesets/<ruleset-id>

# Required status checks to set on that ruleset (one context per name)
jq -r '.pull_request[]' .github/required-checks.json

# Allow auto-merge on the repository
gh api -X PATCH repos/get2knowio/remo -f allow_auto_merge=true
```

Edit the ruleset's "Require status checks to pass" rule (Settings → Rules →
Rulesets) to the names printed above.

## GitHub Actions Workflows

| Workflow | Trigger | Purpose |
|----------|---------|---------|
| `provision.yml` | Manual | Provision Hetzner server |
| `teardown.yml` | Manual | Teardown Hetzner server |
| `release-please.yml` | Push to main | Maintain the stable release PR (version bump + CHANGELOG); tag on merge |
| `release.yml` | Tag push (`v*`) | Qualify the tagged commit against `.github/required-checks.json`; build once; upload wheels + SBOM (never overwriting), attest, verify, attach `manifest.json` last; image to GHCR. Never uploads to PyPI |
| `pr-title.yml` | Pull request (title opened/edited) | Check the title is a Conventional Commit header (see [Pull-request titles](#pull-request-titles)) |
| `tmux-build.yml` | Pull request (`scripts/tmux/**`), manual | Build remo's static tmux; manual `publish` creates the non-latest release `tmux-<release>` (see [remo's tmux build](#remos-tmux-build)) |

## remo's tmux build

remo ships its own static tmux (spec 033), built from source by CI and
published as a GitHub release of this repository. Nothing about it goes to
PyPI, and it is not a remo release.

- **Build**: `scripts/tmux/build.sh <x86_64|aarch64> <out-dir> <release>` compiles tmux, libevent and
  ncurses statically against musl inside an Alpine image pinned by digest,
  from source tarballs whose SHA-256 are committed in
  `scripts/tmux/sources.sha256`. It checks them before unpacking and refuses
  to run while any value is a `REPLACE` marker. The tarball
  `tmux-<release>-linux-<arch>.tar.gz` holds `bin/tmux`, `terminfo/` and
  `licenses/`. A pull request that touches `scripts/tmux/**` or the workflow
  builds both architectures and keeps them as a workflow artifact; it never
  publishes.
- **Publish** (a maintainer, from the default branch; `<release>` is the tmux
  version and a rebuild counter, for example `3.8-r1`):

  ```bash
  gh workflow run tmux-build.yml --repo get2knowio/remo -f release=3.8-r1 -f publish=true
  ```

  This creates the release with the tag `tmux-3.8-r1`, both tarballs and
  `SHA256SUMS`, and attests both tarballs (`gh attestation verify <tarball>
  --repo get2knowio/remo`). Never reuse a release name: bump `-r<N>`.
- **Never "latest"**: the release is created with `make_latest=false`
  (`gh release create --latest=false`) and is not a pre-release.
  `install.sh` reads `releases/latest` and `remo self-update` the `v*` and
  `rc-*` tags, so a `tmux-*` release that became "latest" would break
  installs. After publishing, check that
  `curl -fsSL https://github.com/get2knowio/remo/releases/latest -o /dev/null -w '%{url_effective}\n'`
  still ends in `/tag/v<remo version>`.
- **Digests reach remo by hand**: copy the two SHA-256 values from the
  published `SHA256SUMS` into `ansible/roles/tmux/defaults/main.yml`
  (`tmux_sha256`, one entry per release and architecture; the role arrives
  with the switch to tmux). A release with no digest for both architectures
  fails the play and `tests/unit/test_tmux_pins.py`, and remo never installs
  a build it has no committed digest for.
- **Bumping a source**: change its file name, URL and version in `build.sh`
  and its digest in `sources.sha256` together (take the digest from a
  verified download, never from beside it), then publish a new `-r<N>`.
  Moving the Alpine image (its digest in `build.sh`) can move musl, which is
  linked into the binary: the build then fails until `MUSL_VERSION` and
  `scripts/tmux/licenses/musl-COPYRIGHT` match the image's musl.

## Updating the Installer

`install.sh` at the repo root is the one copy, served straight off `main`:

```
https://raw.githubusercontent.com/get2knowio/remo/main/install.sh
```

There is no publish step and no second copy to keep in sync — a merge to
`main` *is* the deploy. The installer is also served from each release tag
(`https://raw.githubusercontent.com/get2knowio/remo/<tag>/install.sh`):
`remo self-update` runs the installer of the release it is moving to, so the
installer always matches that release's manifest format. Note the URL is pinned to `main`, not to a tag: users
should always get the current installer, and pinning a *release* is what the
script's own `--version` flag is for.

Because it ships the instant it merges, treat a change to `install.sh` as a
change to production: run `bash -n install.sh` at minimum, and prefer testing
the raw URL from your own branch first —

```bash
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/<your-branch>/install.sh | bash
```

## Testing Changes

### Test tmux Changes

`remo-term` and the tmux configuration are tested against a real tmux 3.4 or
later on private sockets (`tests/unit/test_remo_term.py`,
`tests/unit/test_tmux_config.py`); install tmux first, since a missing tmux
**fails** those tests rather than skipping them. To try the role on a scratch
container (never against a project you care about):

```bash
remo incus upgrade <container> --only tmux
```

### Test Full Container Setup

```bash
remo incus create test-container --host <incus-host>
# ... test ...
remo incus destroy test-container --yes --host <incus-host>
```

### Test Installer

```bash
# Test the latest pre-release
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh | bash -s -- --prerelease --with ec2,web
```

`uv run pytest tests/unit/test_install_script.py` drives the real script against a
fake GitHub (fixtures built by `tests/unit/install_fixtures.py`).
