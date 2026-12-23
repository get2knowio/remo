# Contract: `remo-host move …` and `remo-host backups …` (protocol v1, additive)

All verbs except `move pack` and `move receive`'s input print exactly one JSON object
with `protocol_version` on stdout; diagnostics on stderr. Exit codes as every other
verb: 0 ok, 2 usage, 3 rejected (bad name/id, not found, refused by a safety check),
4 unsupported, 5 failure. NAME follows `validate_project_name`; ID follows the move-id
shape `^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$`.

Advertised in `capabilities.operations`: `move.state`, `move.stop`, `move.pack`,
`move.manifest`, `move.receive`, `move.install`, `move.discard`, `move.retire`,
`backups.list`, `backups.delete`.

| Verb | Mutates | Result |
|---|---|---|
| `move state --name NAME [--path DEST] [--include-ignored] [--estimate] --json` | no | the `HostMoveState` fields (data-model.md) |
| `move stop --project NAME [--if-idle] --json` | ends terminals, stops containers | `{stopped: true, containers: [ids]}`; `--if-idle` + live → exit 3 |
| `move pack --project NAME [--include-ignored]` | no | a tar stream on stdout (no JSON) |
| `move manifest (--project NAME [--include-ignored] \| --staging ID --name NAME [--path DEST]) --json` | no | `{files, bytes, digest, git, names: "nfc"}`; `--project` hashes what a move of NAME copies (the source, or the installed copy on a rerun, with the incoming record's `--include-ignored`); `--staging` hashes every file in the staging tree. Paths and link targets are hashed in their compared form (below). Refuses (5) when Git cannot read a folder of a checkout, rather than leave its files out of both the copy and the manifest; refuses (3) when two names differ only in their Unicode form, or when a non-ASCII name needs a normaliser the host lacks |
| `move receive --name NAME --move-id ID [--path DEST] --json` | creates/replaces `<parent>/.remo-move.<NAME>.<ID>` from stdin | `{staging}`; refuses (3) when DEST exists; a failed extraction removes the staging folder (5) |
| `move discard --name NAME [--move-id ID] [--path DEST] --json` | removes staging folders for NAME (one ID, or all) | `{discarded: [ids]}` |
| `move install --name NAME --move-id ID --from LABEL [--include-ignored] [--path DEST] --json` | renames staging → DEST, registers NAME, writes the incoming record | `{name, path, already: bool}`; DEST/NAME taken by something else → 3; already installed by this ID → `already: true` |
| `move retire --project NAME --move-id ID --to LABEL --expect-digest D [--include-ignored] [--delete] --json` | renames the checkout in one step to `<parent>/.remo-backup.NAME.ID` (with `--delete`: to `<parent>/.remo-delete.NAME.ID`, deleted after the cleanup), records the backup, drops the index record, clears tab records and the incoming record for NAME, forgets NAME's browser-editor data (`remo-ide forget`, best effort, skipped while NAME names another project; the `.remo-ide` marker stays in the backup), revokes the reference-runtime approval line | `{retired: true, backup: path \| null, already: bool, trust_revoked: bool}`; live or digest mismatch → 3 with nothing changed; NAME already retired by this ID (its marker, or — after a kill between the rename and the marker — this move's own `.remo-backup`/`.remo-delete` folder beside a missing checkout) → `already: true`, finishing any cleanup the earlier run did not reach (index, tab and incoming records, an unrecorded backup, the editor data, the approval line, a `.remo-delete` folder); a checkout back at the old path after this ID retired it → 3, nothing changed; a `.remo-delete` folder that cannot be removed → 5 naming it |
| `backups list --json` | no | `{backups: [{id, project, path, moved_to, created_at, status ("ok"\|"missing")}]}` |
| `backups delete --id ID --json` | removes the backup folder and its record | `{deleted: ID}`; unknown id → 3; a recorded path whose basename is not `.remo-backup.<project>.<ID>` → 3 (never deleted) |

**Compared names (amended 2026-12-22, #369).** Each path and symlink target is
compared component by component: a component that is valid UTF-8 (well-formed: no
overlong forms, surrogates or code points past U+10FFFF) in Unicode NFC, any other
component byte for byte; records are ordered by that form (then by the bytes on disk).
ASCII is unchanged by NFC, so an ASCII tree needs no normaliser and hashes as before.
A non-ASCII name is normalised by Perl's `Unicode::Normalize`, else `python3`'s
`unicodedata` (tested to agree); a host with neither refuses (3) rather than hash
the name differently. `move state --estimate` applies the same check to the list it
estimates, so a tree with two names of one form (an NFC and an NFD spelling) is
refused (3) before anything is stopped. `"names": "nfc"` is additive: a manifest
without it came from host tools that compare names byte for byte, which agree with
this rule on every tree whose names are already NFC. The Git working-tree status is
read with `core.precomposeUnicode=true` so git on a Mac reports an NFD name tar wrote
as the NFC name its index holds (other platforms ignore the setting).

**No repository-configured commands (amended 2026-12-23, #368).** Every git command
of the move verbs (the file list, `HEAD`, refs, status) runs through
`remo_move_git` in `remo-lib.sh`: each filter named in any configuration scope gets
empty `clean`/`smudge`/`process` and `required=false`; `core.fsmonitor=`,
`core.hooksPath=/dev/null`, `core.pager=cat`, `core.splitIndex=false`,
`core.untrackedCache=false`, `protocol.allow=never`; `GIT_DIR=.git`,
`GIT_WORK_TREE=.`, `GIT_OPTIONAL_LOCKS=0`, no pager, no external diff, no terminal
prompt. A filter name containing `=` exits 5 with the name on stderr. The status
digest is `git status --porcelain=v1 -z --untracked-files=all
--ignore-submodules=dirty` against a scratch index (outside the repository) built
from `ls-files -s -z` with no stat data, so both ends hash every tracked file.
`move state` adds `"lfs"` (the project uses Git LFS, from `.gitattributes`,
`.git/info/attributes` or `.git/lfs`) and `"git_lfs"` (`git-lfs` is on `PATH`);
both are additive.

Environment overrides for tests (never set in production): `REMO_HOST_TABS_DIR`,
`REMO_HOST_JOBS_DIR` (existing); `REMO_PROJECT_INDEX` (existing).
