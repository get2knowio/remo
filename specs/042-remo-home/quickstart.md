# Quickstart and validation: `remo home` (spec 042)

Contracts: [cli.md](contracts/cli.md), [home-http.md](contracts/home-http.md),
[remo-host-projects-list.md](contracts/remo-host-projects-list.md),
[provider-state-hook.md](contracts/provider-state-hook.md). Data shapes:
[data-model.md](data-model.md).

## 1. Offline checks (CI, no hosts)

```bash
uv sync --all-extras
uv run pytest tests/unit/core/test_home_security.py tests/unit/core/test_home_server.py \
  tests/unit/core/test_home_forwards.py tests/unit/providers/test_home.py \
  tests/unit/cli/test_home_cmd.py tests/unit/core/test_inventory.py \
  tests/unit/providers/test_ide.py tests/unit/cli/test_ide_cmd.py -q
uv run pytest tests/unit/test_project_index.py -q                   # host verb fields (real remo-host)
uv run pytest tests/integration/test_home_loopback.py -q            # real server on loopback
uv run ruff check src tests && uv run mypy
```

Expected: all pass; the security suite proves loopback binding and every
refusal of User Story 4 against a real server bound to `127.0.0.1`.

## 2. Installed wheel

```bash
uv build --wheel --all-packages
uv venv /tmp/remo-home-wheel && uv pip install --python /tmp/remo-home-wheel/bin/python dist/remo_cli-*.whl
/tmp/remo-home-wheel/bin/remo home --help
/tmp/remo-home-wheel/bin/python -c "import importlib.resources as r; assert r.files('remo_cli.core').joinpath('home_assets/home.js').is_file()"
```

## 3. Local walk-through (developer workstation)

```bash
remo local setup                      # once; Caddy >= 2.11 on PATH for the local IDE
remo projects add local ~/projects/api
touch ~/projects/api/.remo-ide        # or let `remo ide local -p api` offer it
remo home                             # opens the browser on the sign-in link
```

Expected: one row `api · this machine (local)`, action **Open** (or **Start
and open** when its container is stopped). Open → a new tab on
`http://p….h….localhost:PORT/` with the editor; its terminals are the ones
`remo shell local -p api` shows. Ctrl-C in the terminal stops Home; the local
editor tab keeps working (the local door is not Home's).

Manual sign-in: `remo home --no-open` prints the address on stdout and a
single-use link on stderr; press Enter for a fresh link after five minutes.

## 4. Owner checks (real hosts, real browser) — recorded in `evidence.md`

| # | Setup | Steps | Expected |
|---|---|---|---|
| O1 | local `api`, SSH host `box` with `api`, an unreachable host | `remo home`; search `api` | Both `api` rows openable before the unreachable host times out; Refresh ×10 changes nothing on any host (check `remo list`, `docker ps`, provider console). |
| O2 | `remo shell box -p api`; run `sleep 9999` in `/workspaces/api/src` | Open `api` on `box` from Home | The IDE terminal list shows that process in that directory; Open ×5 and reload ×5 → same terminal count, one `ssh -N -L` to `box` (`pgrep -af 'ssh.*-N.*-L'`). |
| O3 | project with IDE disabled; host with old tools; stale host; stopped `ec2` host | Choose each; decline the start once | Each shows a reason and a CLI next step; declining starts nothing; removing `box` from the registry then pressing Open on the old page → "target changed". |
| O4 | Home running | `ss -ltnp \| grep <port>`; curl without cookie, with `Origin: http://evil.test`, with a project origin, a forged `t_…`, GET `/api/launch` | Loopback only; every request refused. `grep` Home's stderr and `~/.config/remo` for the sign-in code and `s=` values: none. |
| O5 | an SSH terminal, a detached job, `remo ide box -p api` in another terminal, Home-opened tabs | Ctrl-C Home | Exit summary names the Home-opened tabs; the SSH terminal, job, CLI forward and host editors keep running. |
| O6 | clean wheel on Linux and macOS workstations | §2 then §3 with an SSH host | Record results per platform; mark any platform not run as NOT RUN. |
