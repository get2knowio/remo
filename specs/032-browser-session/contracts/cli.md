# Contract: `remo ide` (slices 2 and 3)

Implements FR-001 to FR-007. Built in slice 2 (remote hosts) and slice 3
(local hosts, `--door tcp:PORT`, no forward). Additions over the first
design: `--yes/-y` answers the one confirmation (enable, recreate, upgrade;
end of input declines); `--stop` and `--logout` never start a stopped
instance; there is no `--json` (foreground command).

    remo ide [HOST] [-p PROJECT] [--workspace FILE | --folder]
             [--no-open | --print-link | --browser NAME] [--port N]
    remo ide HOST --stop
    remo ide HOST --logout

- HOST and PROJECT resolve as for `remo shell` (registry, `remo projects`),
  with the same pre-connect steps (host trust, SSM proxy, start on demand).
- One host call, `remo-host ide open --project NAME --json`
  ([remo-host-protocol.md](remo-host-protocol.md)), then the forward
  `ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:<port>:<door socket>`
  built by `build_ssh_base_cmd` (research R12).
- The browser is opened on `http://<label>.<host id>.localhost:<port>/_remo/login?s=<secret>`;
  the terminal shows the address without the login path. The secret is
  never printed, logged or written to disk (FR-012). `--no-open` mints
  nothing.
- *(Added 2026-12-22.)* The host opens the project's only `*.code-workspace`
  file at its root (as the editor sees it); with several it opens the folder
  and `remo ide` names them on stderr. `--workspace FILE` (relative to the
  project root, inside it, ending `.code-workspace`; refused with exit 2
  before anything connects otherwise) picks one; `--folder` (alias
  `--no-workspace`) forces the folder; together they are a usage error. Both
  need a host that advertises `ide.workspace`, else the upgrade command is
  named. The printed address carries `/?workspace=<path>` or `/?folder=<path>`
  when one is chosen; the login link's path is unchanged and the door
  redirects to that address after login.
- *(Added 2026-12-22.)* `--browser NAME` (envvar `REMO_BROWSER`, the flag
  wins) opens the login link in that browser: macOS `open -a NAME` then
  `osascript` on stdin; elsewhere `webbrowser.get(NAME)`. An unknown browser
  is a `PreconditionError` naming what was tried, with no fallback to the
  default browser. `--print-link` prints the link on stdout after the address
  and one warning line on stderr; it excludes `--no-open` and `--browser`
  (usage error, exit 2); `REMO_BROWSER` is ignored when `--print-link` or
  `--no-open` is given. `--stop` and `--logout` accept none of these options.
- The command stays in the foreground until Ctrl-C, which closes the
  forward only (FR-005).
- `--stop` runs `remo-host ide stop`; `--logout` runs `remo-host ide logout`.
- Errors (all from `core/errors.py`, one exit boundary): no marker
  (`PreconditionError`, naming `touch <dir>/.remo-ide`); reference CLI
  runtime (`PreconditionError`, naming `--devcontainer-runtime deacon`);
  forward refused (`OperationFailedError`, naming
  `AllowStreamLocalForwarding`); `ide` capability missing
  (`PreconditionError`, naming `remo <provider> configure`); no local
  browser (prints the address, exit 0).
