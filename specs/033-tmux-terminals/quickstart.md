# Quickstart: validating tmux sessions

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md)

Part A is what an implementing agent runs in this repository. Part B is run
**only by the owner**, by hand, on real remo hosts with scratch projects
(`term-scratch` with a dev container, `term-plain` without), never a project
in daily use. No agent starts, attaches to or stops a remo session, runs
`remo shell`, `remo local`, Zellij or tmux against a real project, or runs
Ansible against a host.

## Part A — in the repository (agents and CI)

    uv sync --all-extras --no-extra hetzner --no-extra ec2
    uv run --no-sync pytest tests/unit/test_tmux_pins.py tests/unit/test_tmux_build_workflow.py
    uv run --no-sync pytest tests/unit/test_remo_term.py tests/unit/test_tmux_config.py
    uv run --no-sync pytest tests/unit/test_session_shell.py tests/unit/test_session_shell_container_ownership.py \
        tests/unit/test_session_shell_terminals.py tests/unit/test_project_launch_exec_status.py \
        tests/unit/test_ansible_templates.py tests/unit/test_bashrc_menu_hook.py
    uv run --no-sync pytest tests/ansible/test_tmux_role.py tests/ansible/test_multiplexer_switch.py
    uv run --no-sync pytest                       # core suite
    uv sync --all-extras && uv run --no-sync pytest plugins/hetzner/tests plugins/ec2/tests
    uv run ruff check src/remo_cli && uv run mypy src/remo_cli
    shellcheck -s sh ansible/roles/tmux/templates/remo-term.sh.j2   # after rendering, see test_remo_term.py
    grep -rn '\.rc ==\|\.stdout' ansible/ | grep -v 'default('       # must print nothing new

Expected: green. Tests that need tmux use a real tmux ≥ 3.4 on a private
socket in a short temp folder and kill their server; they fail (never skip)
when tmux is missing, and CI installs it.

Slice 0 only: `actionlint .github/workflows/tmux-build.yml` and
`shellcheck scripts/tmux/build.sh`. The build itself runs in CI (pull
request run: artifacts only).

## Part B — owner-run (nothing here is run by an agent)

### B0. Publish the tmux build (after slice 0 merges)

    gh workflow run tmux-build.yml --repo get2knowio/remo -f release=3.8-r1 -f publish=true
    gh release view tmux-3.8-r1 --repo get2knowio/remo          # two tarballs + SHA256SUMS
    gh release download tmux-3.8-r1 --repo get2knowio/remo -p SHA256SUMS -O -
    gh attestation verify tmux-3.8-r1-linux-x86_64.tar.gz --repo get2knowio/remo
    curl -fsSL https://github.com/get2knowio/remo/releases/latest -o /dev/null -w '%{url_effective}\n'
    # must still end in /tag/v<remo version>, not tmux-…

Give the two digests to the implementing session (task T054).

### B1. Hand validation on a real Linux host (spec Build Order step 1; gates slice 1's merge)

On a Linux remo host reached over ssh, as the remo user, in `term-scratch`
(dev container running through deacon). No remo code changes.

    v=3.8-r1; a=$(uname -m)
    mkdir -p ~/rt && cd ~/rt
    curl -fsSLO https://github.com/get2knowio/remo/releases/download/tmux-$v/tmux-$v-linux-$a.tar.gz
    grep " tmux-$v-linux-$a.tar.gz" SHA256SUMS | sha256sum -c -   # after downloading SHA256SUMS too
    tar xzf tmux-$v-linux-$a.tar.gz
    deacon up --workspace-folder ~/projects/term-scratch \
        --mount type=bind,source=$HOME/rt,target=/opt/remo-trial,readonly
    deacon exec --workspace-folder ~/projects/term-scratch sh -c \
        'TERMINFO_DIRS=/opt/remo-trial/terminfo /opt/remo-trial/bin/tmux -S /tmp/trial.sock -f /dev/null new -s remo'

Record in `research.md` (a "Validation results" section), item by item:

1. tmux runs from the read-only mount on x86_64 and aarch64; `touch
   /opt/remo-trial/x` fails inside the container.
2. Check that `deacon up --mount …,readonly` is honoured (`docker inspect` →
   `Mounts[].RW == false`) and `deacon exec --workspace-folder` still finds
   the container. Stream a tar into each runtime's `exec --workspace-folder`
   to unpack into `/tmp`. Reference CLI 0.92.0 uses this stream and needs
   `tar` in its image.
3. **Claude Code for an hour** in a terminal: start it, detach (`Ctrl b d`
   in this bare trial), drop the connection, reattach from another
   workstation; check its screen, scroll-back, `Shift Enter`, image paste,
   copy to the workstation clipboard, resizing between a wide and a narrow
   viewer. Note whether Claude Code uses `Ctrl ]`.
