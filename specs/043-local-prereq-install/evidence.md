# Evidence: local prerequisite install offer (spec 043)

Automated results from the implementing run (Linux workstation container, Python 3.13,
running as root; `HOME` and the remo config directory in temporary directories where a test
writes state). Every package manager is faked: no test runs `brew`, `apt`, `dnf`, `pacman` or
`sudo`, and none touches the network. Real installs are owner checks and have **not** been run.

## Automated

| Command | Result |
|---|---|
| `pytest tests/unit/providers/test_local_packages.py` (catalog, manager detection, argv, plain-name check, hints, foreground runner, Ctrl-C) | 55 passed |
| `pytest tests/unit/providers/test_local_install_offer.py` (consent gate, every decline/skip/failure path, setup flow, report) | 40 passed |
| `pytest tests/unit/providers/test_local.py` (detection; 9 new offered-vs-advice cases; existing tests unchanged) | 82 passed |
| `pytest tests/unit/cli/test_local_cmd.py` (`check`/`setup` `--yes`/`--json`, non-TTY, EOF, exit statuses) | 35 passed |
| `pytest tests/unit/test_docs_local_prereqs.py` (docs table ≡ catalog) | 2 passed; perturbing one cell of the docs table makes it fail |
| `pytest tests/unit/test_confirm_audit.py` (new site `providers/local.py:offer_install`, `yes_flag`) | 2 passed |
| `pytest tests/unit/cli/test_preconnect.py` (automatic local upgrade grants no install consent) | 12 passed |
| `pytest tests/unit/core/test_errors.py` (`PrerequisiteInstallError`) | 15 passed |
| `pytest tests/unit/cli tests/unit/providers tests/unit/test_docs_*.py tests/unit/test_architecture*.py tests/unit/test_confirm_audit.py tests/unit/core/test_errors.py tests/unit/test_local_setup_playbook.py` | 1,667 passed, 1 failed (known, below) |
| `ruff check src/remo_cli plugins` | clean |
| `ruff format --check --exclude src/remo_cli/web src/remo_cli` | clean |
| `mypy src` | no issues (117 files) |

### Failure not caused by this change

- `tests/unit/cli/test_connector_lazy_import.py::test_connector_works_without_web_extra_installed`
  (on the known environment-only list).
- `tests/unit/test_session_shell_container_ownership.py` was not run (hangs in this environment).

## Owner checks (quickstart.md): NOT RUN

| Task | Check | Result | Platform | Date | Who |
|---|---|---|---|---|---|
| T021-1 | macOS + Homebrew without caddy and fzf: one `brew install fzf caddy`, one question, yes, setup finishes, `REMO_CADDY` recorded | NOT RUN | | | |
| T021-2 | Same machine, `remo local setup < /dev/null`: command printed, nothing installed, exit 1 | NOT RUN | | | |
| T021-3 | Debian 13 / Ubuntu 24.04 (apt) without fzf: `sudo apt install fzf`, password asked in the terminal; caddy advice | NOT RUN | | | |
| T021-4 | Debian 12: tmux advice, not offered | NOT RUN | | | |
| T021-5 | Fedora (dnf) and Arch (pacman): `remo local check --yes` with `-y` / `--noconfirm` | NOT RUN | | | |
| T021-6 | `remo local check --json \| jq .` on each | NOT RUN | | | |

The support matrix lists the install offer as Preview, citing this file, until these are recorded.

## Self-review findings (fixed in this change)

- **Ctrl-C killed the package manager mid-transaction.** `subprocess.run` kills its child about
  0.25 s after a `KeyboardInterrupt`, which can leave `dpkg` half-configured. `run_install` now
  installs a no-op SIGINT handler while the command runs (a Python handler, not `SIG_IGN`, so the
  child still gets the default disposition and handles Ctrl-C itself), waits for it, then raises.
- **The automatic local upgrade could have implied consent.** `remo shell`'s upgrade path calls
  `local.setup(assume_yes=True)`. Install consent is a separate `install_yes` keyword, so that
  call grants none; pinned by `test_the_automatic_local_upgrade_grants_no_install_consent` and
  `test_assume_yes_alone_is_not_consent_to_install`.
- **A name clash was found only after an install.** setup now refuses a clashing `--name` (and
  a bad `--projects-dir`) before detecting or offering anything.
- **The JSON report dropped the package manager when nothing was offered**, and derived
  `install_command`/`advice` from the row rather than the action taken; both fixed.
- **`--json` purity**: provider output runs under `redirect_stdout(sys.stderr)`, the package
  manager's stdout is sent to fd 2, the ssh-resume opt-in is non-interactive, and
  `setup --json -v` is refused (the verbose play writes to fd 1 directly).

## Decisions worth a second look

- `remo local setup --yes` used to cover only `--allow-ssh-resume`; it now also installs missing
  prerequisites without asking (as the prompt asked). A script that already passes `--yes` will
  start installing packages (`sudo` fails fast without a terminal unless it needs no password).
- Missing optional tools (gh, caddy) are offered on every run that finds them missing; nothing
  remembers a "no" (clarification 4).
- Caddy is advice only through apt, a deliberate change from the old docs cell
  (`sudo apt install caddy`), because Debian's and Ubuntu's package is older than 2.11.
- Interactive runs keep the package manager's own confirmation (apt asks again, listing
  dependencies); only `--yes` adds `-y`/`--noconfirm`.

## Deferred work (not filed)

- T022 — offer `brew upgrade` for a too-old tool Homebrew itself installed.
- T023 — `core/ansible_runner._ensure_collections` exits with `sys.exit(1)`, bypassing the
  `--json` error document (pre-existing, every play-running command).
