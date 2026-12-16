---
description: "Tasks for spec 037 — Optional SSM connectivity and supported transport qualification"
---

# Tasks: Optional SSM Connectivity and Supported Transport Qualification

**Input**: Design documents from `specs/037-transport-qualification/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: Required. Constitution VI (every skip/fail path; every bug fix with a
regression test that fails without the fix) and spec FR-015/FR-037/SC-001 demand
real-sshd qualification tests.

**Organization**: Setup + Foundational (real-sshd fixture, CI), then one phase per
user story in priority order, then Polish.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependency on an incomplete task)
- **[Story]**: US1–US7 from spec.md

## Standing rules for every task

- Layering cli → providers → core; no provider type literals in `core/`; typed
  errors from `core/errors.py`; Ansible registered vars always `| default()`.
- Never skip, xfail or weaken an existing test. The one deliberate pin change is
  T012 (see plan.md "Deliberate pin change").
- No real cloud resources, no AWS calls, no smoke-workflow dispatch.
- Iterate with targeted `uv run --no-sync pytest <files>`; full suites only in the
  Polish phase.

---

## Phase 1: Setup

- [X] T001 Install local test tools for this worktree session (`apt-get install -y openssh-server rsync` if missing) and record `ssh -V`, `rsync --version` in specs/037-transport-qualification/evidence.md (new file: environment, commands, pass/fail/skip counts — sanitized)
- [X] T002 Sync the core environment: `uv sync --all-extras --no-extra hetzner --no-extra ec2`, then run the baseline targeted tests `uv run --no-sync pytest tests/unit/core/test_ssh.py tests/unit/core/test_rsync.py tests/unit/core/test_resume.py tests/unit/core/test_host_access_ssh_baseline.py tests/unit/cli/test_cp.py tests/unit/providers/test_connector_enroll.py tests/unit/cli/test_connector_cmd.py tests/ansible/test_ssm_connector_role.py` and record the baseline (including any environmental failures from running as root) in specs/037-transport-qualification/evidence.md

---

## Phase 2: Foundational (blocks US1, US2, US5)

- [X] T003 Create the real-sshd fixture module tests/integration/sshd_fixture.py: session-scoped pytest fixture starting `/usr/sbin/sshd -D -e -f <ABSOLUTE cfg>` as the current user on `127.0.0.1:<free port>` (temp ed25519 HostKey, AuthorizedKeysFile with a temp client key, `UsePAM no`, `StrictModes no`, `PasswordAuthentication no`, `KbdInteractiveAuthentication no`, `PermitRootLogin yes`, `AllowTcpForwarding yes`, PidFile in tmp, `SetEnv PATH=<tmp>/bin:/usr/local/bin:/usr/bin:/bin` so test doubles such as a fake `remo-host` are found on the session PATH without writing into the real home — research.md R12: the config path MUST be absolute); waits until the port accepts; yields a dataclass with host, port, user, identity path, known_hosts path, a `KnownHost` for an added `ssh` host (`ssh_identity` = client key, port via the existing added-host port field) and an env dict setting `REMO_SSH_KNOWN_HOSTS_FILE` + isolated `HOME`/`REMO_HOME` so the user's `~/.ssh` is never touched; terminates sshd in teardown. Missing `sshd`/`rsync`: `pytest.skip(reason)` unless env `REMO_REQUIRE_SSHD_FIXTURE=1`, then `pytest.fail(reason)`. Also expose a helper that serves HTTP on a free loopback port (python `http.server` subprocess) for forwarding tests
- [X] T004 Add tests/integration/test_sshd_fixture.py proving the fixture itself: a plain `ssh … true` via `build_ssh_base_cmd(fixture.host_entry)` succeeds; with `REMO_REQUIRE_SSHD_FIXTURE=1` and a monkeypatched missing `sshd`, the fixture's availability check fails rather than skips (test the check function directly, not by uninstalling)
- [X] T005 Update .github/workflows/ci.yml core "Tests" job: extend the existing apt step to install `openssh-server rsync` alongside `tmux`, and set `REMO_REQUIRE_SSHD_FIXTURE: "1"` in the "Run tests" step env; leave every other job (including the smoke workflow and its SSM diagnosis step) untouched. Extend/adjust any workflow-pinning test that asserts this job's steps (grep tests/unit for `ci.yml`) so it stays green

**Checkpoint**: `REMO_REQUIRE_SSHD_FIXTURE=1 uv run --no-sync pytest tests/integration/test_sshd_fixture.py` passes.

---

## Phase 3: User Story 1 — Port forwarding stays private and ends with the session (P1) 🎯 MVP

**Goal**: FR-001–FR-009. **Independent test**: real-sshd forwarding suite.

### Tests (write first; the regression ones must fail on main)

- [X] T006 [P] [US1] Unit tests in tests/unit/core/test_ssh_tunnels.py for `parse_tunnels` (data-model.md `TunnelSpec.local_port`, `TunnelSpec.remote_port`): `8080`, `8080:3000` ok; `abc`, `1:2:3`, `''`, `8080:`, `:80` → `PreconditionError` with "PORT or LOCAL:REMOTE"; `0`/`70000` → `PreconditionError`; duplicate local port (`8080`, `8080:9090`) → `PreconditionError` naming 8080
- [X] T007 [P] [US1] Unit tests in tests/unit/core/test_ssh_tunnels.py for `check_local_port`: free port ok; a port bound by a live test socket → `PreconditionError` "already in use"; `EACCES` (monkeypatched `socket.socket.bind` raising `PermissionError(errno.EACCES)`) → administrator-rights message; other `OSError` → message naming it; assert no `ss` subprocess is ever spawned
- [X] T008 [P] [US1] Unit tests in tests/unit/core/test_ssh_tunnels.py for the tunnel argv built by `shell_connect` (mocked `subprocess.run`, as in test_host_access_ssh_baseline.py): with tunnels → no `ControlMaster`/`ControlPath`/`ControlPersist` options, `-o ExitOnForwardFailure=yes` present, each `-L 127.0.0.1:L:localhost:R`; refusals raised before `print_info("Connecting…")` and before `subprocess.run`; local host + tunnels still raises `TUNNEL_REFUSAL`; an EC2-style proxy-hook host (registered via `temporary_registration` with a fake `proxy_hook`, no provider literal) gets the same tunnel options plus its ProxyCommand
- [X] T009 [P] [US1] Integration tests in tests/integration/test_transport_forwarding.py using the T003 fixture and HTTP helper, driving `shell_connect` (or `SshAccess.interactive_argv` + the same option set) with a non-interactive remote command (e.g. `sleep 2` / a curl through the forward): (a) forward reaches the service; (b) with a `~/.ssh/config` (fixture HOME) containing `GatewayPorts yes`, the listener is on 127.0.0.1 only (read `/proc/net/tcp` on Linux, else connect to a non-loopback local address and expect refusal); (c) no prior master: port closed ≤ 2 s after exit; (d) master pre-warmed with the multiplexed `command_prefix(host) + ["true"]`: port closed ≤ 2 s after exit and the master still answers `ssh -O check`; (e) port occupied by another socket → refused before connecting; (f) race: pass the pre-check, then occupy the port before ssh binds (monkeypatch `check_local_port` to a no-op) → ssh exits 255 and the remote command never ran. Regression: (b)–(d),(f) fail against the pre-037 code

### Implementation

- [X] T010 [US1] In src/remo_cli/core/ssh.py add `TunnelSpec` (frozen dataclass), `parse_tunnels(specs) -> list[TunnelSpec]` and `check_local_port(port) -> None` per research.md R4/R5 and data-model.md `TunnelSpec.local_port`/`TunnelSpec.remote_port` (stdlib `socket`, bind `127.0.0.1` without `SO_REUSEADDR`); replace the `ss`-based loop and every tunnel `SystemExit` in `shell_connect` with these, parsing at the top before any output; `validate_port` failures surface as `PreconditionError`
- [X] T011 [US1] In src/remo_cli/core/host_access.py add `multiplex: bool = True` to `HostAccess.interactive_argv` (Protocol), `SshAccess.interactive_argv` (forwarded to `build_ssh_base_cmd`) and `LocalAccess.interactive_argv` (accepted, ignored); in src/remo_cli/core/ssh.py `shell_connect` passes `multiplex=False` and adds `-o ExitOnForwardFailure=yes` plus `-L 127.0.0.1:L:localhost:R` only when tunnels are present; the `--terminal` receipt check keeps its multiplexed argv; no-tunnel argv byte-identical
- [X] T012 [US1] Update the one deliberate pin `test_menu_with_tunnel_when_probe_says_menu` in tests/unit/core/test_host_access_ssh_baseline.py to the new tunnel argv (no MUX, `-o ExitOnForwardFailure=yes`, `-L 127.0.0.1:8080:localhost:80`); do not change any other pin; add a comment citing spec 037 FR-001/FR-002
- [X] T013 [US1] Check src/remo_cli/cli/shell.py and src/remo_cli/cli/resume.py: tunnel `PreconditionError`s surface through `_exit_on_provider_error` as one line + exit 1; update `-L` help text to "Forward a local port (loopback only) to the host: PORT or LOCAL:REMOTE"; extend tests/unit/cli/test_shell.py (and test_resume.py if `-L` is wired there) for a malformed spec → exit 1, one line, no traceback
- [X] T014 [US1] Run `uv run --no-sync pytest tests/unit/core/test_ssh_tunnels.py tests/unit/core/test_host_access_ssh_baseline.py tests/unit/core/test_ssh.py tests/unit/core/test_host_access.py tests/unit/cli/test_shell.py tests/unit/cli/test_shell_local.py tests/unit/cli/test_resume.py` and `REMO_REQUIRE_SSHD_FIXTURE=1 uv run --no-sync pytest tests/integration/test_transport_forwarding.py`; record counts in evidence.md

**Checkpoint**: US1 independently verified against a real sshd.

---

## Phase 4: User Story 2 — File copy does what was asked and fails loudly (P1)

**Goal**: FR-010–FR-015. **Independent test**: real-sshd copy suite.

### Tests

- [X] T015 [P] [US2] Unit tests in tests/unit/core/test_rsync.py for `rsync_e_command` (data-model.md `CopyOutcome` argv rule): a test-local re-implementation of rsync's documented `-e` splitter (spaces separate; `'…'` and `"…"` group; a doubled quote inside a quoted string yields one literal quote) round-trips a corpus back to the exact argv — values with spaces, `"`, `'`, `%h`, `=`, the EC2 ProxyCommand shape `aws ssm start-session … --parameters 'portNumber=%p'`, and `UserKnownHostsFile="/a b/kh"` as `build_ssh_opts` emits it. Regression: the old builder fails the `"` cases
- [X] T016 [P] [US2] Unit tests in tests/unit/core/test_rsync.py for `transfer`: argv is `rsync -az --no-owner --no-group [--no-recursive] [--progress] -e … srcs dest` (non-recursive adds `--no-recursive`; recursive omits it and no longer appends a redundant `-r`); stdout `skipping directory a` / `skipping directory b c` lines → one error per name with "use -r", return non-zero even when rsync rc is 0 (data-model.md `CopyOutcome.skipped_dirs`, `CopyOutcome.returncode`); with `--progress` stdout lines are still echoed; each research.md R9 hint (`CopyOutcome.hint`) for rc/stderr combinations (remote rsync missing rc 12/127, `No such file or directory` rc 23, `Permission denied`, `mkdir … failed` for a missing destination parent, rc 255) and no hint on success; local rsync missing keeps the existing message. Update the existing assertions in this file that pin `-r`/`-az` to the new argv (the old argv is the defect)
- [X] T017 [P] [US2] Unit tests in tests/unit/cli/test_cp.py: download without `-r` whose transfer reports skipped dirs exits non-zero; upload of a directory without `-r` still refused before transfer (characterize existing); unknown host and local host refusals characterized (message + non-zero)
- [X] T018 [P] [US2] Integration tests in tests/integration/test_transport_copy.py (T003 fixture, driving `core.rsync.transfer` with `build_ssh_opts(fixture.host_entry)` and the cp CLI via CliRunner where practical): upload/download file; `-r` directory both ways (tree + modes, e.g. 0640/0755 preserved); download dir without `-r` → named error, non-zero, files named alongside copied, no part of the dir copied; names with spaces and a `"`; a known_hosts file in a directory with a space via `REMO_SSH_KNOWN_HOSTS_FILE` (regression: fails on old quoting); multiple sources; `dir` vs `dir/` semantics; as root, a downloaded file is NOT chowned to a foreign uid (create remote file with `chown 12345`, expect local owner = current user); missing remote source → hint + non-zero; upload into a missing multi-level destination path → missing-destination hint + non-zero; destination permission denied (non-root only — when running as root, assert with a read-only bind-free alternative such as a path under a file, i.e. `not a directory`, and document why); remote rsync missing (fixture variant whose PATH for the session lacks rsync, e.g. `--rsync-path=/nonexistent/rsync` injected by a test-only seam, or ForceCommand-free approach) → remote-missing hint

