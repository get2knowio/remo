# Upgrading to remo 6.0.0

6.0.0 replaces Zellij with tmux everywhere remo keeps a project's session, and
lets a session hold several terminals (spec 033). It is a breaking release for
anyone with muscle memory in the old keys.

## What changes for you

- **Detach is now `Ctrl ]` then `d`.** It used to be `Ctrl d`. `Ctrl ]` is the
  only key remo reserves; press it twice to send a real `Ctrl ]` to your program.
- **`Ctrl d` now reaches your program.** At a shell prompt it ends that
  terminal (as in any terminal). If you pressed it out of habit to return to the
  project menu, use `Ctrl ]` then `d` instead.
- **A status row shows the detach key.** One row at the bottom reads
  `detach: Ctrl-] d`; with two or more terminals it also shows them as tabs.
  Clicking the hint detaches and clicking a tab shows that terminal (mouse support
  is on by default; see the README for what it means for text selection and how to
  turn it off).
- **Several terminals per project.** `Ctrl ]` then `c` opens another; they keep
  running when you detach. The full key list is in the
  [README](../README.md#persistent-sessions-and-several-terminals).
- **The container is no longer stopped while a terminal exists.** The stop rule
  of [#297](https://github.com/get2knowio/remo/issues/297) gained one condition:
  no terminal is open in it.
- **Terminals live inside the dev container** for a project with one (host
  scripts reach them only through `remo-term`), and on the host otherwise.
  remo downloads its own pinned, digest-checked static tmux; your own tmux and
  `~/.tmux.conf` are never read or changed.

## The switch is deferred while Zellij sessions are live

Upgrading a host (`remo <type> upgrade NAME`, `remo configure NAME`, or
`remo local setup`) runs a probe first. If a Zellij session named after one of
the host's projects is still live, **nothing about sessions changes**: the host
scripts, `host-info`, `.bashrc` and Zellij stay as they are, everything unrelated
is still configured, and the run prints `WARNING switch to tmux DEFERRED` with the
exact command for each session:

```bash
zellij kill-session NAME      # after saving your work; or exit in each pane
```

Then re-run the same upgrade command. Until then `remo shell` says once that the
host's switch is pending and connects as before. Your own Zellij sessions that are
not remo projects never block the switch. After the switch the Zellij binary stays
installed, unused (remo says how to remove it), and remo deletes only the Zellij
files it wrote itself, and only if you have not edited them.

`--only zellij` / `--skip zellij` are refused with a message naming `tmux`.

## Downgrading

Going back to a 5.x remo on a switched host is not automatic. End every
terminal first (`Ctrl ]` then `x` in each, or `exit` in its shell: detaching
ends nothing), then run the 5.x version's own host upgrade
(`remo <type> upgrade NAME`, `remo configure NAME` or `remo local setup`). 5.x
does not know tmux terminals and would leave them running unseen.

## Compatibility

- **Older command lines** keep working against a switched host: `remo-host`
  protocol 1 is unchanged and only adds fields. The `zellij_state` field keeps its
  name and its `active`/`absent` values (`active` means the project has at least
  one terminal), so older clients and the frozen web console are unaffected.
- **For maintainers:** the squash commit carries `BREAKING CHANGE:` linking this
  page so release-please puts it in `CHANGELOG.md`.
