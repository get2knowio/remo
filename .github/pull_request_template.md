## Summary

<!-- What changes and why. Link the issue or spec. -->

## Checks

- [ ] Tests cover the new behavior, including its error and skip paths
- [ ] Core tests pass (`uv sync --all-extras --no-extra hetzner --no-extra ec2 && uv run --no-sync pytest`)
- [ ] Plugin tests pass if a plugin or the provider API changed (`plugins/*/tests`)
- [ ] `uv run ruff check src/remo_cli` and `uv run mypy src/remo_cli` are clean
- [ ] Docs changed in the same pull request (README, `docs/`, the support matrix if a support claim changed)
- [ ] Generated types regenerated if a service model or control frame changed
- [ ] No secrets, private links or machine-local state added

The required checks are listed in `.github/required-checks.json`; see
`docs/governance.md`. Commit messages and pull-request titles follow
Conventional Commits (`feat`, `fix`, `docs`, `ci`, `chore`, …): release-please
builds the changelog and the next version from the commits that land on `main`.
