# Research: Optional SSM Connectivity and Supported Transport Qualification

All measurements on 2026-12-15 at `origin/main` `bc1c32a`, Linux workstation,
OpenSSH_9.6p1 (client and server), rsync 3.2.8, a throwaway `sshd` bound to
`127.0.0.1` with a temporary host key and authorized key, and a Python
`http.server` standing in for a remote service.

## R1. Forwards outlive the session through the ControlMaster

**Measured.** `SshAccess.interactive_argv` (`src/remo_cli/core/host_access.py`)
always builds the interactive argv with `multiplex=True`
(`ControlMaster=auto`, `ControlPath=~/.ssh/remo-%r@%h-%p`, `ControlPersist=60s`,
`core/ssh.build_ssh_opts`). `remo shell -L` puts the `-L` on that argv.

| Case | Result |
|------|--------|
| A. master already exists (the pre-connect probe uses the same multiplexed prefix), then a `-L` client runs and exits | forwarded port still answered HTTP 200 after the client exited |
| B. no master; the `-L` client becomes the ControlPersist master | forwarded port still listening after the session ended |
| C. mux options followed by `-o ControlPath=none` | still multiplexed — ssh keeps the **first** value it sees for an option, so an override appended later is ignored |
| C'. no mux options at all | forward reached the service during the session; port closed immediately after |

**Decision.** A session that requests at least one forward is built with
`multiplex=False` (no ControlMaster/ControlPath/ControlPersist options at all), so
the SSH process that owns the forwards is the session's own and they end with it.
`SshAccess.interactive_argv` gains a `multiplex: bool = True` keyword; only
`shell_connect` passes `False`, and only when `tunnels` is non-empty. With
remo's own mux options gone, a leading `-o ControlPath=none` is then the FIRST
ControlPath value, so it also turns off connection sharing that the user's own
ssh_config enables (review finding, implement phase: a `-F` config with
`ControlMaster auto` + `ControlPersist` made the session a shared master whose
forward outlived it; with `ControlPath=none` first it closed at exit —
`test_forward_ends_even_when_ssh_config_shares_connections`).

**Rationale.** It is the only option that guarantees cleanup without racing a
shared master (`ssh -O cancel` after exit would miss crashes and would cancel a
forward another session asked for).

**Alternatives rejected.** `ssh -O cancel` on exit (not crash-safe, can cancel
another session's forward); `ControlPersist=no` (still mux-client into an existing
master); appending `ControlPath=none` AFTER remo's mux options (ignored, case C — it
works only once those options are gone, which is how it is used above).

**Cost.** A tunnel session no longer reuses a warm master, so it pays one extra
handshake (on SSH over SSM, several seconds). Sessions without tunnels are
unchanged. The receipt check after a `--terminal` attach still uses the
multiplexed prefix and simply opens its own master if none exists.

## R2. Forwards can listen on every interface

**Measured.** `-L 19095:localhost:18080` with `GatewayPorts=yes` in the user's
SSH config listened on `0.0.0.0:19095`; `-L 127.0.0.1:19096:localhost:18080`
listened on `127.0.0.1:19096` only (both read from `/proc/net/tcp`). Default
config: loopback.

**Decision.** Always emit `-L 127.0.0.1:<local>:localhost:<remote>`. The target
stays `localhost` on the remote side (unchanged behavior: the host's own
loopback, resolved there).

## R3. A failed forward is silent

**Measured.** With the local port already bound by another process: without
`ExitOnForwardFailure` ssh printed `Could not request local forwarding.` and ran
the remote command (rc 0); with `-o ExitOnForwardFailure=yes` it exited 255
before running it.

**Decision.** Tunnel sessions add `-o ExitOnForwardFailure=yes`. If ssh then
exits 255 the user has already seen ssh's own "cannot listen" line; remo adds
nothing (it cannot distinguish 255 causes reliably). The pre-check (R4) makes
this the rare race case.

## R4. The collision pre-check silently does nothing without `ss`

**Measured.** `shell_connect` runs `ss -tlnH 'sport = :PORT'` only
`if shutil.which("ss")`. This container has no `ss`; macOS has none either.

**Decision.** `core/ssh.check_local_port(port)`: create an IPv4 TCP socket
without `SO_REUSEADDR`, `bind(("127.0.0.1", port))`, close. `EADDRINUSE` →
`PreconditionError("Local port N is already in use … pick another: -L M:N")`;
`EACCES` → `PreconditionError("Local port N needs administrator rights …")`;
other `OSError` → `PreconditionError` naming the error. Duplicate local ports in
one invocation are detected during parsing (`parse_tunnels`) before any socket is
touched.

