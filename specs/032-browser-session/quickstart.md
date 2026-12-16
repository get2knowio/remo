# Quickstart: validating the browser editor

Part A is what slice 1 can check without a remo host; it was run on
2026-12-15 (results in [research.md](research.md) R2, R3, R6, R7, R13).
Part B is the owner's check on real hosts, after slice 2; it has **not been
run**.

## Part A: the door and the terminal panel on one Linux machine

Prerequisites: Linux x86_64 or aarch64, Python 3.8+, Node 18+, OpenSSH
client and server, tmux 3.4+, a Chromium-based browser (Playwright is
enough), a code-server 4.150.0 and a Caddy 2.11.9 binary. Use a throwaway
machine or container.

### A1. Automated checks (every pull request)

    uv run --no-sync pytest tests/unit/test_ide_door.py tests/unit/test_ide_extension.py \
        tests/unit/test_ide_pins.py tests/unit/test_remo_term.py tests/ansible/test_ide_role.py

Expected: all pass; `test_ide_extension.py` fails (not skips) without `node`.

### A2. The door by hand

1. `STATE=$(mktemp -d)/door; python3 ansible/roles/ide/files/remo_ide_door.py --state "$STATE" serve &`
2. `mkdir -p ~/proj/app && touch ~/proj/app/.remo-ide`;
   `remo_ide_door.py --state "$STATE" register --project app --dir ~/proj/app` prints the label.
3. Render `Caddyfile.j2` with `ide_door_state=$STATE` and
   `ide_door_bind="unix/$STATE/door.sock|0600"`; `caddy run --config FILE --adapter caddyfile`.
4. Start code-server on a unix socket (`--socket S --auth none
   --idle-timeout-seconds 1800`) and `remo_ide_door.py adopt --project app --socket S`.
5. Forward it like slice 2 will: `ssh -N -L 127.0.0.1:7777:$STATE/door.sock localhost`.
6. `curl -H "Host: <label>.<host id>.localhost:7777" http://127.0.0.1:7777/` → 401.
   `remo_ide_door.py mint --project app` → open
   `http://<label>.<host id>.localhost:7777/_remo/login?s=<secret>` → 302 and a cookie;
   the same link again → 403; a foreign `Origin` → 403; a symbolic link in
   place of the adopted socket → 502; removing the marker → 403;
   `remo_ide_door.py logout` → 401.
7. `stat -c '%a' "$STATE" "$STATE"/*.sock` → `700`, `600`.

### A3. The terminal panel

With `REMO_IDE_TERM` set to the argv of a `remo-term` (spec 033 tools) and
the vsix from `pack_vsix.py` installed (`code-server --install-extension`),
open the editor and check, for each row of research R6: the panel lists the
live terminals; "+" and split create session terminals; typing reaches the
terminal; a terminal ended elsewhere disappears within 2 s; ten reloads and
three fresh profiles show exactly the live terminals; the trash icon on a
busy terminal asks "End terminal N (PROGRAM) everywhere?"; 75 s after the
last window closes no `attach --bare` viewer is left.

## Part B: the owner's check on real hosts (NOT RUN)

Needs: slice 2 merged with real digests, a Hetzner or EC2 host and an Incus
or Proxmox container configured by remo, a project named `ide-scratch` with
a dev container and Deacon, Chrome or Edge plus Firefox and Safari on the
workstation, and a second machine on the same network.

| Check | How | Pass |
| --- | --- | --- |
| SC-001 | `touch ide-scratch/.remo-ide`; `remo ide HOST -p ide-scratch`; `hostname` in a panel terminal | the container's name |
| SC-002 | run it again with everything running, time to the workbench | ≤ 5 s |
| SC-003 | open and end terminals in the panel and in `remo shell` | both lists equal within 2 s |
| SC-004 | ten reloads, ten fresh profiles; count `attach --bare` viewers | exact terminals; viewers as with one window |
| SC-005 | `ss -ltn` before and after; scan from a second machine; `stat` the door | no new listener; 0600 in 0700 |
| SC-006 | reuse a login link, wait 121 s, no cookie, foreign websocket, symlink in the socket folder | all refused |
| SC-007 | User Story 5's scenarios with an idle time of 61 s | spec 033's states; editor gone within 1 min |
| SC-008 | `remo ide` twice; compare host process lists | nothing new |
| SC-009 | door and editor memory (`ps -o rss`) | door ≤ 64 MB; editor recorded |
| SC-010 | `remo ide HOST --stop` | no socket, no editor, terminals unchanged |

Also record validation items 1–9 of the spec on each host type, the
macOS local host (slice 3), Podman, and EC2 through the SSM proxy.
