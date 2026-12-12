# Research

- Spec 031 defines the install contract. The installer and
  `remo_cli.core.version.get_latest_github_release` already filter product
  channels and require a manifest to advertise a release as installable.
  Keep these paths and correct diagnostics where metadata proves only that
  a manifest is missing.
- The stable publish flow begins with release-please. The release workflow
  attaches wheels, then the manifest as the readiness marker. RCs come from
  the separate build workflow. The tmux artifact workflow is a separate
  helper channel and does not promote the latest product release.
- The substring classification described in [#52](https://github.com/get2knowio/remo/issues/52)
  was replaced with anchored matching in
  [#229](https://github.com/get2knowio/remo/pull/229) and has regression tests.
- The current README describes the existing Zellij implementation. Spec 033
  owns the planned tmux transition and Spec 032 owns the per-DevContainer
  IDE. Neither can be qualified from the presence of planning files or
  a tmux helper release.
