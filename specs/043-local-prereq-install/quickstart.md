# Quickstart: verify spec 043

## Automated

```bash
uv run --no-sync pytest tests/unit/providers/test_local.py tests/unit/providers/test_local_packages.py \
  tests/unit/providers/test_local_install_offer.py tests/unit/cli/test_local_cmd.py \
  tests/unit/test_docs_local_prereqs.py tests/unit/test_confirm_audit.py
```

## Owner checks (real machines; see evidence.md)

1. **macOS + Homebrew**, caddy and fzf uninstalled (`brew uninstall caddy fzf`):
   `remo local setup` → one `brew install fzf caddy`, one question; answer `y`; setup finishes;
   `remo local check` shows both present and `REMO_CADDY` is in `~/.local/state/remo/local.env`.
2. Same machine: `remo local setup < /dev/null` → table and command printed, nothing installed,
   exit 1.
3. **Debian 13 / Ubuntu 24.04** (apt) without fzf: `remo local setup` shows `sudo apt install fzf`;
   `sudo` asks for the password in the terminal; caddy is advice.
4. **Debian 12**: tmux is advice; nothing offered for it.
5. **Fedora** (dnf) and **Arch** (pacman): `remo local check --yes` installs gh with `-y` /
   `--noconfirm`.
6. `remo local check --json | jq .` parses in each case.
