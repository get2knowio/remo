# Moving a project between hosts

`remo projects move` moves a project from the host it lives on to another
registered host, keeping everything you would lose by cloning it again:
uncommitted changes, untracked files, local branches, stashes, hooks and the
repository's own settings. The project keeps its name, so `remo shell HOST -p
NAME` and `remo resume` find it on its new host.

```bash
remo projects move app --to box          # this machine → a server
remo projects move app --to local        # a server → this machine
remo projects move app --to other-box    # server → server
remo projects move app --from box --to other-box --yes --json   # scripted
```

`--from` defaults to the one other registered host that lists the project. If
more than one does, or none, the command says which hosts hold it (and which
did not answer) and asks for `--from`.

| Option | |
|---|---|
| `--to HOST` | the destination, resolved like `remo shell HOST` (`local` included) |
| `--from HOST` | the source, when it cannot be found automatically |
| `--path PATH` | the folder on the destination; default: its projects folder (`~/projects` when it has none). Quote a `~/` path so the destination expands it |
| `--include-ignored` | also copy files Git ignores (build outputs, `node_modules`, …) |
| `--delete-source` | delete the source checkout after verification instead of keeping a backup (asks first). Files Git ignores are not copied without `--include-ignored`, so they are deleted with it: `.env` files and local data included |
| `--yes` | confirm stopping an open project and `--delete-source` without a prompt |
| `--json` | one JSON document on stdout ([automation.md](automation.md)) |

Both hosts need host tools that know how to move projects. A host whose tools
are older is refused with the command that updates it (`remo local setup` for
this machine, `remo configure NAME` or `remo TYPE upgrade NAME` for a server).

## What moves, and what is rebuilt

| Moves | Stays behind |
|---|---|
| the working tree, as it is on disk, committed or not | files Git ignores, unless `--include-ignored` |
| untracked files | the dev container itself: it is **rebuilt** on the destination the first time the project starts there (hosts may differ in architecture) |
| the whole `.git` folder: branches, tags, stashes, hooks, config | named container volumes and images — they are never copied |
| submodule folders, whole | workspace approvals (see below) |

A folder that is not a Git checkout is copied whole. A linked Git worktree (or
a submodule checkout whose repository lives elsewhere) is refused: its
repository would not travel with it.

## The safety order

1. **Check both hosts first.** The project exists on the source and its folder
   is there; both hosts answer and have current tools; the destination has no
   project of that name and nothing at the destination folder; it has room for
   the copy plus 10% (both numbers are shown); and, for a project with a dev
   container, its container engine answers and its dev container runtime is
   installed. Any failed check stops the move before anything changes, with the
   fix named.
2. **Stop the project on the source.** If it is open — terminals, or a running
   dev container — you are told and asked first (`--yes` confirms). A project is
   never stopped without that; if it was opened after the check, the stop is
   refused instead. A running detached job blocks the move: wait for it, or
   `remo jobs cancel HOST ID`. Containers are stopped, not removed.
3. **Copy into a hidden staging folder** beside the destination folder. The
   copy streams from the source through the machine you run the command on to
   the destination; the two hosts never connect to each other.
4. **Verify.** Every copied file's contents, executable bit and symlink target
   are compared between the two copies, and for a Git checkout so are every
   branch, tag and stash, the checked-out commit and the working-tree status.
   Any difference discards the staging copy and leaves the source as it was.
   Verification runs no command the repository's own configuration names (see
   [Verification runs nothing from the repository](#verification-runs-nothing-from-the-repository)).
5. **Put the copy in place** and add it to the destination's project list.
6. **Retire the source** — only now, and only after checking once more that it
   is not open and still matches the verified copy. Its checkout is renamed to a
   hidden, dated backup beside where it was, and the project leaves the source's
   list. With `--delete-source` the checkout is deleted instead (it is moved
   aside first, so it is never half there).
7. **Point resume at the new host.** This machine's tab records that pointed at
   the project on the source now point at the destination, and the source's own
   records for it are cleared. Tabs remembered by *another* workstation still
   name the source; `remo resume` there opens the source's project menu.

When it finishes, the command prints where the backup is and how to open the
project: `remo shell HOST -p NAME`. The first start there builds the dev
container.

## Backups

```bash
remo projects backups list HOST            # ID, project, where it went, when, folder
remo projects backups remove HOST ID       # asks first; --yes to skip the question
```

A backup is never removed on its own. To use one again, add its folder back
under a name of your choice: `remo projects add HOST PATH --name NAME`.

The browser editor (`remo ide`) keeps per-project data on the host — its
settings, extensions and open-editor state — outside the checkout. When the
source copy is retired, that data is removed from the source and any editor
still running for the project is stopped, exactly as `remo projects delete`
does. The backup is the checkout as it was, so a project you had enabled for
the editor keeps its `.remo-ide` marker: a restored backup is still enabled
and starts with fresh editor data.

## When a move stops part-way

A move that fails or is interrupted says which stage it reached, what is on
which host, and what to do. In every case the project is complete on at least
one host:

| Stopped | Where the project is | Next |
|---|---|---|
| before or while stopping | unchanged on the source | fix the problem, run the same command again |
| during the copy or verification | complete on the source (stopped); the partial copy is removed | run the same command again |
| after it was put in place, before the source was retired | on **both** hosts | run the same command again: it checks the two copies are identical, then retires the source. If they differ, nothing is retired and you choose which to keep |
| after the source was retired | on the destination | run the same command again to update this machine's tab records |

Running the same move again after it completed reports that it already
happened and changes nothing. The record of a move lives on the hosts, so the
rerun works from any machine that can reach both.

## Workspace approval

Approvals for Dev Container host hooks ([workspace-trust.md](workspace-trust.md))
belong to a host and a path, so they do not travel with a move: review and
approve the project on the destination before a start that needs a host hook.
When the checkout leaves its path on the source, the move removes that path's
line from remo's reference-runtime approval file there, so a different checkout
later placed at the same path does not inherit it. Deacon keeps its own
approvals; revoke the old path there by hand if you approved it
(see [workspace-trust.md](workspace-trust.md#deacon)).

## Verification runs nothing from the repository

The copy is listed and verified with Git on both hosts, and on the destination
that happens before you have approved the project there. A repository's
configuration can make Git run commands — a `core.fsmonitor` hook, a filter's
`clean`/`smudge`/`process` command, a hook, a pager, an `ssh` command — so every
Git command a move runs switches those off: each filter named in any Git
configuration gets no command, `core.fsmonitor` is off, hooks are read from
`/dev/null`, no pager or external diff runs, no transport is allowed, Git is
pointed at the project's own `.git` (no search upward into a parent folder), and
nothing is written into the repository. Both hosts compute what they compare the
same way, so the copies still match.

Because filters do not run, the working-tree status is computed from what is on
disk: both hosts re-read every tracked file once (the status does not trust the
stat cache in the index, which a copy cannot match), and a filtered file, such as
a Git LFS file, may count as modified on both — identically, so the move
verifies. Submodules are compared by their checked-out commit; their files are
compared with everything else. A filter whose name contains `=` cannot be
switched off this way, so a project with one is refused with its name (rename
the filter in the Git configuration to move it).

**Git LFS.** The move does not need `git-lfs` on either host: the files and the
`.git/lfs` store are copied as they are. When the project uses Git LFS and the
destination has no `git-lfs`, the move warns: Git there will show the LFS files
as modified until you install `git-lfs` and run `git lfs install`.

## Limits

- Named container volumes and images are not copied. Anything kept only inside
  the old container (outside the project folder) stays on the source.
- A running session or container is not migrated live: the project is stopped,
  copied and started fresh on the destination.
- A project kept on two hosts at once is not synchronized; moving is one-way.
- Remote → remote copies pass through the machine running the command, so its
  network carries the data twice.
- Copying the same project again restarts from the beginning; an interrupted
  copy is not resumed part-way.
- Extended attributes (macOS `com.apple.*`, Linux `user.*`) are not copied; file
  contents, executable bits and symlinks are.
- File names are compared in one Unicode form (NFC), so an accented name that a
  Mac's `tar` writes decomposed (NFD) still counts as the same file. A name that is
  not valid UTF-8 (possible only on Linux) is compared byte for byte. Comparing a
  non-ASCII name needs Perl's `Unicode::Normalize` or `python3` on the host (a Mac
  has Perl; a configured Linux host has `python3`); without either the move is
  refused, never verified differently. Host tools from before this rule compare
  names byte for byte; when one host has them and the copies differ, the move
  names that host and how to upgrade it.
- A project holding two names that differ only in their Unicode form (`café` typed
  two ways, possible on Linux) is refused before anything is stopped; rename one of
  them first.
- A host whose filesystem ignores case (a Mac's default) cannot hold two names that
  differ only in case, such as `Readme.md` and `README.md`. Moving such a project
  there fails verification ("the copy has N files, the source M"), nothing is
  retired, and the source stays as it was; rename one of the files first.
- `--path` names a folder on the destination. Quote a `~` (`--path '~/code/app'`)
  so the destination's home folder is meant: unquoted, your shell replaces it with
  this machine's home folder first, and remo warns when a path looks like that.
- The browser editor's per-project data stays behind (and is removed from the
  source). In a Git checkout its `.remo-ide` marker is a file Git ignores, so
  without `--include-ignored` the project arrives not enabled for the editor;
  `remo ide` asks to enable it again on the destination.
