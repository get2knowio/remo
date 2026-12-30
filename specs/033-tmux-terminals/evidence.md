# Evidence: tmux terminals (spec 033)

What has been checked by hand, outside CI, for the tmux terminals. CI covers
these behaviours with unit tests (`tests/unit/test_remo_term.py` and
`tests/unit/test_session_shell_terminals.py`); this file records runs on a
real host.

## Owner checks run

- **An open session picks up a changed tmux config on reopen (#416, fixed by
  #417), local host on macOS, 5.0.0rc14, 2026-12-30.** remo's tools were
  mounted at `/opt/remo`, and the server and the client binary were both tmux
  3.8. One project session was open with one terminal. The check read
  `@remo_conf` on that session's socket each time, through `docker exec`
  inside the project's container:
  - before: `dccd91dc`;
  - reopened with the file unchanged (control): `dccd91dc`;
  - a comment appended to the installed `tmux.conf`, then reopened:
    `835596bf`, the first eight characters of the new file's SHA-256;
  - after `remo local setup` restored the file, reopened: `dccd91dc`.

  The tmux server, window, pane and shell process stayed the same throughout,
  and the attached viewer kept its size. No `remo-term:` note was printed on
  any reopen. This is one run with one terminal. It does not cover a session
  with several terminals, a tmux version mismatch between server and binary
  (which skips the reload with a note), or tools streamed into
  `/tmp/remo-tools` instead of mounted.

## Not run

- A remote host (EC2, Hetzner, incus or Proxmox) with an open session across
  an upgrade.
- The version-mismatch path on a real host.
