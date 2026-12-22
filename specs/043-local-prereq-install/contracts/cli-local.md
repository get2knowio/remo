# Contract: `remo local check` / `remo local setup` install offer (spec 043)

Amends `specs/029-local-host/contracts/cli-local.md` (step 1 of setup; `check` "Read-only").

## Synopsis

```text
remo local check [--yes] [--json]
remo local setup [--name N] [--projects-dir DIR] [--yes] [--allow-ssh-resume/--no-allow-ssh-resume] [-v] [--json]
```

`--yes`: install the offered prerequisites without asking (and, on setup, apply the ssh-resume
opt-in without asking, as before). `--json`: one document on stdout, never prompts.
`setup --json -v` → usage error (exit 2).

## Text output when something can be installed

```text
TOOL                         STATUS   DETAIL / INSTALL
bash >= 4                    present  /opt/homebrew/bin/bash (5.2.37)
fzf                          missing  brew install fzf
caddy >= 2.11 (optional)     missing  brew install caddy
...
remo can install fzf, caddy >= 2.11 with Homebrew:
    brew install fzf caddy
Install by hand: container engine (Docker Desktop, OrbStack or Colima)
Install these now? [y/N]
```

The "Install by hand" line appears only when an advice-only row is also missing.

A tool Homebrew installed that is present but too old (tmux < 3.4, caddy < 2.11) is offered as
`brew upgrade NAME` on its own line (`remo can upgrade … with Homebrew (installed but too old):`)
after the install command, under the same single question; the commands run in turn and the
first failure stops the rest (T022). The JSON `install.command` is the first command, or the one
that failed; each row's `install_command` names its own.

- Without a terminal: the prompt line is replaced by (stderr)
  `No terminal to ask on: nothing was installed. Run the command above yourself, or re-run with --yes.`
- Declined: `Nothing was installed.` (stderr).
- After a successful install: `Checking again...` and, for `check`, the table again.

## Exit statuses

| Situation | check | setup |
|---|---|---|
| every required tool present at the end | 0 | continues |
| required missing, nobody asked / nothing offerable | 1 | 1 (`PreconditionError`, unchanged text) |
| required missing after a decline | 1 | 3 (`UserAbortedError`) |
| install command failed | 1 (`PrerequisiteInstallError`) | 1 (`PrerequisiteInstallError`), nothing registered |
| install interrupted (Ctrl-C) | 3 | 3, nothing registered |

## JSON document (`schema` 1)

```json
{
  "schema": 1,
  "package_manager": "brew",
  "install": {"command": ["brew", "install", "fzf", "caddy"], "asked": true,
              "outcome": "installed", "exit_status": 0},
  "prerequisites": [
    {"name": "fzf", "required": true, "status": "present", "detail": "/opt/homebrew/bin/fzf",
     "action": "installed", "install_command": "brew install fzf", "advice": null}
  ],
  "local_host": {"name": "local", "set_up": true, "scripts_version": "5.1.0"}
}
```

- `install.outcome`: `none` | `installed` | `declined` | `not_asked` | `failed`; `command` and
  `exit_status` are `null` when nothing was offered / nothing ran.
- `prerequisites[].status`: `present` | `missing` | `not_running` (after any re-detection).
- `prerequisites[].action`: `none` | `installed` | `offered` | `declined` | `failed` |
  `still_missing` | `advice`. `install_command` is the single-tool command when remo offers it,
  `advice` the hint when it does not (both `null` for a present tool).
- `check` adds `local_host`; `setup` adds `"setup": {"name", "changed"}` on success.
- On failure the document also carries `"error": {"kind", "message"}` and keeps the report; the
  human message goes to stderr too.