**Rationale.** Stdlib-only, identical on Linux and macOS, and it tests the exact
address ssh will bind (R2). A probe-then-bind race remains (another program could
take the port in between) — R3 turns that race into a hard failure.

## R5. Tunnel spec errors terminate the process from `core/`

**Measured.** `shell_connect` raises `SystemExit("Error: Invalid tunnel
specification: …")` and `SystemExit("Error: Local port N is already in use.")`.

**Decision.** `parse_tunnels(specs) -> list[TunnelSpec]` raises
`PreconditionError` for: non-integer parts, more than one `:`, empty, a port out
of range (via the existing `validate_port`, whose errors are re-raised as
`PreconditionError` if they are not already typed), duplicate local port.
`cli/shell.py` and `cli/resume.py` already wrap `connect_to_host` in
`_exit_on_provider_error` (one line, exit code from the error). Parsing happens
at the top of `shell_connect`, before `print_info("Connecting…")`.

## R6. `remo cp` recurses without `-r` on download

**Measured.** `rsync -az` (what `core/rsync.transfer` runs) copied a remote
directory without `-r`, rc 0. `rsync -lptgoDz` (`-a` minus `-r`) printed
`skipping directory src` on **stdout** and exited 0 — no error, nothing copied.

**Decision.** Non-recursive transfers run `rsync -a --no-recursive …`; recursive
ones `rsync -a …` (the explicit `-r` that `transfer` appends today is redundant
with `-a` and is dropped). `transfer` captures stdout (when `--progress` is set it
streams each line through to the terminal while scanning), collects every line
matching `^skipping directory (.+)$`, and if any were found prints one error per
directory — `'NAME' is a directory: use -r to copy directories` — and returns a
non-zero code even if rsync returned 0. Regular files named alongside are copied
(POSIX `cp` semantics, clarified in the spec). Uploads keep the existing local
pre-check in `cli/cp.py` (refuse before any transfer).

**Alternatives rejected.** A remote `test -d` round-trip per source (extra
connection, slow over SSM); `--dirs` (creates empty directories, hides the
mistake).

## R7. `remo cp` breaks on an SSH option containing a double quote

**Measured.** `transfer` builds `-e 'ssh "opt1" "opt2" …'`. rsync splits `-e` on
spaces, honoring single and double quotes, and "doubling a quote inside a quoted
string gives you that quote" (rsync(1), `--rsh`). `build_ssh_opts` emits
`UserKnownHostsFile="/dir with space/kh"` when the path contains whitespace, so
the `-e` string contained unescaped inner quotes: ssh received a split argument
and failed (`Could not resolve hostname h/known_hosts`, rsync rc 255). With every
inner `"` doubled the same transfer succeeded (rc 0).

**Decision.** `core/rsync.rsync_e_command(ssh_opts) -> str` returns
`"ssh" + "".join(' "' + opt.replace('"', '""') + '"' for opt in ssh_opts)`.
Single quotes are literal inside double quotes, so the EC2 ProxyCommand
(`--parameters 'portNumber=%p'`, a `shlex.quote`d `AWS_PROFILE`) is unaffected.
A unit test re-implements rsync's documented splitter and round-trips a corpus
(spaces, `"`, `'`, `%`, `=`, a ProxyCommand) back to the exact argv; the
integration test proves it with the real rsync.

## R8. Ownership on copy

**Measured/decided.** `-a` includes `-o -g`. A non-root receiver silently cannot
change owner, but a **root** workstation receiving a download would recreate the
remote numeric uid/gid locally, which is meaningless across machines. Decision:
always pass `--no-owner --no-group`; modes (`-p`), times, links are preserved.
Tested as root (this container) and documented.

## R9. Copy error messages

**Decision.** `transfer` keeps returning rsync's exit code and printing rsync's
stderr, and adds one actionable hint line for recognised cases:

| Signal | Hint |
|--------|------|
| local `FileNotFoundError` spawning rsync (existing) | `rsync is not installed. Install rsync and try again.` (unchanged) |
| stderr contains `command not found` / `rsync: not found` and rc in {12, 127} | `rsync is missing on <host>: install it there (e.g. sudo apt install rsync)` |
| stderr contains `No such file or directory` and rc 23 | `A source path does not exist on <side>` |
| stderr contains `Permission denied` | `Permission denied at the destination: check the path and its owner` |
| stderr contains `mkdir` … `failed` (rc 11/23) | `The destination directory does not exist: create its parent first` |
| rc 255 | `SSH connection failed (exit 255): check 'remo shell <host>' works` |

