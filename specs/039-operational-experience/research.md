# Research: Onboarding, Noninteractive CLI and Operational Experience

Verified against `main` at `7ad6eae` on 2026-12-16.

## R1 — Where output goes today

- `core/output.py`: `print_error` → stderr; `print_success`, `print_info`,
  `print_warning` → stdout, always with ANSI color.
- Plugin discovery warnings (`core/provider_plugins.py`) use `print_warning`.
- `cli/main.py::_post_command_hook` prints the passive update hint and the stale
  completion hint with `print_info` (stdout) after every command.
- Decision: warnings and post-command hints → stderr; info/success stay on
  stdout (they are a human command's result). Color only when the stream is a
  TTY and `NO_COLOR` is unset. Alternatives rejected: moving all output to
  stderr (breaks every human-readable command's stdout).

## R2 — JSON and exit codes

- No CLI command offers `--json` today (`remo-host` does, internally).
- `cli/providers/factory.py::provider_command` is the exit boundary
  (`ProviderError.exit_code`: 1 failure, 3 aborted); Click usage errors exit 2.
- Decision: a shared JSON wrapper emits `{"error":{"kind":<class>,"message":...}}`
  on stdout and the message on stderr, then exits with the same code. Codes stay
  0/1/2/3; `remo doctor` exits 1 when any check fails.

## R3 — Read-only discovery seams

- `remo-host sessions list` runs `remo_stop_rule_check` for every container
  with no terminal (remo-host.sh.j2 ~line 212) — a lifecycle action. Inventory
  must not call it.
- `remo-host projects list --json` returns name, path, source, status,
  terminals (no stop rule). `capabilities --json` returns protocol, host tools
  version, operations, tmux, docker, host_kind.
- `core/host_access.SshAccess.command_prefix(batch=True)` adds BatchMode and
  multiplexing; `LocalAccess` runs locally. Neither runs
  `run_pre_connect_hook` (only `remo shell`/`resume` do).
- `run_remo_host_json(..., timeout=)` bounds each call.
- Decision: per host, `capabilities` (5 s) then `projects list` (remaining
  budget) in a `ThreadPoolExecutor`; overall deadline = timeout + 2 s.

## R4 — Doctor inputs

- Install origin: `core/install_record.detect_origin()`.
- Plugins: `core/provider_plugins.plugin_load_records()`.
- Registry: `core/registry.py` parse/validate via `known_hosts.get_known_hosts`.
- Completion: `core/completion.stale_shells`.
- Collections: Ansible collections markers under the Ansible dir
  (`core/ansible_runner` lock markers); doctor reports `ansible-galaxy collection
  list` presence of `ansible/requirements.yml` entries when available, else warn.
- Host tools: `core/ssh.probe_host_tools` (fixed 15 s timeout today → add a
  `timeout` parameter), `remo_host_client.get_capabilities`,
  `known_hosts.upgrade_command_for`.
- SSH failure classification on stderr: "Host key verification failed",
  "REMOTE HOST IDENTIFICATION HAS CHANGED", "Permission denied",
  "Could not resolve hostname", "Connection refused", "timed out".

## R5 — Detached execution today

- `project-launch --detach --exec CMD` appends to the shared
  `~/.local/state/remo/<project>.log`, prints the log path, returns; no id,
  status or cancel. The worker PID is registered with the stop rule
  (`remo_sess_register`), so a running detached container command already
  keeps the container up.
- `remo-host` has a job engine for clone/rebuild: `start_job`, `jobs status`,
  ids `<kind>-<ts>-<hex>`, files `<id>.{json,log,exit}`, prune > 24 h by mtime
  regardless of whether the job is still running (a defect for long jobs).
- Decision: move the engine into `remo-lib.sh`, start detached launches as
  `exec` jobs, keep writing a one-line pointer to the old project log for
  backward compatibility, add `jobs list` and `jobs cancel`, prune finished
  jobs after 7 days and never a running one. `JobStatus` (shared with the frozen
  console and its generated types) is not changed; additive JSON fields only.

## R6 — Cancel inside a container

- Killing the host-side `<runtime> exec` client does not stop the process in
  the container. Decision: wrap the command as
  `bash -c 'printf %s $$ >/tmp/remo-job-$ID.pid; exec bash -lc "$1"' _ CMD`
  so the recorded PID is the command's shell; cancel runs
  `<runtime> exec --workspace-folder DIR sh -c 'kill -TERM <pid>'`, waits up to
  10 s, then KILL; then the host worker group. Limitation (documented):
  grandchildren that detach themselves inside the container may survive.

## R7 — Tab identity (#245)

- Options from the issue: per-process discriminator, nested multiplexer
  identities, or document the limit. Decision: both code options. tmux already
  includes its socket. One-time effect: tabs whose identity string changes fall
  back to the project menu on the next `remo resume`.

## R8 — #246

- Fixed by spec 037: `core/resume.run_lookup` calls `warm_connection()` (30 s)
  before the 5 s lookup; covered by `tests/integration/test_resume_slow_connect.py`.
  Recorded resolved; recommend closing the issue with the PR.

## R9 — #15 interactive smoke

- The Incus PR lane creates a container and checks SSH; no `remo shell` is
  driven. 037 covers forwarding against a loopback sshd. Decision: a stdlib
  `pty` driver (`tests/smoke/pty_shell.py`) runs `remo shell NAME -p smoke`
  on the Incus lane (project added with `remo projects add`), runs `whoami` and
  `echo $TERM`, detaches with the reserved key, and checks a `-L` forward to a
  `python3 -m http.server` started in the session. The picker scenario needs two
  instances and is tracked as a follow-up issue. Not runnable locally (no Incus).

## R10 — Cost notice

- Descriptors have no cost field. Decision: `cost_notice: str | None = None` on
  `ProviderDescriptor`; generated `create` prints it to stderr before the
  provider call; `remo list` marks `billable`. EC2/Hetzner declare text;
  Incus/Proxmox do not. Plugin floor (`remo-cli>=4.4.2`) is already documented as
  loose until the plugin release lane (#257); not changed here.

## Open owner decision

- OPEN-1 (spec Clarifications): opt-in idle handling. Not built; tracked as #349.
