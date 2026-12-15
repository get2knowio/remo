# Contract: `remo shell -L` / `remo resume -L` and `remo cp`

Observable behavior only. Exit codes: 0 success; 1 a refused precondition
(typed `PreconditionError`, one line on stderr); 2 Click usage errors (unchanged);
any other code is the underlying tool's (ssh 255, rsync's own).

## Port forwarding

| Input | Result |
|-------|--------|
| `-L 8080` | forward `127.0.0.1:8080` → host's `localhost:8080` |
| `-L 8080:3000` | forward `127.0.0.1:8080` → host's `localhost:3000` |
| `-L 8080 -L 8080:9090` | refused before connecting: `Local port 8080 is named more than once …` |
| `-L abc`, `-L 1:2:3`, `-L ''` | refused: `Invalid tunnel specification 'X': use PORT or LOCAL:REMOTE` |
| `-L 0`, `-L 70000` | refused: the existing port-range message |
| local port in use | refused before connecting: `Local port N is already in use on this machine: choose another (-L M:N)` |
| privileged local port as non-root | refused: `Local port N needs administrator rights on this machine: choose a port above 1023 (-L M:N)` |
| ssh cannot bind at connect time | ssh's own message, exit 255; no session runs |
| local host + `-L` | unchanged refusal (`TUNNEL_REFUSAL`) |
| `--detach` + `-L` | unchanged refusal (exit 2) |

Guarantees: the listener is bound to `127.0.0.1` regardless of the user's SSH
configuration (`GatewayPorts`, connection sharing, `ClearAllForwardings`); it is
gone within 2 s of the session ending, with or without a pre-existing shared
connection; a port held only by an ended forward's TIME_WAIT connections is not
"in use"; every refusal above happens before anything connects (instance
auto-start, version probe, resume lookup); the browser opens
`http://127.0.0.1:PORT`; a session with no `-L` is byte-identical to before.

## File copy

| Input | Result |
|-------|--------|
| `remo cp ./f :/tmp/` | upload, modes preserved, ownership not forced |
| `remo cp :/remote/f ./` | download |
| `remo cp -r ./dir :/tmp/` / `remo cp -r :/remote/dir ./` | recursive copy, tree intact |
| `remo cp ./dir :/tmp/` | refused before transfer (unchanged): `'./dir' is a directory. Use -r to copy directories.` |
| `remo cp :/remote/dir :/remote/f ./` | `f` copied; `'dir' is a directory: use -r to copy directories`; exit 1 |
| paths or SSH option values with spaces or `"` | copied to exactly the named path |
| `dir` vs `dir/` | rsync semantics: the directory itself vs its contents |
| a path starting with `-` (`remo cp -- -f :/tmp/`) | a path, never an rsync option (paths follow `--`) |
| rsync missing locally | `rsync is not installed. Install rsync and try again.`, exit 1 (unchanged) |
| rsync missing on the host | rsync's error + `rsync is missing on HOST: install it there (e.g. sudo apt install rsync)` |
| remote source missing | rsync's error + a hint that the source path does not exist |
| permission denied | rsync's error + a destination-permission hint |
| destination parent directory missing | rsync's error + `The destination directory does not exist: create its parent first` |
| SSH failure | rsync's error + `SSH connection failed (exit 255): check that 'remo shell NAME' works` |
| local host | unchanged refusal |
| unknown host name | unchanged refusal |

Not qualified (documented NOT RUN): macOS `openrsync`.