`cli/cp.py` already refuses: missing local source, mixing local/remote, remote to
remote, local host. Unknown host: `resolve_remo_host_by_name` raises
`SystemExit`/typed error — characterized by a test, message unchanged.

## R10. Resume's lookup budget includes connection setup (#246)

**Measured (code).** `core/resume.run_lookup` and `is_project_live` call
`lookup_tab`/`list_sessions` with `timeout=LOOKUP_TIMEOUT_S` (5 s) on
`get_host_access(host).command_prefix(host, batch=True)` — a multiplexed,
BatchMode prefix — via `subprocess.run(capture_output=True, timeout=…)`. With no
master, connection setup happens inside the 5 s.

**Decision.** `core/resume.CONNECT_TIMEOUT_S = 30.0` and
`warm_connection(host) -> bool`: for a remote access, run `prefix + ["true"]`
with `timeout=CONNECT_TIMEOUT_S`, `stdin=DEVNULL`, captured output; `True` on rc
0. `run_lookup` calls it first: `False` (rc ≠ 0, timeout, `OSError`) →
`(None, "unreachable")` without a lookup; `True` → the lookup proceeds under the
unchanged 5 s budget, reusing the master the warm-up left behind
(`ControlPersist=60s`). `is_project_live` is called only after `run_lookup` (same
master) and is unchanged. Local access (`access.remote` false) skips the warm-up.

**Verified.** The persisted master (OpenSSH redirects its stdio to `/dev/null` on
backgrounding) does not hold the captured pipes open — proven by the integration
test, which completes in seconds with a 6 s connect delay.

**Documented limit.** If the user's own SSH config disables multiplexing, the
lookup opens its own connection again and the old behavior returns.

## R11. Connector enrollment (#224)

**Measured (code + release API, 2026-12-15).**

- `providers/connector.enroll` resolves the default pin as
  `remo_version or remo_cli.__version__` and calls
  `core/version.get_release_cli_wheel`, which reads the GitHub release
  `manifest.json` and returns the checksum-pinned wheel; `install_remo.yml`
  downloads exactly that wheel with `checksum: sha256:…`, runs the candidate's
  `remo connector host-key-policy` and refuses one that does not print
  `remo_required_host_key_policy`. No code path uses a package index. **#224 (a)'s
  PyPI fallback is already gone (spec 035)**.
- Releases: stable `v4.4.x` have no `manifest.json`; `rc-5.0.0rc1`..`rc3` have
  manifests; the connector first shipped in `rc-4.4.0rc3`; **no published release
  implements `remo connector host-key-policy`** (spec 035 is unreleased). Today
  every `--remo-version` enrollment fails late, at the candidate check on the
  connector; only `--remo-source` works.
- A source checkout of `main` reports `4.4.2` (`pyproject.toml`) and therefore
  defaulted to pinning `v4.4.2`, a release that differs from the working tree and
  has no manifest — the confusing late failure #224 describes.
- The activation code is read by `cli/connector.enroll_cmd` before the provider
  runs; `ssm_connector_enroll.yml` (play 1) and the role's first task both assert
  it non-empty, although the registration task itself is skipped when
  `/var/lib/amazon/ssm/registration` exists.
- `ssm_connector_unenroll.yml` removes `/var/lib/amazon/ssm/registration`, so a
  re-enrollment after unenroll needs a new activation.

**Decisions.**

1. **Origin gate (FR-023).** With neither flag, `enroll` consults
   `core/install_record.detect_origin()`: `RECORDED` (installer-made) and `PYPI`
   (an index-installed exact version — still resolved only through the GitHub
   manifest) may default to `remo_cli.__version__`; `SOURCE` and `UNKNOWN` raise
   `PreconditionError`: *"This remo runs from a source checkout (or an install
   whose release cannot be determined), so there is no release to pin. Choose one:
   --remo-version X.Y.Z (a GitHub release) or --remo-source 'remo-cli @
   git+https://github.com/get2knowio/remo@<ref>'."*
2. **Version floor (FR-024).** `core/connector.LAST_RELEASE_WITHOUT_CONNECTOR_INSTALL_CONTRACT
   = "5.0.0rc3"` and `release_predates_contract(version) -> bool` with a small
   comparator over the accepted grammar
   `N.N.N[(a|b|rc)N|.devN]` (PEP 440 order: dev < a < b < rc < final). Any pin
   `<=` the constant is refused before automation, naming the constant and the
   reason. `packaging` is not a declared dependency and is not added. When a
   release that carries the contract ships, nothing needs to change; the constant
   only ever records history.
