# Data model: spec 043

All in memory; nothing new is written to disk.

## Manager (`providers/local_packages.py`)

`Literal["brew", "apt", "dnf", "pacman"]`.

| Manager | Base command | Assume-yes (`--yes` only) | Label |
|---|---|---|---|
| brew | `brew install` | — | Homebrew |
| apt | `sudo apt install` | `-y` | apt |
| dnf | `sudo dnf install` | `-y` | dnf |
| pacman | `sudo pacman -S` | `--noconfirm` | pacman |

`sudo` is omitted when the effective user id is 0.

## CatalogEntry

| Field | Type | Notes |
|---|---|---|
| `key` | `str` | `bash`, `git`, `tmux`, `fzf`, `devcontainer`, `engine`, `caddy`, `gh` (table order) |
| `label` | `str` | docs "Tool" cell |
| `required` | `str` | docs "Required" cell |
| `packages` | `Mapping[Manager, str]` | package per manager; a missing manager means "not offered there" |
| `advice` | `Mapping[Manager, str]` | docs cell / hint where not offered |
| `fallback` | `str` | hint when no manager applies (URL) |
| `apt_too_old_releases` | `bool` | tmux: not offered through apt on Debian ≤ 12 / Ubuntu ≤ 22.04 |

Invariant (tested): every package matches `^[a-z0-9][a-z0-9+._-]*$`.

## Prerequisite (`providers/local.py`, extended)

Existing `name, required, status, detail, install_hint` plus:

| Field | Type | Default | Notes |
|---|---|---|---|
| `key` | `str` | `""` | catalog key |
| `package` | `str \| None` | `None` | set only when missing and offered through the detected manager |

## InstallPlan

`manager: Manager | None`, `packages: list[str]` (table order, de-duplicated), `offered: list[Prerequisite]`,
`advice: list[Prerequisite]`, `argv(assume_yes) -> list[str]`.

## InstallReport

| Field | Values |
|---|---|
| `manager` | manager or `None` |
| `command` | argv offered (or `None` when nothing offered) |
| `asked` | whether the person was asked |
| `outcome` | `none` (nothing offered), `installed`, `declined`, `not_asked`, `failed` |
| `exit_status` | int when the command ran |
| `results` | the final `list[Prerequisite]` (re-detected after an install) |
| `actions` | per prerequisite name: `none`, `installed`, `offered`, `declined`, `failed`, `still_missing`, `advice` |

## Typed error (`core/errors.py`)

`PrerequisiteInstallError(OperationFailedError)`: `command: list[str]`, `exit_status: int`.
Message: `the install command failed (exit status N): <command>. Nothing was registered; see the
package manager's output above, then re-run: remo local <verb>`.
