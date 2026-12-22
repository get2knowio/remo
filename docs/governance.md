# Repository governance

How changes reach `main` and releases, and what protects them. This page is
the policy; the dated state of each setting and every finding of the last
audit are in the readiness ledger
([spec 040 evidence](../specs/040-docs-governance/evidence.md)).

## Protected refs and required checks

- `main` changes only through pull requests; force pushes and deletion are
  refused by a repository ruleset.
- The list of checks a pull request must pass is one file,
  `.github/required-checks.json` (`pull_request` list). The release workflow
  reads the same file (`release` list) and refuses to publish a stable release
  from a commit on which any of them is missing, pending or failed. The
  ruleset on `main` should require every check in the `pull_request` list;
  keeping the two equal is a maintainer step
  ([CONTRIBUTING](../CONTRIBUTING.md#required-checks-and-auto-merge-maintainer-action)).
  Today the ruleset requires only some of them (#93).
- Paid provider smoke lanes are deliberately not required checks: they create
  real cloud resources and run on pushes to `main`, on a schedule and on
  demand. The free Incus lane runs on every pull request that changes the CLI,
  plugins or Ansible (`.github/workflows/smoke-test.yml` lists the paths).
- Release tags (`v*`, `rc-*`, and the helper releases' `tmux-*`) identify what
  users install and must not move once pushed.

## Workflow permissions

- The repository's default `GITHUB_TOKEN` permission should be read-only;
  confirming the setting is an owner step (#359). Every workflow declares its
  permissions at the top level, so none relies on that default. A job that
  needs to write (releases, packages, attestations) declares it on that job
  only; `release-please.yml`, whose single job maintains the release pull
  request, declares `contents: write` and `pull-requests: write` at the top
  level.
- No workflow runs untrusted pull-request code with write permissions or
  secrets (`pull_request_target` is not used).

## Pinning and updates

- Every third-party action is pinned to a full commit SHA, with the version in
  a comment. `tests/unit/test_actions_pinned.py` enforces it for every workflow
  and composite action.
- Every Docker base image is pinned by digest, `image:tag@sha256:<index
  digest>`, keeping the tag readable; `tests/unit/test_docker_images_pinned.py`
  enforces it for every tracked Dockerfile.
- Python dependencies resolve from the committed `uv.lock`; the release
  records the runtime closure as an SBOM ([SECURITY](../SECURITY.md#release-integrity)).
- Dependabot proposes updates weekly for `uv`, GitHub Actions and Docker base
  images, after a 7-day cooldown (`.github/dependabot.yml`). Major updates
  arrive one per pull request.
- Code scanning (CodeQL) and dependency review run on every pull request.
- Pull-request titles must be Conventional Commit headers, because a squash
  merge's message is the title and release-please builds the version and
  changelog from it. `pr-title.yml` checks them
  ([CONTRIBUTING](../CONTRIBUTING.md#pull-request-titles)).

## Vulnerability reporting

Security problems are reported privately through GitHub's private
vulnerability reporting, never in a public issue
([SECURITY](../SECURITY.md#reporting-a-vulnerability)). The issue forms point
there too.

## Tracked files

- No machine-local state is committed: tool run state, local environment
  files and private keys are ignored, and `tests/unit/test_tracked_state.py`
  fails if one is tracked anyway.
- Secret scanning and push protection are on for the repository. Test
  fixtures that look like secrets are synthetic and say so in the test.
- If a real credential is ever found in the tree or its history, it is revoked
  first. History is never rewritten without the owner's explicit approval,
  because a rewrite breaks every clone and fork and does not un-publish
  anything.

## Public and private material

Everything in this repository is public. Plans, account details and other
private material stay out of code, docs, issues and pull requests;
`tests/unit/test_docs_public_hygiene.py` checks the pages added for the
launch-readiness work. Repository settings that only the owner can change are
proposed as issues with exact steps, never changed by automation.

## Reproducible changes

Contribution rules, how to run each test suite as CI does, and how to report
an issue reproducibly: [CONTRIBUTING](../CONTRIBUTING.md).