### Implementation

- [X] T019 [US2] In src/remo_cli/core/rsync.py add `rsync_e_command(ssh_opts) -> str` (research.md R7), rework `transfer` per research.md R6/R8/R9 and data-model.md `CopyOutcome` (`-az --no-owner --no-group`, `--no-recursive` when not recursive, stdout capture/stream + `skipping directory` mapping, stderr hints), keep the `int` return and the temp-file stderr capture (0600) cleanup on every path; accept an optional `host_label` for hint text; no `sys.exit`
- [X] T020 [US2] In src/remo_cli/cli/cp.py pass the host name as `host_label` to `transfer`; keep existing refusals and messages; update `remo cp --help` to document `-r` being required for directories in both directions and the trailing-slash rule
- [X] T021 [US2] Run `uv run --no-sync pytest tests/unit/core/test_rsync.py tests/unit/cli/test_cp.py` and `REMO_REQUIRE_SSHD_FIXTURE=1 uv run --no-sync pytest tests/integration/test_transport_copy.py`; record counts in evidence.md

**Checkpoint**: US2 independently verified against a real sshd.

---

## Phase 5: User Story 3 — An honest, optional SSM connector (P1)

**Goal**: FR-016–FR-021. **Independent test**: doc gate + help text.

### Tests

- [X] T022 [P] [US3] Add tests/unit/test_docs_transport_claims.py: (a) `remo connector --help` (CliRunner on the `connector` group) contains "preview"; (b) README.md, docs/ssm-connector.md, docs/transports.md each mention the connector as "preview" (case-insensitive) near every connector heading/section that introduces it; (c) no line in README.md, docs/*.md (excluding docs/feature-history.md history entries and docs/ec2.md's EC2-transport lines) pairs "connector" with "no inbound ports" unless the same line or paragraph carries a qualifier ("tested", "verified", "preview", or a link to the evidence section); (d) docs/ssm-connector.md contains no "Zellij" outside an explicitly historical evidence statement; (e) docs/ssm-connector.md states the browser-IDE separation (contains "browser" and "not supported" / "no browser-direct"). Must fail on main (regression for the unqualified README claims)
- [X] T023 [P] [US3] Unit test in tests/unit/cli/test_connector_cmd.py that `remo connector enroll` prints `PREVIEW_NOTICE` exactly once on stderr (stdout unchanged) and that `remo connector attach` output contains no preview text (error-line contract untouched)

### Implementation

- [X] T024 [US3] In src/remo_cli/core/connector.py add `PREVIEW_NOTICE` (one line: connector is a preview; see docs/ssm-connector.md "What has been verified"); in src/remo_cli/cli/connector.py make the group docstring start with "Preview:" and print `PREVIEW_NOTICE` to stderr at the start of `enroll_cmd`
- [X] T025 [US3] Amend docs/ssm-connector.md: a preview banner at the top ("Preview — see What has been verified"); replace "Zellij" in the architecture diagram with tmux; scope the opening "no inbound ports" sentence to the tested path; rewrite the "Reference deployment shapes" table as "What has been verified" with the 2026-09-29 live evidence scoped to shape (a) self-target, pre-tmux (neutralize the lab's private org/repo name to "an owner's connector lab"), and a "Not yet verified" list matching quickstart Part B; add "Reachability, authentication and limits" (outbound-only, caller IAM + document policy + Run As, the connector's own SSH identity and host-key pins; shell/attach only — no port forwarding, no file copy, no editor/IDE transport; AWS CLI Session Manager plugin only) and "Not a browser IDE transport" (no browser-direct SSM editor path exists or is assumed; IDE over SSH via SSM unsupported/untested); mark each changed claim "(Amendment, spec 037)"
- [X] T026 [US3] Amend README.md connector lines (~L256 table "Access" row note, ~L267–272 paragraph, ~L794 command block comment): mark the connector "(preview)", qualify "no inbound ports" for the connector to the verified path with a link to docs/ssm-connector.md and docs/transports.md; leave EC2's SSM transport wording as-is but link docs/transports.md once
- [X] T027 [US3] Run `uv run --no-sync pytest tests/unit/test_docs_transport_claims.py tests/unit/cli/test_connector_cmd.py tests/unit/test_docs_structure.py tests/unit/test_docs_examples.py tests/unit/test_docs_runtime_claims.py`

---

## Phase 6: User Story 4 — Enrollment installs the right remo and re-runs without a spent secret (P2)

**Goal**: FR-022–FR-028. **Independent test**: provider/CLI unit tests with fakes + ansible structure tests.

### Tests

- [X] T028 [P] [US4] Unit tests in tests/unit/core/test_connector_release_floor.py for `release_predates_contract` (data-model.md `ConnectorPin` ordering): `4.4.2`, `4.4.0rc3`, `5.0.0rc1`, `5.0.0rc3` → True; `5.0.0`, `5.0.0rc4`, `5.0.1`, `6.0.0`, `5.0.1.dev1` → False; `5.0.0.dev9` → True; ordering dev < a < b < rc < final; malformed input → `ValueError`
- [X] T029 [P] [US4] Unit tests in tests/unit/providers/test_connector_enroll.py: origin gate (patch `detect_origin`) RECORDED/PYPI default-pin to `remo_cli.__version__`; SOURCE and UNKNOWN refuse with both flags named, before `get_release_cli_wheel` and before `run_playbook`; `--remo-version 5.0.0rc3` and `4.4.2` refused by the floor before the manifest lookup; `--remo-source` bypasses origin and floor; no code path references a package index (assert the vars payload has `remo_release_wheel` or `remo_source`, never an index URL / `remo-cli==`)
- [X] T030 [P] [US4] Unit tests in tests/unit/providers/test_connector_enroll.py for `registration_state` (data-model.md `RegistrationState`): stdout `REGISTERED\n` / `UNREGISTERED\n` map; `NOSUDO`, empty, `garbage`, rc 255, `TimeoutExpired`, `OSError` → `PreconditionError` naming the host; the argv is `probe_argv(host, <fixed command>)` with the exact command from contracts/connector-enroll.md; enroll with `code=None` on a registered connector writes a vars file WITHOUT `ssm_activation_code`; enroll with a code on an unregistered one writes it (0600, deleted after, also on playbook exception); `code=None` on unregistered → `PreconditionError` (fresh-activation message) before `run_playbook`; pre-flight order: argument validation and pin refusals happen before any probe (probe mock not called)
- [X] T031 [P] [US4] Unit tests in tests/unit/cli/test_connector_cmd.py: when the provider pre-flight says registered, `click.prompt` is not called and stdin is not read (a stdin that raises on read), and the "already registered: no activation code needed" line is printed; when unregistered, TTY → hidden prompt, pipe → one stdin line; mutual-exclusion usage error unchanged
- [X] T032 [P] [US4] Ansible structure tests in tests/ansible/test_ssm_connector_role.py: play 1 of ansible/ssm_connector_enroll.yml no longer asserts `ssm_activation_code`; the role's first assert no longer requires it; a `no_log` `fail` task requiring the code exists, ordered AFTER the registration `stat` probe and BEFORE the register task, conditioned on the probe being absent and `ssm_activation_code | default('')` empty; every task referencing `ssm_activation_code` keeps `no_log: true` (existing test); install_remo.yml has a failure path whose message names `--remo-source` and "host-key policy"; registered-var `| default()` test still passes; both playbook syntax checks still pass (they skip only when Galaxy collections are missing — existing behavior); FR-027: assert ansible/ssm_connector_unenroll.yml still removes `/var/lib/amazon/ssm/registration` so a later enroll sees UNREGISTERED and requires a fresh code

### Implementation

- [X] T033 [US4] In src/remo_cli/core/connector.py add `LAST_RELEASE_WITHOUT_CONNECTOR_INSTALL_CONTRACT = "5.0.0rc3"` and `release_predates_contract(version: str) -> bool` (stdlib comparator for `N.N.N[(a|b|rc)N|.devN]`, research.md R11.2, data-model.md `ConnectorPin`), with a docstring citing the 2026-12-15 release facts
- [X] T034 [US4] In src/remo_cli/providers/connector.py add `RegistrationState` (enum) and `registration_state(host)` per contracts/connector-enroll.md; split `enroll` into a pre-flight (`prepare_enroll(name, *, activation_id, region, expose, run_as_user, remo_version, remo_source) -> EnrollPlan` carrying validated inputs, resolved pin and `needs_code`) and `enroll(plan, *, code: str | None, verbose)` — or keep `enroll(...)` as a thin wrapper so existing call sites/tests keep working; implement the origin gate (core/install_record.detect_origin) and version floor (research.md R11.1/R11.2); include `ssm_activation_code` in the 0600 vars file only when a code is used; empty code on an unregistered connector → `PreconditionError` before the playbook
- [X] T035 [US4] In src/remo_cli/cli/connector.py: call the provider pre-flight first; read the code (prompt/stdin) only when `plan.needs_code`; otherwise print `Connector NAME is already registered: no activation code needed.`; update `--remo-version` help ("exact GitHub release; default: this CLI's version when it is an installed release") and the command docstring
- [X] T036 [US4] In ansible/ssm_connector_enroll.yml drop `ssm_activation_code` from play 1's assert (keep `no_log`); in ansible/roles/ssm_connector/tasks/main.yml drop it from the first assert, and after "Probe for an existing SSM registration" add a `no_log: true` `ansible.builtin.fail` with the fresh-activation message when `not (ssm_registration_probe.stat.exists | default(false))` and `(ssm_activation_code | default('') | string | length) == 0`; in ansible/roles/ssm_connector/tasks/install_remo.yml make the candidate-policy check `failed_when: false` + a following `fail` task (guarded with `| default()`) whose message names the missing host-key policy, a newer release, and `--remo-source`; update the header comments that describe the code's handling
- [X] T037 [US4] Run `uv run --no-sync pytest tests/unit/core/test_connector_release_floor.py tests/unit/providers/test_connector_enroll.py tests/unit/providers/test_connector_attach.py tests/unit/cli/test_connector_cmd.py tests/unit/cli/test_connector_lazy_import.py tests/ansible/test_ssm_connector_role.py tests/unit/test_architecture.py tests/unit/test_architecture_provider_literals.py`; record counts

---

## Phase 7: User Story 5 — Resume tolerates a slow connection (P2)

**Goal**: FR-029–FR-030. **Independent test**: unit fakes + delayed real sshd.

### Tests

- [X] T038 [P] [US5] Unit tests in tests/unit/core/test_resume.py: `warm_connection` runs `prefix + ["true"]` with `timeout=CONNECT_TIMEOUT_S` (30.0) before `lookup_tab` (call order asserted), lookup still gets `timeout=LOOKUP_TIMEOUT_S` (5.0); warm-up rc 255 / `TimeoutExpired` / `OSError` → `(None, "unreachable")` and `lookup_tab` not called; local access (`access.remote` False) skips the warm-up; `is_project_live` unchanged
- [X] T039 [P] [US5] Integration test tests/integration/test_resume_slow_connect.py (T003 fixture): a host whose SSH config adds a ProxyCommand that sleeps 6 s then relays to the fixture port (`nc` if present, else a small Python relay script written to tmp); a fake `remo-host` in the fixture's `<tmp>/bin` (on the session PATH via the T003 `SetEnv`) answering `sessions lookup` with a valid protocol-v1 reply (match `core/remo_host_client.lookup_tab`'s expected JSON); assert `run_lookup` returns status `ok` and the whole call finishes well under 30 s; without the warm-up (monkeypatch `warm_connection` to return True without connecting) the same lookup times out → `unreachable` (regression proof for #246)

### Implementation

- [X] T040 [US5] In src/remo_cli/core/resume.py add `CONNECT_TIMEOUT_S = 30.0` and `warm_connection(host) -> bool` (research.md R10; subprocess with `stdin=DEVNULL`, captured output, typed handling of `TimeoutExpired`/`OSError`, skipped for non-remote access) and call it at the top of `run_lookup`; update the module docstring (5 s lookup after a separately bounded connection)
- [X] T041 [US5] Run `uv run --no-sync pytest tests/unit/core/test_resume.py tests/unit/cli/test_resume.py tests/unit/cli/test_resume_local.py` and `REMO_REQUIRE_SSHD_FIXTURE=1 uv run --no-sync pytest tests/integration/test_resume_slow_connect.py`; record counts

---

## Phase 8: User Story 6 — One transport guide (P3)

- [X] T042 [US6] Create docs/transports.md: transport × capability matrix (direct SSH, SSH over SSM (EC2), SSM connector (preview), local host × shell/attach, resume, `-L`, `remo cp`, connector attach) with per-cell support + evidence (data-model.md "Evidence record": unit test, real local sshd test (this spec's integration suite), provider smoke — PR incus / main+weekly paid aws+hetzner+incus, live lab 2026-09-29 pre-tmux, NOT RUN + access needed); reachability (who dials whom, inbound ports), authentication (SSH keys, host-key trust per docs/ssh-host-trust.md, AWS IAM + Run As), limits (connector shell-only; local host no `-L`/no `cp`; macOS forwarding/copy not run; `openrsync` not qualified), the forwarding guarantees (loopback bind, ends with the session, fails if it cannot bind) and copy rules (`-r` both ways, trailing slash, modes kept, ownership not forced); "Known open issues": the intermittent SSM `TargetNotConnected` drop on EC2 SSH-over-SSM right after Docker installs, root cause under investigation, a failure-only diagnosis step runs in the aws smoke job; "SSM is optional": nothing in ordinary SSH use needs AWS
- [X] T043 [US6] Link docs/transports.md from docs/ec2.md (the "no inbound ports" section ~L363: add one sentence linking the guide and the known open issue) and from docs/ssm-connector.md and README.md (docs list / connector paragraph); extend tests/unit/test_docs_transport_claims.py to assert every relative link in docs/transports.md resolves and every `remo …` command it names exists in the Click tree

---

## Phase 9: User Story 7 — The live connector gate, ready to run (P3)

- [X] T044 [US7] Publish the SC-008 checklist: amend specs/025-ssm-connector/quickstart.md (marked "Amendment (spec 037)") to point its live sections (§D–F) at specs/037-transport-qualification/quickstart.md Part B, and amend specs/025-ssm-connector/spec.md SC-008 with a marked amendment: status blocked/NOT RUN, the access it needs, the scoped 2026-09-29 evidence; do not change spec 025's contract text
- [X] T045 [US7] Add a "What has been verified / Live gate status" pointer in docs/ssm-connector.md to the checklist and state the exact access needed (authorized AWS test account + listed IAM permissions, owner cost approval, Proxmox LXC, Hetzner host, non-AWS host); note that no published release yet carries the connector install contract, so a live run today needs `--remo-source`

---

## Phase 10: Polish & Cross-Cutting

- [X] T046 Update CLAUDE.md and AGENTS.md project-structure diagrams minimally and additively: one line per new path (`docs/transports.md` if docs are listed; `tests/integration/sshd_fixture.py` only if tests are listed — follow what tests/unit/test_docs_structure.py enforces) and extend the existing comments for `core/rsync.py`, `core/ssh.py`, `core/resume.py`, `core/connector.py`, `cli/connector.py` where their described behavior changed; do not reflow other lines
- [X] T047 Add a 037 entry at the TOP of CLAUDE.md "Recent Changes" (one paragraph, house style, ends with `(037-transport-qualification)`), move the displaced oldest entry (030-local-host-ssh) verbatim to the top of docs/feature-history.md's list; mirror the same Recent Changes edit in AGENTS.md only if its list matches (else append the 037 line without removal); keep the SPECKIT pointer at spec 037
- [X] T048 [P] Grep docs/ssh-host-trust.md, docs/local.md, docs/install.md and docs/providers.md for claims this change contradicts (`-L` behavior, `remo cp` recursion, `ss`, connector availability) and correct only those lines; record "no edit needed" in evidence.md when none
- [X] T049 Run the gates: `uv run ruff check src/remo_cli`, `uv run mypy src/remo_cli`, `uv run ruff format --check plugins/hetzner plugins/ec2`; fix findings in changed files
- [X] T050 Tier 2 wheel check (the ssm_connector role is package data): `uv build --wheel --all-packages -o dist && scripts/check_plugin_wheels.sh dist`; record result; remove `dist/` afterwards
- [X] T051 Full core suite: `uv sync --all-extras --no-extra hetzner --no-extra ec2 && REMO_REQUIRE_SSHD_FIXTURE=1 uv run --no-sync --with pytest-xdist pytest -n auto -q` (fall back to serial if xdist misbehaves); record pass/fail/skip counts and every baseline failure (e.g. root-only environmental failures) in evidence.md — fix every failure caused by this change
- [X] T052 Plugin suites: `uv sync --all-extras && uv run --no-sync pytest plugins/hetzner/tests -q` and `uv run --no-sync pytest plugins/ec2/tests -q` (the EC2 proxy hook feeds the tunnel/copy argv); record counts; re-sync the core env afterwards
- [X] T053 Finalize specs/037-transport-qualification/evidence.md: environment (OS, OpenSSH, rsync, Python), exact commands, pass/fail/skip counts, the real-sshd evidence per FR, and the NOT RUN list (quickstart Part B items with the access each needs; macOS; EC2 real-instance forwarding/copy)

## Deferred Work / follow-up issues

- [X] T054 Search existing issues first (`gh api 'repos/get2knowio/remo/issues?state=all&per_page=100' --paginate --jq '.[] | "\(.number) \(.title)"' | grep -i -E 'preview|connector|macos|rsync|self-port|forward'`), then file ONLY genuinely new ones with `gh api repos/get2knowio/remo/issues -f title=… -f body=…` (product-neutral, no secrets): (1) "SSM connector: lift the preview label once the SC-008 live gate passes on the tmux release line" (body: link specs/037 quickstart Part B, criteria B4–B19, the access needed); (2) "Qualify remo shell -L and remo cp on macOS (incl. openrsync)". Do NOT file `--self-port` (already tracked in #207's body). Record the filed numbers here and in docs/ssm-connector.md / docs/transports.md where they are referenced. Do not comment on or close #207, #208, #210, #223, #224, #246 (the parent session owns the issue sweep)
  - Filed: #331 "SSM connector: lift the preview label once the SC-008 live gate passes on the tmux release line", #332 "Qualify remo shell -L and remo cp on macOS (incl. openrsync)". `--self-port` not filed (already in #207's body).

## Dependencies & Execution Order

- Phase 1 → Phase 2 (fixture) → US1, US2, US5 (need the fixture); US3, US4 need only Phase 1.
- US6 (T042–T043) after US1–US5 settle (documents their outcomes); US7 after US3 (shares docs/ssm-connector.md).
- T046–T053 after all stories; T054 after T042/T045 (records issue numbers into docs).
- Same-file sequencing: T010 → T011 (core/ssh.py); T015/T016 same file (write together); T029/T030 same file (write together); T024 → T035 (cli/connector.py); T025 → T043 → T045 (docs/ssm-connector.md).

## Parallel Opportunities

- After Phase 2: US1 (core/ssh.py, host_access.py), US2 (core/rsync.py, cli/cp.py), US4 (providers/connector.py, core/connector.py, ansible/) and US5 (core/resume.py) touch disjoint files and can proceed in parallel; US3's docs edits can proceed alongside.
- Test-writing tasks marked [P] within a story can be written in parallel.

## Implementation Strategy

MVP = Phase 1–2 + US1 (forwarding is the most security-relevant defect). Then US2,
US3 (honesty is required for merge), US4, US5, US6, US7, Polish. Every story ends
with its targeted test run recorded in evidence.md.

## Implementation notes and deviations

- T012: three baseline pins changed, not one (`test_menu_with_tunnel_when_probe_says_menu`, the tunnel half of `test_menu_command_never_changes_project_paths`, `test_tunnel`), all through one `TUNNEL` constant. `TestResumeArgv.test_lookup_and_liveness_pass_the_prefix` additionally pins the T040 warm-up argv (`prefix + ["true"]`).
- T010/T011 (review finding): a tunnel session also emits `-o ControlPath=none` first, so connection sharing enabled by the user's own ssh_config cannot keep its forwards alive either (`test_forward_ends_even_when_ssh_config_shares_connections`, fails without it). research.md R1 and data-model.md updated.
- T019: stderr is captured through a pipe read to EOF, not a temp file — measured: a remote error relayed by ssh can arrive after rsync exits, and a file read at exit came up empty.
- T019 (review finding): rsync failure hints check exit 255 before "permission denied", so an SSH `Permission denied (publickey)` reads as a connection failure, not a destination problem.
- T023/T031: the enroll CLI tests (preview notice once on stderr, registered → no prompt/no stdin read) live in tests/unit/providers/test_connector_enroll.py next to the existing enroll CLI tests; tests/unit/cli/test_connector_cmd.py carries the group-help "preview" and attach-has-no-preview tests.
- T036: the registration probe moved to right after the role's first assert (it was later in the role) so the code requirement can depend on it; T036 also removed the probe's old position.
- FR-027: ansible/ssm_connector_unenroll.yml now removes `/var/lib/amazon/ssm/registration` explicitly after `-register -clear`.
- Review finding (full suite under load): copying through a path that crosses a regular file exits 3, and rsync lost its own reason in 2 of 60 loaded runs; `failure_hint` now has a "not a directory" rule and an exit-3 hint that does not depend on rsync's text (`test_exit_3_gets_a_hint_even_when_rsync_said_nothing`).
- T051: the full core suite ran with `-n 4`; its 141 non-037 failures reproduce on `origin/main` in this container (see evidence.md).
