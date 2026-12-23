# Data Model: tmux Sessions With Several Terminals

**Spec**: [spec.md](spec.md) | **Research**: [research.md](research.md)

No registry change (format v2, no new type). No FastAPI model change. Every
new field below is additive. Paths are relative to the remo user's home on
the host unless they start with `/`.

## Session

One per project; lives in one tmux server.

| Field | Type / rule |
| --- | --- |
| `Session.key` | `<name>-<h8>`: the project name with every character outside `[A-Za-z0-9._-]` removed, `-`, the first 8 hex characters of SHA-256 of the project's absolute folder. At most 64 bytes (name truncated). |
| `Session.location` | `container` (project with a dev container) or `host`. Never both. |
| `Session.socket` | `container`: `/tmp/remo-tmux-<uid>/<key>.sock` inside the container. `host`: `.local/state/remo/tmux/<key>.sock`, or `/tmp/remo-tmux-<uid>/<key>.sock` when the home path is over 100 bytes. Folder mode 0700 and owned by the user, else refused (FR-025). |
| `Session.tmux_record` | File `<key>.tmux` beside the socket: one line, the absolute path of the tmux binary that started the server (FR-063). Written before the server starts; read before every attach. |
| `Session.base_session` | tmux session named `remo`; `destroy-unattached off`; never attached by a client directly. |
| `Session.config` | Always `-f <tools>/tmux.conf`, never `~/.tmux.conf` (FR-024). |

Lifecycle: absent → (first `view`, `new`, or `view --exec`) → live (≥ 1
terminal) → absent when its last terminal ends (the server exits with its
last window).

## Terminal

A tmux window of the base session.

| Field | Type / rule |
| --- | --- |
| `Terminal.number` | tmux window index, integer 1..99, unchanged while it lives; a new terminal takes the lowest free index (`base-index 1`, `renumber-windows off`) (FR-004). |
| `Terminal.name` | Optional; matches `[A-Za-z0-9._-]{0,32}`; set with `remo-term name N NAME` or `Ctrl ]` `,` (other characters are removed). |
| `Terminal.program` | `remo-term shell` (login shell) or `remo-term run -- CMD` (`--exec`). |
| `Terminal.busy` | True when the pane's foreground command (`#{pane_current_command}`) is not the login shell's name: the name tmux showed for the shell once it started, recorded by remo-term outside the shell as the pane option `@remo_shell` (#316), else the login shell's basename (the server-wide `@remo_shell`, for a terminal without the record); `remo-term busy N` exits 0 when busy. |
| `Terminal.env` | `REMO_INSTANCE`, `REMO_PROJECT`, `REMO_TERMINAL=<number>`; `TMUX` and `TMUX_PANE` unset (FR-005 to FR-007). |
| Cap | 32 per session; `remo-term new` exits 5 beyond it (FR-002). |

## Viewer

A tmux client on a grouped session.

| Field | Type / rule |
| --- | --- |
| `Viewer.session` | `v-<8 random hex>`, `new-session -t remo`; `destroy-unattached on` (R6). |
| `Viewer.mouse` | `on` unless `--mouse off` (FR-123). |
| `Viewer.status` | `on` for ssh viewers; `off` for `--bare` (reserved for spec 032's editor). |
| `Viewer.location` | Always where the server runs: inside the container, or on the host for a host session; never a host client on a container socket (FR-021, FR-022). |

## ToolFolder

| Field | Type / rule |
| --- | --- |
| `ToolFolder.release` | `<tmux version>-r<N>`, e.g. `3.8-r1`; matches `^[0-9]+\.[0-9]+[a-z]?-r[0-9]+$`. |
| `ToolFolder.host_build` | `.local/share/remo/tmux/<release>/{bin/tmux,terminfo/,licenses/}`; hosts remo configures only. |
| `ToolFolder.container_tools` | `.local/share/remo/container-tools/<release>/{tmux,terminfo/,tmux.conf,remo-term,VERSION}`; every host type. Mounted read-only at `/opt/remo` (parent folder), or streamed to `/tmp/remo-tools/<release>/` (R4). |
| `ToolFolder.sha256` | `ansible/roles/tmux/defaults/main.yml` `tmux_sha256["<release>"]["x86_64"|"aarch64"]`, 64 lowercase hex; both architectures required for every release in `tmux_releases`; unit-tested (FR-061). |
| `ToolFolder.removal` | A release folder is removed only when no `*.tmux` record on the host names a path inside it (FR-063). *(Amended 2026-12-06, slice 1 review:* this applies to `ToolFolder.host_build` only. `container_tools` folders are never removed automatically: a dev container's server records its tmux inside the container, where the host cannot see it, and a host-side server's key bindings run its release's `remo-term`.) |

## HostInfo (additive)

`.local/state/remo/host-info`, `key=value` lines (spec 030 format).

| Field | Rule |
| --- | --- |
| `HostInfo.multiplexer` | New. `tmux` once the host is switched; written as `zellij` never (a pending host keeps its old file, which has no key). Absent → `zellij`. `models/host_info.py` maps any other value to `zellij`. |

## RemoteCapability / sessions JSON (additive, protocol 1)

| Field | Rule |
| --- | --- |
| `RemoteCapability.tmux` | bool, default false. |
| `RemoteCapability.zellij` | Reported `false` by switched hosts. |
| `capabilities.operations` | Adds `terminals.count`, `terminals.list`. |
| `ProjectEntry.terminals` | `int` (≥ 0) or `null` when unknown (timeout 2 s, FR-073). A stopped container counts 0 without starting it. |
| `ProjectEntry.zellij_state` | `active` when `terminals ≥ 1`, else `absent`; `exited` and any new value are never produced (FR-091; older CLIs reject unknown values). When `terminals` is `null`, `active` (the safe direction for `remo resume`). |

## Settings and markers

| Marker | Meaning |
| --- | --- |
| `.config/remo/tmux-mouse-off` | Exists → viewers start with `--mouse off` (FR-123). |
| `.config/remo/tmux-status-on` | *(Added 2026-12-23, T070(c).)* Exists → viewers start with `--status on`: the project status shows in the status row. Off by default. |
| `<project>/.devcontainer-keep-running`, `.local/state/remo/keep-running` | Unchanged (stop rule). |
| `.cache/devcontainer-hashes/<name>`, `<project>/.devcontainer-rebuild` | Unchanged; a pending rebuild with terminals open is reported, not run (FR-044). |

## Migration state (Ansible facts)

| Fact | Rule |
| --- | --- |
| `remo_live_zellij_sessions` | List of live Zellij session names that match projects in the host's index. |
| `remo_switch_deferred` | `remo_live_zellij_sessions | length > 0`. When true, no host script, `host-info`, `.bashrc` block, Zellij file or binary changes. |
| Legacy Zellij files | `.config/zellij/config.kdl` and `.config/zellij/layouts/minimal.kdl` removed only when their SHA-256 equals a digest in `ansible/roles/user_setup/files/zellij-legacy.sha256`. |
