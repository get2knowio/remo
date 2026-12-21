# Research: Offer to install missing local prerequisites (spec 043)

Each decision records what was chosen, why, and what was rejected.

## R1 — One package manager per run, Homebrew first

**Decision**: `brew` on `PATH` wins on any OS except native Windows; otherwise on Linux the
`/etc/os-release` family (`apt`/`dnf`/`pacman`, as `_linux_family()` already computes) when
that program is on `PATH`; otherwise none.

**Rationale**: one manager gives one command and one question (the owner's "done when"). On
Linux, Homebrew needs no `sudo` and carries deacon and a current tmux, which the distributions
lack; the prompt's own advice list ("deacon on Linux *without Homebrew*") assumes Homebrew is
used when present. Homebrew found only off `PATH` is not used: tools it installs would not be
found by the `PATH`-driven re-detection either.

**Rejected**: per-tool best manager (two commands, two questions, mixed `sudo`); asking which
manager to use (an extra prompt for a rare case).

## R2 — The command shown is the command run

**Decision**: interactive yes runs the documented command verbatim (`brew install P…`,
`sudo apt install P…`, `sudo dnf install P…`, `sudo pacman -S P…`). `--yes` adds only the
manager's own assume-yes flag (`-y`, `-y`, `--noconfirm`) and that form is what is printed.
As root the leading `sudo` is dropped.

**Rationale**: the package manager's own confirmation lists the dependency closure remo cannot
show; keeping it gives the person a second, better-informed look. `--yes` is the explicit
unattended opt-in, and without the flag apt/dnf/pacman would read end of input and abort,
making `--yes` useless in scripts. Dropping `sudo` as root de-escalates and avoids
`sudo: not found` in minimal images.

**Rejected**: always `-y` (the documented command would differ from what docs show, and the
dependency list would be hidden); `sudo -n` in non-TTY runs (changes the documented command;
`sudo` without a terminal already fails fast on its own).

## R3 — Catalog shape and the docs table

**Decision**: `providers/local_packages.py` holds `CATALOG: tuple[CatalogEntry, ...]` in table
order. Each entry: `key`, docs `label`, docs `required` text, `packages: dict[manager, str]`
(absent → not offered through that manager), `advice: dict[manager, str]` for the docs cell
where no package is offered, an optional `apt_too_old` flag for tmux, and the URL advice used
when no manager applies. `render_docs_table()` produces the Markdown table;
`docs/local.md` keeps it between `<!-- local-prereqs:start -->` / `<!-- local-prereqs:end -->`
and `tests/unit/test_docs_local_prereqs.py` compares them byte for byte, printing the expected
block on failure.

**Rationale**: a test comparison (not a generator writing the docs) fits the repo's existing
drift gates (`test_docs_structure.py`, schema drift) and needs no build step.

## R4 — Advice-only cases

**Decision**: container engine (always); devcontainer runtime except via Homebrew (deacon;
`npm install -g @devcontainers/cli` is advice — npm is not one of the four managers); Caddy
via apt (Debian and Ubuntu's package is 2.6.x, below 2.11); tmux via apt on Debian ≤ 12,
Ubuntu ≤ 22.04 and derivatives, recognized from `VERSION_ID` for `ID=debian`/`ID=ubuntu` and
from `VERSION_CODENAME`/`UBUNTU_CODENAME`/`DEBIAN_CODENAME` in
{`buster`, `bullseye`, `bookworm`, `bionic`, `focal`, `jammy`} for derivatives; anything with
no manager; Homebrew itself (macOS without `brew`: hints stay `brew install …` plus where to get
Homebrew).

**Rationale**: the prompt's list, plus Caddy-through-apt, which would otherwise install a
useless version every time. The re-detection after install (R6) is the backstop for any
release the table does not know.

## R5 — Consent gate

**Decision**: `offer_install(results, *, install_yes, interactive, json_output, runner)` in
`providers/local.py` is the only caller of the runner. Order: nothing offered → return;
`install_yes` → run; `json_output` → `not_asked`; `not interactive` → print and `not_asked`;
else `confirm("Install these now?", default=False, yes_flag="--yes")`. `interactive` defaults
to `sys.stdin.isatty()` (as `configure_ssh_resume`). `setup()` gets a separate `install_yes`
keyword, default `False`; `assume_yes` keeps meaning "the ssh-resume opt-in", so
`preconnect.run_tools_upgrade`'s `setup(assume_yes=True)` grants nothing for installs.

**Rejected**: reusing `assume_yes` for installs (the automatic `remo shell` upgrade would then
install packages on a yes given for something else).

## R6 — Running and re-detecting

**Decision**: `run_install(argv, *, stdout_to_stderr)` → `subprocess.run(argv, stdout=2 if
stdout_to_stderr else None)`, stdin and stderr inherited, no `shell`, no `env` change, after
flushing Python's streams. `FileNotFoundError`/`PermissionError` → exit status 127/126 in the
report. While the command runs, remo installs a no-op Python SIGINT handler (reset to the default
in the child on exec, unlike `SIG_IGN`), so Ctrl-C reaches the package manager, which finishes
its own cleanup; remo is not interrupted mid-transaction and raises `KeyboardInterrupt` only
after the child has exited → `UserAbortedError` (found in the self-review: `subprocess.run`
otherwise kills the child about 0.25 s after Ctrl-C, which can leave `dpkg` half-configured). After exit 0, `check_prerequisites()` runs
again; a row offered but still missing gets action `still_missing`.

## R7 — Exit statuses

**Decision**: setup: install failed → `PrerequisiteInstallError` (1); required missing after a
decline → `UserAbortedError` (3); required missing otherwise → `PreconditionError` (1, today's
text). check: 0/1 by the final detection; a failed install raises (1). Matches docs/automation.md.

## R8 — JSON

**Decision**: `check --json` and `setup --json`. The CLI runs the provider calls inside
`contextlib.redirect_stdout(sys.stderr)`, passes `json_output=True` (never prompts; runner
stdout → fd 2; ssh-resume treated as non-interactive), and emits one document after. A setup
failure document is `{"schema", "error", "package_manager", "install", "prerequisites"}`.
`setup --json -v` is a `click.UsageError` (the verbose play writes to fd 1 directly).

## R9 — Optional tools re-offered

**Decision**: stateless; every run that finds gh or caddy missing offers them (default no).
Remembering a refusal would add a state file and a way to undo it for little gain; scripts
never see the question.
