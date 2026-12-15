# Contract: the `ide` role (pinned artifacts)

Implements FR-060, FR-061 and FR-047's offline package. Files:
`ansible/roles/ide/{defaults/main.yml,tasks/*.yml,templates/Caddyfile.j2,files/*}`.
Paths: [data-model.md](../data-model.md#installed-artifacts-ansiblerolesides).

Slice 1 ships the role **without including it in any play**: its pins are
placeholders until task T040 fills them, and
`tests/unit/test_ide_pins.py` fails while any play or role includes `ide`
and a placeholder remains.

## Variables (defaults)

| Variable | Default | Meaning |
| --- | --- | --- |
| `ide_code_server_version` | `4.150.0` | the editor version installed and used |
| `ide_caddy_version` | `2.11.9` | the proxy version installed and used |
| `ide_digest_placeholder` | `IDE-DIGEST-NOT-SET-SEE-TASKS-T040` | not a digest; refused |
| `ide_sha256` | `{code-server: {VERSION: {x86_64, aarch64}}, caddy: {…}}` | the committed SHA-256 of each release asset |
| `ide_code_server_download_base` | `https://github.com/coder/code-server/releases/download` | asset `<base>/v<v>/code-server-<v>-linux-<amd64\|arm64>.tar.gz` |
| `ide_caddy_download_base` | `https://github.com/caddyserver/caddy/releases/download` | asset `<base>/v<v>/caddy_<v>_linux_<amd64\|arm64>.tar.gz` |
| `ide_home` | as `tmux_home` | the remo user's home |
| `ide_root` | `<ide_home>/.local/share/remo/ide` | where everything is installed, owned by `remo_user` (owner omitted on a local install) |

## Behaviour

1. Work out the architecture (`x86_64` or `aarch64`; anything else fails,
   naming it).
2. Refuse, before any download, a version without both digests: each must be
   64 lowercase hex digits. The message names the artifact, the version and
   T040.
3. For each artifact whose `<version>-<arch>/VERSION` is missing: download
   into a fresh scratch folder with `get_url` `checksum: sha256:<pin>`
   (a mismatch fails with both digests), unpack into
   `<version>-<arch>.partial`, write `VERSION`, then rename to
   `<version>-<arch>`. The scratch folder is removed on success and on
   failure. An existing `<version>-<arch>` folder is never touched (FR-061).
4. Install the helper (`door/remo_ide_door.py`, 0755), the extension's
   sources (`extension/src/`) and `extension/pack_vsix.py`, and pack
   `extension/remo-terminals.vsix` on the host only when a source changed or
   no package exists. A changed source removes the old package before the
   pack, so a run interrupted in between packs again next time.
5. Write `CURRENT` (`<code-server version> <caddy version>`).

A second run with nothing changed reports no change. Every registered
variable is read with `| default()` (principle V).

## Not in this role

Starting anything, the Caddyfile instance, the per-project folders, the
launcher, pruning old versions (no running editor can be detected from the
role without slice 2's records): slice 2.