3. **Candidate failure message.** `install_remo.yml`'s candidate check gets a
   `fail_msg`-equivalent (a following `fail` task, since `command` has no
   `fail_msg`) stating the release lacks the required host-key policy and to use a
   newer release or `--remo-source`.
4. **Registration probe (FR-025/026).** `providers/connector.registration_state(name)
   -> RegistrationState` runs, over `get_host_access(host).probe_argv(host, CMD)`
   (BatchMode, ConnectTimeout=10), the fixed POSIX command
   `if sudo -n true 2>/dev/null; then if sudo -n test -e /var/lib/amazon/ssm/registration; then echo REGISTERED; else echo UNREGISTERED; fi; else echo NOSUDO; fi`
   and maps exactly one trimmed stdout token. `NOSUDO`, any other output, rc ≠ 0,
   timeout or spawn failure → `PreconditionError` naming the host and the reason.
   The probe runs **before** the CLI reads any code. Pre-flight order in the
   provider: name/expose/region/run-as validation → pin resolution → registration
   probe (so an invalid command line never costs an SSH round-trip).
5. **Code flow.** `cli/connector.enroll_cmd` calls a provider pre-flight
   (`prepare_enroll(...) -> EnrollPlan`) that does all validation including the
   probe; it reads the code (prompt/stdin) only when `plan.needs_code`; when
   registered it prints `Connector NAME is already registered: no activation code
   needed.` and does not touch stdin. `enroll(plan, code=None|str)` writes
   `ssm_activation_code` into the 0600 vars file only when a code is used.
6. **Automation.** Play 1 of `ssm_connector_enroll.yml` drops the code from its
   assert. In the role, the registration probe moves before a new `no_log` `fail`
   task: *when not registered and the code is empty* → fail with a fresh-activation
   message. Defense in depth: the CLI probe is authoritative for prompting; the
   role is authoritative on the host.
7. **Preview (FR-016).** `core/connector.PREVIEW_NOTICE` printed once to stderr at
   the start of `enroll_cmd`; the `connector` group docstring starts with
   "Preview:". `attach` output unchanged.

## R12. Integration fixture

**Measured.** `sshd` runs unprivileged as the invoking user (verified as a fresh
non-root user) when given an **absolute** config path (sshd re-execs itself;
a relative `-f` broke the re-exec and reset every connection), `UsePAM no`,
`StrictModes no`, a temp `HostKey`, `AuthorizedKeysFile`, `PidFile`, and
`ListenAddress 127.0.0.1` on a free port. A non-root server can only log in its
own user, which is what the tests need.

**Decision.** `tests/integration/sshd_fixture.py` provides a session-scoped
fixture yielding host/port/user/identity/known_hosts and a `KnownHost`-shaped
registry entry (`type: ssh` added host with `ssh_identity`), plus
`REMO_SSH_KNOWN_HOSTS_FILE`-based trust so the user's `~/.ssh` is never touched.
If `sshd`/`rsync` are missing: `pytest.skip` **unless** `REMO_REQUIRE_SSHD_FIXTURE=1`,
in which case `pytest.fail`. CI's core Tests job installs `openssh-server rsync`
and sets the variable, so the qualification can never silently skip there.
Slow-connect simulation: `ProxyCommand=sh -c 'sleep 6; exec nc 127.0.0.1 PORT'`
— or, where `nc` is absent, an `ssh -W`-free Python one-liner relay — chosen at
fixture time.

## R13. What stays NOT RUN

- Spec 025 SC-008 live gate, every item (quickstart Part B), needs: an authorized
  AWS test account with permission to create hybrid activations, session
  documents and IAM policies; owner approval for Session Manager cost; a Proxmox
  host with an unprivileged LXC; a Hetzner host; at least one non-AWS host
  reachable only from the connector.
- macOS: forwarding and copy on macOS (and its bundled `openrsync`) are not run in
  this change; the code path is portable (R4) but not exercised.
- EC2 SSH-over-SSM forwarding/copy/resume against a real instance: covered only by
  argv-level tests here; the paid smoke job does not exercise `-L`/`cp`.
- Known open issue (not addressed): the intermittent SSM `TargetNotConnected`
  drop on the EC2 SSH-over-SSM transport right after Docker installs; the aws
  smoke job carries a failure-only diagnosis step for it, unchanged here.
