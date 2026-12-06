# Contract: the host switch from Zellij (FR-080 to FR-083, FR-090)

Runs in every configure/upgrade play that renders host scripts (through
`roles/user_setup`) and in `ansible/local_setup.yml`.

## Probe — `ansible/tasks/multiplexer_switch_probe.yml`

1. If `host-info` already says `multiplexer=tmux`: `remo_switch_deferred:
   false`, no probe (second run is a no-op).
2. Else, as the remo user, list live Zellij sessions with today's pipeline
   (both `XDG_RUNTIME_DIR` variants; on macOS also
   `ZELLIJ_SOCKET_DIR=~/.local/state/remo/zellij`), keep names that are
   projects in the host's index (`remo-host projects list` names, or the
   folders under the projects root on hosts without an index), and set
   `remo_live_zellij_sessions`. `failed_when: false`; every registered value
   read with `| default()` (Principle V). No `zellij` binary → empty list.
3. `remo_switch_deferred: "{{ remo_live_zellij_sessions | length > 0 }}"`.

## Deferred

Skipped: tmux role's host tasks that change scripts, `host_scripts.yml`,
`.bashrc` edits, Zellij file removal. Still run: everything unrelated (other
tools). Final task prints, for each session: `zellij kill-session <name>`
after saving work, or `exit` in each pane; then the exact upgrade command to
re-run. The play succeeds.

## Switch

In order: tmux role (download + digest check, container tools), host
scripts (new templates), `host-info` with `multiplexer=tmux`, remove
`~/.config/zellij/config.kdl` and `layouts/minimal.kdl` only when their
SHA-256 is listed in `roles/user_setup/files/zellij-legacy.sha256` (each
historical render of the two templates), remove the `.bashrc` "DEVCONTAINER
AUTO-START" block, rewrite the "PROJECT MENU" block's guard from
`-z "$ZELLIJ"` to `-z "$REMO_TERMINAL"` (keeping `REMOTE_CONTAINERS` and
`REMO_MENU`), remove an empty `~/.local/state/remo/zellij`, and report:
"remo no longer uses Zellij; the binary at <path> is unused (remove it with
<apt remove zellij | rm /usr/local/bin/zellij>)". Local hosts get no
`.bashrc` blocks (unchanged from spec 029).

## Second run

`changed=0` (pinned by a playbook test run twice).

## Removal from the repository (FR-090)

`ansible/roles/zellij/` (tasks, defaults, `live_session_guard.yml`,
templates), `tests/ansible/test_zellij_live_session_guard.py` (its probe
cases move to the switch-probe test), `tests/unit/test_zellij_socket_dir.py`,
`tests/unit/test_session_dir_pin.py`, `remo_pin_session_dir`,
`zellij_session_name`, the top-level `project-menu.sh` copy. The legacy
digests file is the only Zellij artefact kept, for the switch.
