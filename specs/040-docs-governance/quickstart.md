# Quickstart: verify spec 040

```bash
uv sync --all-extras --no-extra hetzner --no-extra ec2

# The new and changed docs gates
uv run --no-sync pytest tests/unit/test_docs_support_matrix.py \
  tests/unit/test_docs_handbook.py tests/unit/test_docs_agents_parity.py \
  tests/unit/test_docs_public_hygiene.py tests/unit/test_github_templates.py \
  tests/unit/test_actions_pinned.py tests/unit/test_tracked_state.py \
  tests/unit/test_docs_getting_started.py

# All docs gates
uv run --no-sync pytest tests/unit/test_docs_*.py

# Wheels: build, check, install into a clean venv, resolve documented commands
uv build --wheel --all-packages -o dist && scripts/check_plugin_wheels.sh dist
python3 -m venv /tmp/remo-wheel && /tmp/remo-wheel/bin/pip install dist/remo_cli-*.whl
/tmp/remo-wheel/bin/remo --help && /tmp/remo-wheel/bin/remo doctor --help

# Tier 2 install suite on the built wheels (Linux, uv)
REMO_RUN_TIER2=1 uv run --no-sync pytest tests/tier2
```

Manual: open `docs/support-matrix.md` on GitHub and follow three evidence
links; open a new issue and check the forms render.
