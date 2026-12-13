# Verify release readiness

Use an isolated account or disposable machine for a real install. Preserve
the production installation while examining a pending or legacy release.

```bash
git rev-parse HEAD
gh api --paginate 'repos/get2knowio/remo/releases?per_page=100' \
  --jq '.[] | [.tag_name, .draft, .prerelease, (.assets | map(.name) | join(","))] | @tsv'
bash install.sh --dry-run
bash install.sh --dry-run --version 4.4.2
bash install.sh --dry-run --prerelease --with ec2,hetzner
uv run --no-sync pytest -q tests/unit/test_install_script.py tests/unit/test_release_manifest.py
```

Record each exact version and the exit status. In a fresh tool directory
install an explicit RC, verify `remo --version`, `remo providers`, and
`remo self-update --check`. Compare the installed components against the
release manifest. Use the same checks for stable once the owner-approved
release has complete assets. Repeat with a legacy install in a disposable
tool directory and verify that the new installation keeps the chosen plugins.
