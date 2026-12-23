# Feature Specification: Release Supply Chain, Plugin Packaging and Qualification Gates

**Feature Branch**: `038-release-supply-chain`

**Created**: 2026-12-16

**Status**: Draft (amended 2026-12-23: stable releases staged as drafts, #346; automatic pipx restore, #343; see "Amendment 2026-12-23")

**Input**: User description: "Finish the release-integrity half of spec 031 (one install path) on top of spec 034's release baseline: immutable exact-version first-party wheels, a manifest that stays the last-published, fail-closed installability marker, attestations and completeness verified before a release becomes installable, no changed bytes on a public tag, an SBOM / dependency inventory, provenance and subject-digest verification; an assessed and documented trust model for dependency resolution, installer bootstrap and third-party plugins; Tier 2 wheel qualification from clean Linux and macOS (WSL2 recorded NOT RUN) covering plugin add/remove, the provider API handshake, core without extras, exact compatible first-party plugins, unknown/broken plugin diagnostics, upgrade/rollback and tampered/partial releases; a deterministic PR gate contract kept separate from the paid main/scheduled smoke lanes; an exact-candidate qualification ledger; and a stable channel that never publishes a partially qualified product. No publish, tag or release without owner approval; never PyPI." Anchors: #93, #94, #114 (open); #306, #310, #52, #288 (closed before this spec — verified, not redone).

## Context

Spec 031 made GitHub Releases the only package channel: every release carries
the `remo-cli` wheel, each first-party provider plugin wheel, `manifest.json`
(SHA-256 per wheel) and build-provenance attestations, and `install.sh`
verifies every wheel against the manifest before installing. Spec 034 recorded
a dated release baseline and found the stable default install blocked because
the newest stable release predates the manifest.

What is still missing is the *publication* half of the integrity story and the
evidence that a candidate is qualified:

- The stable workflow attaches the manifest *before* generating attestations,
  so a release can become installable while its provenance does not yet exist,
  and nothing re-checks the assets that actually landed on the release.
- The manifest upload replaces any existing asset of the same name, so a
  re-run can change the bytes behind a public tag.
- The pre-release workflow attaches wheels and manifest in one step to a
  release that is public from its first second.
- First-party plugin wheels keep one version (`0.1.0`) across releases while
  their contents change, so one exact version can name different bytes.
- No SBOM or dependency inventory is published, and the trust placed in
  dependency resolution, the installer bootstrap and third-party plugins is not
  written down.
- The stable workflow re-runs only the core test suite; it does not confirm
  that the deterministic PR gates passed on the tagged commit.
- Real-wheel install qualification (upgrade, rollback, plugin add/remove,
  tampered and partial releases) exists only as shimmed unit tests and one
  Linux venv smoke job.

## Clarifications

### Session 2026-12-16 (scoping against shipped work, main at 7ad6eae)

- Q: Is this a new spec or a continuation of 031/034? → A: A follow-on spec that consumes 031's manifest/installer contract and 034's baseline unchanged; it does not redefine either. The manifest's normative line layout and `format: 1` stay as they are (installed `install.sh` copies parse it).
- Q: #306 (deacon/Zellij digests), #310 (pinned devcontainers CLI), #52 (pre-release suffix detection), #288 (smoke flake) — in scope? → A: No. All four are closed on `main` with regression tests (`tests/ansible/test_provisioned_tool_integrity.py`, `tests/unit/test_tmux_pins.py`, `tests/unit/test_release_prerelease_detection.py`). This spec only keeps those guards green.
- Q: #94 (boto3 extra, per-provider collections)? → A: Its substance shipped: boto3 is a dependency of the EC2 plugin distribution, not of `remo-cli` (#258), and plugin collections install from each plugin's own `requirements.yml` under a per-plugin marker (`core/ansible_runner.py`). This spec adds a test that core's dependency set and core's collection requirements stay provider-free, and recommends closing #94.
- Q: #114 (native arm64 image builds)? → A: Out of scope. Renaming the `Docker image (amd64 + arm64)` check would leave the active `main` ruleset requiring a check that never reports, blocking every PR until an admin edits the ruleset in the same moment. It stays open and is listed as a follow-up that must ship together with the ruleset edit.
- Q: Where does the "stage as draft" requirement apply? → A: To pre-releases, whose release object `dev-build.yml` creates itself: create as a draft, upload, attest, verify, attach the manifest, then publish. Stable releases are created by release-please before `release.yml` runs; whether release-please should create drafts instead is OPEN (owner decision OD-2), and until decided the stable path relies on the manifest-last marker plus pre-manifest verification. (**Amended 2026-12-23**: OD-2 decided — stable releases are drafts too; see "Amendment 2026-12-23".)
- Q: How is "no changed bytes on a public tag" enforced on re-runs? → A: Uploads never overwrite. Before each upload the workflow reads the release's existing assets: an asset with the same name and the same SHA-256 is left as is (an idempotent re-run); the same name with a different digest fails the run before anything is changed.
- Q: How is "one exact version = one byte sequence" enforced for first-party wheels? → A: Before publishing, every built wheel file name is compared with the same file name on every earlier published release; a matching name with a different digest fails the run, naming the wheel and the earlier release. Wheels with unchanged sources rebuild byte-identically (the build backend is reproducible by default), so unchanged plugins pass. How plugin versions advance when their sources change is OPEN (owner decision OD-1).
- Q: Which checks must have passed before a stable release publishes? → A: The deterministic required-gate set committed in the repository (`.github/required-checks.json`), evaluated on the exact tagged commit; any check missing, pending past a bounded wait, or not successful fails the release before any asset is uploaded. The paid provider smoke lanes are deliberately not in the set.
- Q: Which SBOM format? → A: CycloneDX JSON, generated from the committed lockfile with the standard library only (no new build-time dependency), describing every locked package with name, version, source and the lock's hashes, plus the released wheels' own digests. It is attached and attested before the manifest. It is documented as the *build-resolved* inventory: an end-user install resolves third-party dependencies within the declared ranges at install time (see FR-021).
- Q: What does "failed install preserves the known-good CLI" require on each tool manager? → A: With uv (the default) the install is one command; the Tier 2 suite proves on real wheels that a failing install leaves the previous `remo` runnable at its previous version and the install record byte-identical. With pipx (install, then inject) a failure after the CLI was replaced cannot be undone by the tool manager; the installer then keeps the record unchanged, exits non-zero and prints the exact command that restores the recorded version and set. ~~Automatic pipx rollback is deferred to a tracked issue.~~ (**Amended 2026-12-23**, #343: the installer now restores the previous pipx environment itself, and prints the command only when it cannot.)
- Q: Third-party plugins — what does "explicit trust" mean? → A: They enter only through `--with-pkg` / `--with-url` (never implied by `--with`), `--with-url` accepts only `https://`, and the installer states on every run that names them that they are not covered by the release manifest's digests or attestations. `remo providers` already reports each plugin's distribution and lists skipped plugins with their reason; that is the runtime diagnostic.
- Q: Which platforms does Tier 2 cover? → A: Linux and macOS on GitHub-hosted runners, both with uv; pipx on Linux. WSL2 has no hosted runner: it is recorded NOT RUN in the ledger with a procedure in quickstart.md and a tracked issue.

### Session 2026-12-16 (clarify, recommendations auto-accepted)

- Q: How long may the stable release gate wait for required checks that are still running on the tagged commit? → A: Up to 60 minutes, polling every 30 seconds; then it fails naming every pending check (the slowest required job's timeout is 45 minutes).
- Q: Which earlier releases does the immutability comparison read? → A: Every published (non-draft) product release, `v*` and `rc-*`; drafts are not public and helper releases (`tmux-*` and any other non-product tag) are excluded.
- Q: What happens when a GitHub API call fails during verification or gating? → A: Up to three attempts with backoff, then the run fails closed; no "unknown" result is ever treated as a pass.
- Q: Where does the exact-candidate qualification ledger live? → A: `specs/038-release-supply-chain/qualification.md`, one dated section per candidate SHA; spec 034's `baseline.md` stays the historical record and is linked, not edited.

### Amendment 2026-12-23 (#346, #343; owner away — reversible choices, recorded for review)

- Q: OD-2 — should stable releases be drafts until complete (#346)? → A: **Yes.** `release-please-config.json` sets `draft: true` and `force-tag-creation: true`; `release.yml` stages notes on the draft (creating a draft only for a `v*` tag with no release), runs the unchanged upload → attest → verify → manifest order against it, and publishes it as the `release` job's last step. Rationale: a public, asset-less `vX.Y.Z` existed for the whole run (qualify alone may wait 60 minutes) and a failed run left it public; drafts close both and make the stable lane the same shape as the pre-release lane. The tag concern in the issue is answered by `force-tag-creation`, which release-please creates through the git refs API with the same token that today creates the release — present in the release-please version the pinned `release-please-action` bundles (verified in its compiled source on 2026-12-23) — so the tag still triggers `on: push: tags`. Manifest-last stays: install.sh and `remo self-update` still require `manifest.json`, which covers releases published before this change and one published by hand. Not verified live (no fork dry run was possible); the first real stable release must confirm (#347): the tag appears at merge time and triggers `release.yml`; the release stays a draft through `qualify`, upload, attest and verify; `gh release view` finds the draft; the publish step makes it public and GitHub marks it latest. Undo: set `draft: false` and drop `force-tag-creation`; `release.yml`'s staging step then edits the already-published release and the publish step is a no-op.
- Q: Automatic pipx restore (#343): staging pipx home + swap, automatic re-run of the recorded install, or documented guidance? → A: **A snapshot of the existing pipx environment, restored in place on failure** (the issue's option 1, adapted). A venv is only valid at the path where it was built (its scripts name their interpreter by absolute path), so a venv built under a staging `PIPX_HOME` cannot be swapped into the real one; copying the existing venv aside and moving it back to the same path on failure is offline, needs one attempt and cannot loop, unlike re-running the recorded install, which needs the network and can fail the same way. The links pipx keeps in its bin folder are recorded and restored too. When pipx cannot report its folders (`pipx environment --value PIPX_LOCAL_VENVS`) or the copy fails, the installer says so and falls back to printing the restore command (the previous behaviour); a first install has nothing to restore. Proven by the Tier 2 scenario `test_failed_pipx_inject_restores_the_recorded_install` and hermetic installer tests. Undo: remove the `pipx_snapshot`/`pipx_restore` calls in `install_remo`.

### Open owner decisions

- **OD-1 — first-party plugin versioning (blocks the next release that changes plugin sources).** The immutability gate (FR-005) fails any release that rebuilds `remo_provider_*-0.1.0` with changed contents, and plugin sources have changed since the last pre-release that shipped `0.1.0`. Options: (a) lockstep — release-please owns the plugin versions too and bumps them with `remo-cli`, and the pre-release workflow stamps them the same way it stamps `remo-cli` (recommended: one version per release, no manual bumps, matches "release-please owns versions"); (b) independent — each plugin gets its own release-please component and version line; (c) keep 0.1.0 and accept per-release byte changes (rejected by this spec's FR-005; choosing it means dropping that requirement). Blast radius: (a) changes the plugin version users see (0.1.0 → the remo version) and spec 031's "plugin versions stay independent" clarification; (b) adds release-please components and tag shapes the installer must keep ignoring. Nothing in this spec depends on which option is chosen beyond FR-005 failing until one is applied.
- **OD-2 — draft stable releases.** **Decided 2026-12-23 (#346): drafts** — see "Amendment 2026-12-23"; the text below is the question as it was posed. Configure release-please to create stable releases as drafts (requires it to still create the tag so `release.yml` fires) so a stable release is invisible until `release.yml` publishes it, versus keeping today's visible-but-manifest-less window. Blast radius: changes the owner's stable approval flow and the release-please configuration; a wrong setting means no tag and no release run. Default until decided: unchanged release-please config, manifest-last + verification before the manifest.
- **OD-3 — required checks and auto-merge on `main` (#93).** Applying `.github/required-checks.json` to the `main` ruleset and enabling repository auto-merge needs a repository admin. This spec ships the contract, the test that keeps it truthful, and the exact commands; the owner applies them.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A release is installable only once it is complete, attested and verified (Priority: P1)

A user runs the installer while a release is still being published. They never
get a release whose wheels are missing, whose provenance is absent, or whose
bytes differ from what was verified: the release only becomes installable at
the very last step, after every asset on the release has been checked.

**Why this priority**: This is the integrity promise the install path makes; a
manifest that appears before attestations or before verification breaks it.

**Independent Test**: Run the release-verification tool against fixture
release asset listings and directories — complete, missing wheel, extra wheel,
digest mismatch, missing attestation, attestation for other bytes, missing
SBOM — and assert it passes only the complete one. Assert both release
workflows order their steps as upload (wheels + SBOM) → attest → verify → manifest.

**Acceptance Scenarios**:

1. **Given** a stable or pre-release run, **When** its steps are read, **Then** the manifest is the last asset attached, after the wheel and SBOM upload, their attestation, and verification of the release's own uploaded assets.
2. **Given** an uploaded asset whose digest differs from the built file, **When** verification runs, **Then** the run fails and no manifest is attached.
3. **Given** a wheel with no provenance attestation, or one whose attested subject digest differs from the manifest, **When** verification runs, **Then** the run fails naming the wheel.
4. **Given** a pre-release run, **When** it starts publishing, **Then** the release is a draft until the manifest is attached, and only then is published.
5. **Given** a stable tag whose commit has not passed every required deterministic check, **When** the release workflow runs, **Then** it fails before uploading any asset or publishing the image, naming the missing or failing checks.

---

### User Story 2 - Nothing behind a public tag ever changes (Priority: P1)

A user who verified or pinned an asset can rely on it: re-running a release
workflow, or rebuilding a first-party wheel at a version already published,
never changes the bytes a name refers to.

**Why this priority**: A tag or exact version that can silently change defeats
digest pinning, provenance and rollback.

**Independent Test**: Feed the immutability check a built `dist/` plus
fixture listings of earlier releases' assets (name + digest): identical
re-uploads pass, a changed asset on the same tag fails, and a same-named wheel
with different bytes on an earlier release fails.

**Acceptance Scenarios**:

1. **Given** a release that already carries `X.whl` with digest D, **When** a re-run would upload `X.whl` with digest D, **Then** it skips the upload and continues.
2. **Given** the same, **When** a re-run would upload `X.whl` with digest D′ ≠ D, **Then** the run fails before any change, naming the asset and both digests.
3. **Given** an earlier release carrying `remo_provider_x-1.0.0-py3-none-any.whl` with digest D, **When** a new build produces that file name with a different digest, **Then** the run fails naming the earlier release.
4. **Given** any workflow in the repository, **When** it is inspected, **Then** no release asset upload uses an overwrite flag, and nothing publishes to PyPI or TestPyPI.

---

### User Story 3 - A real install from a release behaves the same on Linux and macOS (Priority: P1)

A maintainer qualifying a candidate wants evidence that the actual wheels,
installed by the actual installer with the actual tool manager, work: core
with no plugins, plugins added and removed, an upgrade and a rollback, and
that tampered or partial releases are refused without damaging what is
installed.

**Why this priority**: Constitution IX requires packaging changes to be
validated on real wheels; shimmed unit tests cannot prove tool-manager
behaviour.

**Independent Test**: The Tier 2 suite builds the wheels at two versions,
lays them out as two local fixture releases, and runs the real `install.sh`
with real uv (and pipx on Linux) in an isolated HOME, with only the GitHub
download URLs redirected to the fixture directory.

**Acceptance Scenarios**:

1. **Given** a clean HOME, **When** the newer release is installed with no `--with`, **Then** `remo --version` reports it, `remo providers` lists only built-in providers, and no plugin distribution is installed.
2. **Given** that install, **When** `--with ec2,hetzner` is added and then `--without hetzner`, **Then** `remo providers` lists exactly the expected plugins each time, each loaded at the provider API version core provides, and the install record matches.
3. **Given** the older release installed with plugins, **When** the newer one is installed, **Then** the version and plugin set move together; **When** `--version <older>` is then run, **Then** the older version and the same set are restored.
4. **Given** an installed release, **When** a release with a tampered wheel, a missing wheel, or no manifest is requested, **Then** the installer refuses, exits non-zero, and the previous `remo` still runs at its previous version with the install record byte-identical.
5. **Given** an installed release, **When** the tool-manager install itself fails, **Then** the previous `remo` still runs (uv) or the installer prints the exact restore command (pipx), and the record is unchanged.
6. **Given** an installed broken third-party plugin (import error) and one declaring a different provider API version, **When** `remo providers` runs, **Then** core keeps working, the broken one is listed as skipped with its reason, and the mismatched one produces a named warning.
7. **Given** `--with bogus`, **When** the installer runs, **Then** it fails before downloading anything, naming the accepted plugins.

---

### User Story 4 - The PR gate and the release gate are the same, written down once (Priority: P2)

A maintainer knows exactly which deterministic checks must pass for a PR to
merge and for a candidate to be released, and that the paid provider smoke
lanes inform but never block.

**Why this priority**: Without one written list, required checks drift from
the workflows (#93) and a release can go out on a commit that only compiled.

**Independent Test**: A unit test reads `.github/required-checks.json` and
the workflows and asserts every listed check exists as a job name in a
workflow that runs on every pull request to `main` without path filters, that
none is a paid smoke lane, and that the gate set covers each required area.

**Acceptance Scenarios**:

1. **Given** the contract file, **When** a listed check is renamed or removed from the workflows, **Then** the test fails naming it.
2. **Given** the contract file, **When** a paid smoke job name is added to it, **Then** the test fails.
3. **Given** the paid smoke workflow, **When** inspected, **Then** paid lanes still never run on pull requests and the scheduled cleanup still exists.

---

### User Story 5 - Users and maintainers can see what is trusted, and the evidence for a candidate (Priority: P3)

A security-minded user reads SECURITY.md and the install docs and learns how
to verify a release (manifest digests, attestations, SBOM), what the
installer's bootstrap and dependency resolution trust, and that third-party
plugins are their own responsibility. A maintainer reads the qualification
ledger for an exact candidate and sees every gate with PASS, FAIL or NOT RUN.

**Why this priority**: Required for the guarantees above to be usable, but
carries no runtime behaviour.

**Independent Test**: Docs tests assert the verification commands, the trust
statements and the ledger's required columns exist and that NOT RUN rows name
a reason and an issue.

**Acceptance Scenarios**:

1. **Given** SECURITY.md, **When** read, **Then** it describes the same release steps the workflows perform and how to verify a downloaded wheel.
2. **Given** the ledger, **When** read, **Then** every NOT RUN row has a reason and a tracking issue, and no row claims PASS on the strength of a compile, CodeQL or smoke result alone.

### Edge Cases

- A release run is cancelled after uploading wheels but before the manifest: the release stays non-installable (stable) or a draft (pre-release); a re-run completes it without changing any uploaded byte.
- The CI run for a stable tag's commit is still in progress when the tag is pushed (release-please tags immediately after merge): the release gate waits a bounded time and then fails, naming the pending checks.
- A required check ran more than once on the commit (re-run): the latest completed run of each check name decides.
- A helper-tool release (e.g. `tmux-*`) carries the same wheel-like name pattern: it is not a product release and is excluded from both installer lookup and the immutability comparison's product set.
- The GitHub API is unavailable during verification: the run fails closed; nothing is attached.
- The SBOM generator meets a lockfile entry without a version or source: it fails rather than emitting a partial inventory.
- A dev build (`+g<sha>` local version) never reaches a release, so it is never compared.

## Requirements *(mandatory)*

### Functional Requirements

**Release publication (stable and pre-release)**

- **FR-001**: Both release workflows MUST order publication as: upload the wheels and the SBOM → generate provenance attestations for the wheels and the SBOM → verify the release's uploaded assets → attach the manifest last. Any failure before the manifest step MUST leave the release without a manifest.
- **FR-002**: Verification MUST download the release's own uploaded assets (not the local build) and check: every manifest-listed wheel present with a SHA-256 equal to the manifest's, no unlisted wheel present, an SBOM present, and a provenance attestation verifiable against the repository for each wheel (subject digest equal to the manifest digest) and for the SBOM (subject digest equal to the uploaded SBOM's).
- **FR-003**: ~~The pre-release workflow~~ Both release workflows (**amended 2026-12-23**, #346) MUST create or reuse the release as a draft, complete FR-001/FR-002 against the draft, and publish it only after the manifest is attached, as the last step of the publishing job. For stable releases release-please creates the draft and its tag together; `release.yml` creates a draft only for a `v*` tag that has no release, and completes, without un-publishing, a release that is already published.
- **FR-004**: No workflow MAY overwrite a release asset. Before each upload the workflow MUST compare against the release's existing assets: same name and same SHA-256 → skip; same name and different SHA-256 → fail before any change.
- **FR-005**: Before publishing, each built first-party wheel MUST be compared with every earlier published (non-draft) product release's asset of the same file name; a different SHA-256 MUST fail the run naming the wheel, the earlier release and both digests. Helper-tool releases are excluded.
- **FR-006**: The stable release workflow MUST, before uploading anything or publishing the image, confirm that every check named in `.github/required-checks.json` completed successfully on the tagged commit, waiting at most 60 minutes for pending checks, and fail otherwise, naming each missing, pending or failed check.
- **FR-007**: Each release MUST carry a CycloneDX SBOM generated from the committed lockfile (every locked package's name, version, source and hashes) plus the released wheels as components with their SHA-256; generation MUST fail on an incomplete lock entry rather than emit a partial document.
- **FR-008**: The existing guarantees MUST be kept and tested: no PyPI/TestPyPI publication anywhere; `v*` tags only from release-please with ~~non-draft,~~ non-prerelease stable configuration (**amended 2026-12-23**: `draft: true` with `force-tag-creation: true`, OD-2/#346); pre-releases only as `rc-<version>` tags and never `v*`; anchored pre-release detection; helper releases excluded from product lookup; the GHCR image published only after its GitHub release succeeds and never moving `latest` for a pre-release.
- **FR-009**: Release metadata MUST be checked at build time: the `remo-cli` wheel version equals the tag's version, the lockfile records the same project version, every first-party plugin wheel declares the provider entry-point group, and every wheel's `Requires-Python` matches the supported floor.

**Installer and runtime**

- **FR-010**: On a failed tool-manager install the installer MUST leave the install record byte-identical and exit non-zero. For pipx, when a failure follows the replacement of the CLI, it MUST ~~print the exact command that restores the recorded version and set~~ (**amended 2026-12-23**, #343) restore the tool environment that existed before the run (a snapshot taken before the first pipx command, moved back to the same path, with pipx's bin links), and MUST print the exact command that restores the recorded version and set when it could not take or restore that snapshot.
- **FR-011**: Every installer run that names `--with-pkg` or `--with-url` additions MUST state that those additions are not covered by the release manifest's digests or attestations; `--with-url` MUST accept only `https://` URLs.
- **FR-012**: Core's runtime dependencies and core's own Ansible collection requirements MUST stay free of provider SDKs and provider-specific collections (test-enforced; closes the remaining scope of #94).

**Tier 2 qualification**

- **FR-013**: A Tier 2 suite MUST install real built wheels through the real `install.sh` and real tool manager in an isolated HOME, redirecting only the release download URLs to local fixture releases, and cover scenarios US3-1 … US3-7.
- **FR-014**: CI MUST run the Tier 2 suite on Linux and macOS on every pull request to `main`, with pipx coverage on Linux; the suite MUST fail, not skip, when a required tool is missing on a runner where it is required.
- **FR-015**: Tier 2 scenarios that cannot run on hosted runners (WSL2, a live public release, paid providers, interactive terminal/IDE) MUST be scripted in quickstart.md and recorded NOT RUN with a tracking issue.

**Gate contract**

- **FR-016**: `.github/required-checks.json` MUST list the deterministic PR gates: core tests on Python 3.11, 3.12 and 3.13; both plugin suites on each of those versions; lint and types; frontend typecheck/unit/geometry/build; wheel install; Tier 2 install on Linux and macOS; the Docker image build; macOS host scripts; fish completion; CodeQL (both languages); dependency review.
- **FR-017**: A test MUST assert every listed check is a job (rendered name) of a workflow triggered on every pull request to `main` without path filters, that no paid smoke job is listed, and that paid smoke lanes still skip pull requests while the Incus PR lane and the scheduled cleanup remain.
- **FR-018**: The commands that apply the contract to the `main` ruleset and enable auto-merge MUST be documented for the owner (OD-3, #93); this spec MUST NOT change repository settings.

**Documentation and evidence**

- **FR-019**: SECURITY.md MUST describe the release pipeline exactly as implemented (upload, attest, verify, SBOM, manifest last, no overwrite, no PyPI) and how a user verifies a wheel's digest and attestation.
- **FR-020**: The install docs MUST state the trust model: installer bootstrap (script fetched over TLS from the default branch; uv bootstrap from its vendor's installer when absent), manifest-verified first-party wheels, third-party dependency resolution from the package index within declared ranges at install time, and third-party plugins trusted only by the user's explicit choice.
- **FR-021**: The dependency-resolution assessment MUST be recorded in research with the residual risk and a tracked issue for pinning transitive dependencies of an install to the released inventory.
- **FR-022**: A qualification ledger for the exact candidate MUST record source SHA, artifact digests, commands, environment, and PASS/FAIL/NOT RUN per gate across the claimed matrix, with NOT RUN rows naming a reason and an issue, and MUST NOT mark a row PASS from compile, CodeQL or smoke evidence alone.
- **FR-023**: Release-process documentation (CONTRIBUTING, the release skill, the constitution's packaging bullets if wording changes) MUST match the new ordering and gates, and state that publication still requires explicit owner approval.

### Key Entities

- **Release asset set**: wheels (`remo-cli` + first-party plugins), SBOM, manifest; each with name and SHA-256; attestations bound to wheel and SBOM digests.
- **Required-checks contract**: an ordered list of check names that gate PR merge and stable publication.
- **Prior-asset index**: for every earlier published product release, its asset names and digests — the input to the immutability check.
- **Qualification ledger**: per exact candidate, rows of gate × environment → PASS / FAIL / NOT RUN, with evidence links.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In 100% of tested failure points before the last step (missing wheel, digest mismatch, missing or mismatched attestation, missing SBOM, unqualified commit), the release ends with no manifest attached.
- **SC-002**: 0 bytes of an existing public asset change across a full re-run of either release workflow (proven by the fixture tests for the skip/fail decision).
- **SC-003**: The Tier 2 suite passes on both Linux and macOS for all seven US3 scenarios, and every refused install leaves the previous version runnable and the record unchanged in 100% of cases.
- **SC-004**: Every check in the contract resolves to a real PR-gating job, and no paid lane is in it (test-verified on every PR).
- **SC-005**: A reader can verify a downloaded wheel using only SECURITY.md, in at most three commands.
- **SC-006**: The ledger for the candidate has no PASS row without direct evidence, and every NOT RUN row names an issue.

## Assumptions

- GitHub-hosted Linux and macOS runners are available to this public repository at no cost; WSL2 is not.
- GitHub's release API reports a SHA-256 `digest` for release assets; where it does not (older assets), the workflow downloads the asset and hashes it.
- `gh attestation verify` is available on hosted runners and is the verifier for provenance and subject digests.
- The build backend produces byte-identical wheels from identical sources (reproducible by default), so FR-005 flags only real content changes.
- Live publication, tags, releases and repository-setting changes are outside this spec's execution; their procedures are documented and recorded NOT RUN.
- The GHCR `remo-web` image is still distributed (Compose example pulls it), so its publication gate stays and is not removed.
