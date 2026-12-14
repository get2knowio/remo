# Upgrading from Zellij to tmux

Spec 033 replaces Zellij with tmux for project sessions and lets a session
hold several terminals. The detach key changes with the switch.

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

Before switching, back up the host and Remo configuration and retain the
installer or package for the version you use. To go back, save work and end
every tmux terminal (`Ctrl ]` then `x`, or `exit` in the shell). Reinstall the
old CLI, restore its saved registry if needed, and run that version's host
upgrade or configure command. Check that Zellij sessions attach and project
data is present.

For 4.4.2, use a retained copy of the verified legacy package. The current
GitHub Releases installer cannot fetch 4.4.2 because that release has no
manifest or wheels. [Owner rollback check](../specs/033-tmux-terminals/quickstart.md#b2-combined-candidate-on-a-real-host-before-merging-slice-1)

## Compatibility

- **Older command lines** keep working against a switched host: `remo-host`
  protocol 1 is unchanged and only adds fields. The `zellij_state` field keeps its
  name and its `active`/`absent` values (`active` means the project has at least
  one terminal), so older clients and the frozen web console are unaffected.
- **For maintainers:** the squash commit carries `BREAKING CHANGE:` linking this
  page so release-please puts it in `CHANGELOG.md`.
