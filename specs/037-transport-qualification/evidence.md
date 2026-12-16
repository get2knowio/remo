# Evidence: Transport Qualification (spec 037)

Recorded 2026-12-15 on branch `037-transport-qualification` (base `bc1c32a`).
Remote CI is the authority; this file records what was run locally and what
was not run at all.

## Environment

| Item | Value |
|------|-------|
| OS | Ubuntu 24.04.5 LTS, Linux 6.18 (container) |
| User | root (see "Running as root" below) |
| OpenSSH (client and server) | OpenSSH_9.6p1 Ubuntu-3ubuntu13.20 |
| rsync | 3.2.8, protocol 31 |
| Python | 3.13.18 (uv-managed venv) |
| Docker | not available (not needed by this feature) |

## Real-sshd evidence per requirement

All of these run against a real OpenSSH server started on loopback by
`tests/integration/sshd_fixture.py`, with `REMO_REQUIRE_SSHD_FIXTURE=1`, so a
missing `sshd` or `rsync` fails the run instead of skipping it.

| Requirement | Test | Result |
|-------------|------|--------|
| FR-001 loopback bind even with `GatewayPorts yes` (SC-003) | `test_transport_forwarding.py::test_listener_is_loopback_even_with_gateway_ports` | pass; fails on the pre-037 argv (listener on 0.0.0.0) |
| FR-002 forward ends with the session, no master (SC-002) | `::test_forward_ends_with_the_session` | pass; fails on the pre-037 argv |
| FR-002 forward ends with a warm remo master (SC-002) | `::test_forward_ends_even_with_a_warm_master` | pass; fails on the pre-037 argv |
| FR-002 forward ends when the user's ssh_config shares connections | `::test_forward_ends_even_when_ssh_config_shares_connections` | pass; fails without `-o ControlPath=none` (port still served) |
| FR-003 a forward that cannot bind fails the connection | `::test_forward_that_cannot_bind_fails_the_connection` | pass (rc 255, remote command never ran); fails on the pre-037 argv |
| FR-004 occupied local port refused before connecting | `::test_occupied_port_is_refused_before_connecting` | pass; fails on the pre-037 code where `ss` is absent |
| Story 1 baseline | `::test_forward_reaches_the_service` | pass |
| FR-008..FR-014 copy: files, names with spaces and quotes, multiple sources, trailing slash, `-r`, directory refused without `-r` in both directions, modes kept, ownership not recreated, known-hosts path with spaces, every error path with its hint | `test_transport_copy.py` (16 tests) | pass (3 consecutive clean runs, then again after the review fixes) |
| FR-028 / SC-008 resume lookup over a connection whose setup takes 6 s | `test_resume_slow_connect.py` (3 tests) | pass; without the warm-up the lookup reads `unreachable` (#246 regression) |
| Fixture itself (refuses, never silently skips, when required) | `test_sshd_fixture.py` (6 tests) | pass |

Forwarding regression run on the pre-037 code: 5 of the then-7 forwarding
tests failed (gateway ports, two "ends with the session" cases, occupied port,
bind race); the 2 that passed are the baseline "reaches the service" and the
fixture guard. The `ssh_config` sharing test was added in review and was
checked separately against the code without `ControlPath=none`.

### A race measured in rsync itself

Copying under a path that runs through a regular file exits 3. Under CPU load,
rsync printed nothing to stderr in 2 of 60 runs (the receiver's reason is lost
when it exits first). The first full-suite run under 4 parallel workers hit
it. The copy now always prints an exit-3 hint that does not depend on rsync's
text, and the test asserts that hint.

## Commands and counts

| Command | Result |
|---------|--------|
| Baseline before changes: `uv run --no-sync pytest tests/unit/core/test_ssh.py tests/unit/core/test_host_access_ssh_baseline.py tests/unit/core/test_host_access.py tests/unit/cli/test_shell.py tests/unit/core/test_rsync.py tests/unit/cli/test_cp.py tests/unit/core/test_resume.py tests/unit/providers/test_connector_enroll.py …` | 367 passed |
| All touched tests, final (`REMO_REQUIRE_SSHD_FIXTURE=1 uv run --no-sync pytest tests/integration/test_{sshd_fixture,transport_forwarding,transport_copy,resume_slow_connect}.py tests/unit/core/test_{ssh_tunnels,host_access_ssh_baseline,ssh,host_access,rsync,resume,connector_release_floor}.py tests/unit/cli/ tests/unit/providers/test_connector_enroll.py tests/unit/test_docs_*.py tests/unit/test_architecture.py`) | 800 passed, 1 failed (root-only baseline, below) |
| `uv run --no-sync pytest tests/ansible/test_ssm_connector_role.py` (includes `ansible-playbook --syntax-check`) | 32 passed |
| Full core suite: `REMO_REQUIRE_SSHD_FIXTURE=1 uv run --no-sync --with pytest-xdist pytest -n 4 -q` | 4159 passed, 142 failed, 50 skipped (34 min). 141 failures reproduce identically on `origin/main` (below); 1 was the rsync race above, since fixed |
| Hetzner plugin: `uv sync --all-extras && uv run --no-sync pytest -n 4 plugins/hetzner/tests` | 147 passed |
| EC2 plugin: `uv run --no-sync pytest -n 4 plugins/ec2/tests` | 155 passed |
| `uv run ruff check src/remo_cli` | clean |
| `uv run mypy src/remo_cli` | clean (95 files) |
| `uv run ruff format --check plugins/hetzner plugins/ec2` | clean (50 files) |
| Tier 2: `uv build --wheel --all-packages -o dist && scripts/check_plugin_wheels.sh dist` | exit 0; the remo-cli wheel carries the changed `ssm_connector` role (`dist/` removed afterwards) |

### Baseline failures (environmental, present on `origin/main`)

The 141 non-037 failures from the full run were re-run serially twice: once on
this branch and once on an extracted copy of `origin/main` (`bc1c32a`) with the
same interpreter. Both runs hit their 1700 s limit after the same 113 tests
(the session-shell tests each wait out a 60 s timeout). Within those, results
were identical except
`test_ansible_templates.py::test_remo_host_sessions_list_json_stdout_only`,
which passed on `main` and also passes on this branch when run alone (3 of 3):
it depends on container state in this machine, not on this change. By group:

- `tests/unit/test_install_script.py` (74): the scripts run with a restricted
  `PATH` under which this container has no `rm` (`rm: command not found`,
  exit 127).
- `tests/unit/test_session_shell*.py`, `tests/unit/test_remo_term.py` (62):
  `remo-session-shell` runs time out after 60 s in this container.
- `tests/unit/cli/test_connector_lazy_import.py::test_connector_works_without_web_extra_installed`:
  runs as root, so the launcher answers `run-as-not-in-effect` (it refuses uid
  0) instead of the `not-exposed` the test expects.
- One each in `test_registry_migration.py`, `test_web_adopt_trust.py`,
  `web/test_setup_api.py` (unreadable or read-only fixtures, which root reads
  and writes anyway) and `test_ansible_templates.py` (above).

None of these files is touched by this branch.

### Running as root

The fixture starts `sshd` as the current user, which works for root here and
for the unprivileged GitHub runner. As root, modes do not stop writes, so
`test_unwritable_destination` uses a destination under a regular file there
and a `0500` directory otherwise; the non-root branch was not run locally.

## NOT RUN (needs access this change does not have)

| Item | What it needs |
|------|---------------|
| Spec 025 SC-008 live connector gate, quickstart Part B steps B1–B20 | An authorized AWS test account with permission to create hybrid activations, session documents, the activation service role and the caller policy, to start/terminate sessions and deregister nodes, and to set Session Manager Run As; the account owner's approval for the cost; a Proxmox host with an unprivileged LXC; a Hetzner host (approval for its cost); a second non-AWS host only the connector can reach; a remo build that implements `remo connector host-key-policy` (today only `--remo-source`) |
| `remo connector enroll` against a real connector (re-run without a code, origin gate, release floor end to end) | Same AWS access as above |
| EC2 SSH-over-SSM with `-L`, `remo cp` and `remo resume` live | An EC2 instance (paid smoke job dispatch, owner approval); unit tests pin the same argv |
| Paid AWS and Hetzner smoke jobs | Owner approval for a `smoke-test.yml` dispatch; they run on push to `main` and weekly |
| macOS: `-L` and `remo cp`, including `openrsync` | A macOS runner; tracked in #332 |
| Non-root branch of `test_unwritable_destination` | Runs in CI (non-root runner) |

## Follow-up issues filed

- #331 SSM connector: lift the preview label once the SC-008 live gate passes on the tmux release line
- #332 Qualify remo shell -L and remo cp on macOS (incl. openrsync)