4. With the trial config of [contracts/tmux-config.md](contracts/tmux-config.md)
   (`-f` pointing at a hand copy), every key of User Story 2 scenario 2 into
   `stty raw -echo; od -c`, from a Linux and a macOS workstation; true colour
   (`printf '\e[38;2;255;100;0mX\e[0m'`) and extended keys.
5. Grouped sessions: two viewers (`new-session -t remo -s v1`, `-s v2`) show
   different windows; a third window appears in both tab lists within 2 s.
6. Stop rule inputs through `deacon exec`: after a detach, `docker inspect
   -f '{{len .ExecIDs}}'` and `tmux ls` inside.
7. Ghost viewers: drop the ssh connection (kill the terminal window) while
   attached; inside the container `tmux list-clients` after 1 minute.
8. Items 1-7 on an Incus or Proxmox container host (nested Docker), with
   rootless Podman, and on a local macOS host with the person's Homebrew tmux
   for `term-plain`.
9. Status row and mouse: click/tap the hint and each tab; widths 20, 40, 80,
   200; mouse selection with the modifier, the wheel, vim/htop/Claude Code
   mouse, in macOS Terminal, iTerm2, a Linux terminal, Windows Terminal and a
   phone ssh app; repeat with `mouse off`.

Clean up: `deacon exec … /opt/remo-trial/bin/tmux -S /tmp/trial.sock
kill-server`; recreate the container without the trial mount; `rm -rf ~/rt`.

### B2. Combined candidate on a real host (before merging slice 1)

Use a scratch host and an isolated workstation environment. Record the
full commit SHA of a candidate that includes the installer, host trust and
both tmux slices. Before merge, the stacked slice 2 branch supplies this
candidate. Build its wheels off-index and install them in the isolated
environment with the plugins needed for the host. Record the wheel digests.

Run the following on scratch systems:

- User Stories 1-5, 8-11 acceptance scenarios with `term-scratch` and
  `term-plain`; SC-001 (one hour, three counters), SC-002, SC-003, SC-005,
  SC-006, SC-007 (`ps -ef | grep tmux` on the host shows no client for
  `term-scratch`; `docker inspect` shows only the read-only `/opt/remo`
  mount; `ss -ltn` unchanged), SC-010 (`ps -o rss` of the server).
- **Upgrade from Zellij (US8)**: configure the host with the legacy 4.4.2
  CLI. Save a pre-upgrade backup of the scratch host and workstation state
  and retain a verified 4.4.2 wheel from the legacy package index. Start a
  live Zellij session in `term-scratch` and record its container identity and
  a marker in the persistent project data. Run the pinned candidate's
  `remo <type> upgrade <scratch-host>` or `remo configure <scratch-host>`.
  Verify the run names the session, leaves the session scripts, host-info
  and login hooks in place, and lets the candidate's `remo shell` report
  the pending switch and reattach to the same session with work intact.
  End the Zellij session, rerun the upgrade, and confirm the switch. Verify
  a third run reports `changed=0` and the first tmux attach uses the
  existing container and preserves the marker.
- **Rollback to 4.4.2**: save work and end all test tmux terminals. Reinstall
  the saved legacy wheel in the isolated workstation environment. Restore
  the backed-up 4.4.2 registry if it was migrated, then run the legacy CLI's
  host upgrade or configure command. Verify the 4.4.2 CLI and host tools,
  Zellij attach and detach, and preserved project data. If the in-place
  attempt fails, restore the scratch host backup and record the in-place
  result separately. The stable installer cannot fetch 4.4.2 because that
  GitHub release has no manifest or wheels.
- **Each host type**: once on Hetzner or EC2, once on Incus or Proxmox, once
  on a local macOS host (`remo local setup`, then the same from another
  workstation over ssh), once on local Linux.
- SC-011: edit one digest in a local checkout's
  `ansible/roles/tmux/defaults/main.yml` and run the upgrade against the
  scratch host: the run fails naming both digests. Revert.

Record the baseline, candidate SHA, wheel digests, and the upgrade and rollback
results in the pull request description (Constitution VI asks which conditional
paths were exercised). After both slices merge, repeat the installer and
upgrade checks against the exact combined release-please candidate before
approving publication.

### B3. Slice 2 on a real host (before merging slice 2)

Use the slice 2 client and upgrade a scratch host to the matching host scripts.
With an active program in the first terminal, run `remo shell HOST -p
term-scratch --new` from a second tab and verify both terminals stay live.
Use `--terminal 1` and the first terminal's name to return to it. Select a
missing terminal and verify the list appears, the command fails, and the
container, active program and previous tab record stay intact. Repeat on a
slice 1 host and confirm the client names the upgrade command before attaching.

For US7 and SC-008, compare the project menu, `remo projects list HOST` and
`remo-host sessions list --json` with `remo-term count` for ten projects.
Include a stopped container (count `0`, no start) and an unavailable count
(`?` in the menu and CLI). Record the list latency and confirm deletion of a
scratch project names the number of terminals it will end.
