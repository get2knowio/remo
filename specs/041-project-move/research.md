# Research: Move a Project Between Hosts

Grounded in `main` @ `2609694` (2026-12-17). File anchors were read, not recalled.

## R1 — How the bytes travel

- **Decision**: one `tar` stream. The initiating machine starts
  `<source prefix> remo-host move pack …` and `<dest prefix> remo-host move receive …`
  and joins stdout to stdin. The prefix is `get_host_access(host).command_prefix(host, batch=True)`
  (`core/host_access.py`): `ssh -o BatchMode=yes …` for remote hosts,
  `bash -c 'eval "$*"' remo-local` for this machine. Remote → remote therefore
  streams through the initiating machine.
- **Rationale**: identical code for all three directions; hosts never need SSH
  access to each other (no new trust between hosts, no agent forwarding); works for
  the local host, which `remo cp`/rsync cannot address (`cli/cp.py` refuses it).
- **Alternatives**: rsync (needs one end local, cannot do remote → remote without
  host-to-host SSH; resumable, but the move restarts an interrupted copy anyway);
  host-to-host `ssh` from source to destination (needs keys between hosts — a trust
  change; deferred to a follow-up issue with the trade-off recorded); `remo cp`
  (no `.git`-aware listing, refuses local).

## R2 — What is copied

- **Decision**: host-side `remo_move_file_list` produces a NUL-separated list
  relative to the checkout. Git checkout without `--include-ignored`:
  `git ls-files -z --cached --others --exclude-standard` (existing paths only;
  a listed directory — a submodule — is expanded with `find`) plus everything under
  `.git` (`find .git`). Otherwise (not a Git checkout, or `--include-ignored`):
  `find . -mindepth 1` (files, symlinks, directories). `tar --no-recursion --null -T`
  packs exactly the list. The dev container is not copied (it is rebuilt by the
  session shell on first start); volumes/images are not copied.
- **Rationale**: the user keeps everything they would lose by re-cloning
  (uncommitted, untracked, branches, stashes, hooks, config) and skips rebuildable
  outputs by default.

## R3 — Verification

- **Decision**: `move manifest` prints `{files, bytes, digest, git}`. `digest` is
  SHA-256 over `type NUL path NUL x-bit NUL content-hash-or-link-target NUL` for every
  file and symlink in C-sorted path order (directories excluded — they are implied).
  Content hashes are computed in batches with `xargs -0 sha256sum` (or
  `shasum -a 256`), never one process per file. The destination's manifest uses
  `--all` (every file in the staging tree). `git` is `{head, refs_digest,
  status_digest}` (`for-each-ref`, `rev-parse HEAD`, `status --porcelain=v1 -z
  --untracked-files=all` with `GIT_OPTIONAL_LOCKS=0`) or `null`. Both must match.
- **Amended 2026-12-22 (#369)**: paths and link targets enter the digest in their
  compared form (NFC for each valid-UTF-8 component, bytes otherwise) and records are
  ordered by it, because a Mac's tar writes extracted names in NFD. See the contract's
  "Compared names".
- **Rationale**: the content digest proves every byte, mode and link arrived; the Git
  summary is an independent, human-meaningful check that branches, stash and working
  state are the same.
- **Alternatives**: file count + size only (misses corruption); Git summary only
  (misses untracked files and hooks).

## R4 — Interruption and reruns

- **Decision**: no workstation journal. State lives on the hosts: staging folders
  `.remo-move.<NAME>.<ID>` beside the destination; incoming-move record
  `~/.local/state/remo/moves/<NAME>` (`id TAB from TAB include_ignored TAB epoch`) on
  the destination; backup record in `~/.local/state/remo/backups.tsv` on the source.
  `core/project_move.decide_stage()` maps the two hosts' `move state` answers to:
  `fresh` (source has it, destination doesn't — discard stale staging, start over),
  `finish-retire` (both have it and the destination has an incoming record — verify
  content equality, then retire), `already-moved` (source lacks it, destination has it
  with an incoming record), `collision` (destination has it without a record), or
  `not-found`.
- **Rationale**: a rerun from any machine (FR-015) sees the same state; identity is
  established by content equality, not by host names (which differ per workstation
  registry).
- **Interruption handling in-process**: every step is wrapped; on failure or Ctrl-C
  before install the runner discards the staging copy (best effort) and raises
  `MoveInterruptedError` naming the stage, what is where, and the next step.

## R5 — Stopping the source

- **Decision**: `move stop` ends host-side terminals (`remo_end_host_terminals`) and
  `docker stop`s containers labelled `devcontainer.local_folder=<dir>` — the label the
  runtimes set and `projects delete` already uses. `--if-idle` refuses (exit 3) when
  terminals or a running container exist. Containers are stopped, not removed.
  A running detached job (`jobs list --project`) blocks the move at preflight.
- **Rationale**: matches spec 033's model (terminals live in remo's tmux, inside the
  container for a dev-container project); jobs are user work and are never killed
  implicitly.

## R6 — Retirement re-check

- **Decision**: `move retire --expect-digest D [--include-ignored]` recomputes the
  source manifest and refuses (exit 3, nothing changed) when it differs or the project
  is live; then renames the checkout to `<parent>/.remo-backup.<NAME>.<ID>` (same
  filesystem, atomic) or deletes it (`--delete`).
- **Rationale**: guarantees the retired source equals the verified copy even if
  someone touched the source after the copy.

## R7 — Free space and size

- **Decision**: source estimate = `du -sk` over the file list (batched with xargs);
  destination free = `df -Pk` of the nearest existing ancestor of the destination's
  parent. Refuse when `free < estimate * 1.1`; show both.

## R8 — Workspace approval

- **Decision**: approvals are not copied. Retirement removes the source path's exact
  line from remo's own `reference-trusted-workspaces` file (canonical path computed
  before the rename) and reports it; Deacon's own trust store is not edited (it is
  Deacon's file) — the docs tell the user how to revoke it. Whether remo should edit
  Deacon's store is an owner decision (OPEN, see tasks.md "Owner decisions").

## R9 — Command surface

- **Decision**: `remo projects move NAME --to HOST [--from HOST] [--path PATH]
  [--include-ignored] [--delete-source] [--yes] [--json]`;
  `remo projects backups list HOST [--json]`; `remo projects backups remove HOST ID
  [--yes]`. `--from` auto-detection asks every registered host except the
  destination with the inventory's read-only probe (`core/inventory.collect_inventory`,
  bounded, concurrent, `write_cache=False`).
- **Rationale**: joins the existing `projects` group (spec 030); no singular/plural
  twin groups.

## R10 — JSON and prompts

- **Decision**: `json_command` boundary; progress on stderr (`print_hint`-style
  writer); in JSON mode a needed confirmation without `--yes` raises
  `UserAbortedError` naming `--yes` (no prompt — `input()` would write to stdout).

## R11 — Protocol

- **Decision**: protocol stays 1. New operations in `capabilities.operations`:
  `move.state`, `move.stop`, `move.pack`, `move.manifest`, `move.receive`,
  `move.install`, `move.discard`, `move.retire`, `backups.list`, `backups.delete`.
  Preflight requires every `move.*` operation on both hosts; otherwise it refuses
  with `upgrade_command_for(host)`.
