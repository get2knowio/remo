# Contract: CLI surface changes

## Slice 1

| Command | Change |
| --- | --- |
| `remo shell [HOST] -p P` | Attaches to the project's most recently shown terminal through tmux; creates terminal 1 when none exists (FR-070). Argv to the host unchanged (`project-launch --project P`). |
| `remo shell [HOST] -p P --exec CMD` | Runs CMD in a new terminal of the session, shows it, exits with CMD's status; existing terminals untouched (FR-072). Argv unchanged (`--exec <quoted>`); behaviour changes host-side. |
| `remo shell … --detach --exec CMD` | Unchanged. |
| `remo shell` to a pending host | One-line notice, connects as before (FR-082; [remo-host-protocol.md](remo-host-protocol.md)). |
| `remo <type> upgrade`, `remo configure`, `remo <type> create` `--only/--skip` | Tool name `tmux` replaces `zellij`; `--only zellij` / `--skip zellij` → `click.BadParameter`: "remo no longer uses Zellij; the session tool is now `tmux` (use --only tmux)" (FR-083). |
| `remo local check` / `setup` | Detects tmux ≥ 3.4 (not Zellij) with the install hint; setup downloads the container tools (FR-062, FR-065); refuses when host tmux is missing or < 3.4. |
| Project menu (host) | Uses `remo-term view`; the live mark (⚡) means "has terminals"; detaching returns to the menu (FR-075); delete/rebuild end terminals (FR-092). |
| Nested use | `project-launch`/`project-menu` refuse a project from inside one of its own terminals: "You are already in a terminal of P (terminal N)." (FR-007). |

## Slice 2 (follow-up)

| Command | Change |
| --- | --- |
| `remo shell [HOST] -p P --new` | New terminal, shown; refused without `-p` or with `--exec`/`--detach`, and on a pending or older host with the upgrade command (FR-071, US6.6). Host argv: `project-launch --project P --new`. |
| `remo shell [HOST] -p P --terminal N\|NAME` | Show that terminal or fail listing existing ones without starting a container, rebuilding it or recording an attach. Same prerequisites as `--new` (FR-071, US6.3, US6.6). Host argv: `--terminal <quoted>`. |
| `remo projects list HOST` | Adds a `TERMINALS` column (`?` when unknown) (FR-073). |
| Project menu | Shows the count in place of ⚡ (FR-073); delete confirmation names the count (FR-092). |

Every failure raises the `core/errors.py` taxonomy; `provider_command` maps
the exit code (Principle III).
