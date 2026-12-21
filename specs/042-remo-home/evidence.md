# Evidence: remo home (spec 042)

Automated results from the implementing run (Linux workstation, Python 3.13,
`REMO_HOME` and `HOME` in temporary directories where a test writes state). The
real-host and real-browser checks are owner checks and have **not** been run.

## Automated (quickstart §1–§2)

| Command | Result |
|---|---|
| `pytest tests/unit/core/test_home_security.py tests/unit/core/test_home_server.py tests/unit/core/test_home_forwards.py tests/unit/providers/test_home.py tests/unit/cli/test_home_cmd.py tests/unit/cli/test_home_lazy_import.py tests/integration/test_home_loopback.py` | 224 passed (30 + 42 + 17 + 74 + 29 + 2 + 30) |
| `pytest tests/unit/test_project_index.py` (real `remo-host` verb fields) | passed (10 new tests) |
| `pytest tests/unit/core/test_inventory.py tests/unit/providers/test_ide.py tests/unit/cli/test_ide_cmd.py tests/unit/cli/test_inventory_cmd.py` | passed; `remo ide` tests unchanged |
| `pytest tests/unit` (whole tree, without `test_session_shell_container_ownership.py`) | 5,480 passed, 12 failed (see below), 22 skipped |
| `pytest tests/ansible` (run per file; the tree is longer than a ten-minute call) | 239 passed |
| `cd plugins/ec2 && pytest tests` | 192 passed (7 new in `test_state_hook.py`, plus the descriptor-without-field case) |
| `ruff check src/remo_cli plugins` and the new test files | clean |
| `ruff format --check` on every new file | clean |
| `mypy src` | no issues (114 files) |
| Installed wheel: `uv build --wheel`, fresh venv, `remo home --help`, `home_assets/{index.html,home.js,home.css}` present | passed (the CI `wheel-install` job asserts the same) |
| `git status` under `frontend/` and `src/remo_cli/web/` | no changes |

### Failures that were not caused by this change

Each fails the same way with this change stashed, or is on the known list:

- `test_connector_lazy_import::test_connector_works_without_web_extra_installed`
- `test_registry_migration::…::test_nonreadonly_both_present_degrades_on_unreadable_legacy` (runs as root)
- `test_web_adopt_trust::…::test_write_failure_warns_but_still_trusts`, `test_setup_api::…[mount_configured_readonly]` (runs as root)
- `test_ansible_templates::test_remo_host_sessions_list_json_stdout_only`
- `test_remo_term` ×2 (`…idle_is_yes_only_when_the_server_is_certainly_gone`, `…socket_folder_owned_by_someone_else_is_refused`)
- With the EC2 plugin installed in the venv: `test_registry_plugin_types` ×3, `test_web_push::…test_ssm_instance_is_cached…`, and `test_main::…test_no_unexpected_commands` (extra hidden `aws` alias; `home` itself is registered and listed)
- `test_session_shell_container_ownership.py` was not run (times out in this environment).

## Owner checks (quickstart §4): NOT RUN

| Task | Check | Result | Platform | Date | Who |
|---|---|---|---|---|---|
| T047 | O1 — search and open across a local project, a same-named SSH project and an unreachable host; Refresh ×10 | NOT RUN | | | |
| T048 | O2 — SSH terminal process survives; Open ×5 and reload ×5 give no duplicates | NOT RUN | | | |
| T049 | O3 — IDE disabled, outdated host, stale inventory, stopped billable `ec2` host, declined start, removed/reassigned target | NOT RUN | | | |
| T050 | O4 — loopback binding, unauthenticated, foreign-origin, cross-project, forged-target and GET-launch requests with a real browser and `curl` | NOT RUN | | | |
| T051 | O5 — close Home with a terminal, a detached job and a CLI `remo ide` forward running; exit summary | NOT RUN | | | |
| T052 | O6 — clean installed wheel on Linux and macOS following `docs/home.md` alone | NOT RUN | | | |

The support matrix lists the Linux row as Preview and the macOS row as
Unverified until these are recorded.

## Deferred work (filed)

- #377 — run `remo home` on a macOS workstation (T052, macOS row).
- #378 — `state_hook` for providers other than EC2.
- #379 — share one consent gate between `remo home` and `remo ide` auto-start (see also #372). Addressed: `core/start_consent.py` (research R9).
- #381 — a stopped EC2 host reached by direct SSH can show as unreachable (review).
- #382 — `remo-host projects list` can overrun the discovery budget (review).
- #383 — another loopback port can receive the session cookie (review; security, owner decision). Addressed: the token is handed over only at sign-in and kept per tab, and the server caps concurrent requests (research R7, T056).

## Decisions worth a second look

- Home opens only projects that have a Dev Container (FR-014). The host script
  can run a plain project on Linux and `remo ide` still allows it; Home refuses
  it with a message and `remo ide HOST -p PROJECT` as the next step. The shared
  `open_blocker` takes `require_devcontainer`, which `remo ide` passes as false,
  so its behavior is unchanged.
- `projects list --json` gained `container` and `ide` per project, additive under
  protocol 1.
