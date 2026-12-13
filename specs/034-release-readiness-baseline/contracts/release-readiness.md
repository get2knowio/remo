# Release readiness contract

- Stable product releases use `v<version>`. Installable release candidates
  use `rc-<version>` and the GitHub pre-release flag. The default stable
  installer cannot substitute an RC or a helper release.
- An explicit version is pinned. The installer validates that version's
  manifest and the selected wheels under Spec 031.
- A release listing that contains a manifest indicates a candidate for the
  installer. Qualification requires the complete expected asset set and
  successful digest verification and clean installation.
- A missing manifest can indicate an incomplete publication or an older
  release that predates this installer. Release metadata alone does not
  establish which.
