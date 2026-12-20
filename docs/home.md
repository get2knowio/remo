# remo home

`remo home` is a local launcher. It shows the projects of every host remo knows
about — registered hosts and this machine — in one page in your browser, and
opens a project's [browser editor](../README.md#browser-editor) from there. It
is the same editor `remo ide` opens, reached through the same SSH forward.

Status: **Preview** ([support matrix](support-matrix.md#optional-components)).

## What it is not

Home is a foreground command on your workstation. It is not an editor, a
terminal, an account system, a sync service or a relay. It does not listen on
any address but `127.0.0.1`, runs no background agent, and does nothing when it
is not running. It is separate from the deprecated
[web console](web-session-interface.md) and shares no code or state with it.

## Start it

```sh
remo home                    # free loopback port; opens your browser
remo home --port 8765        # a fixed port (refused if it is busy)
remo home --no-open          # print the sign-in link instead of opening a browser
remo home --timeout 10       # per-host discovery budget in seconds (0.5–120, default 5)
remo home --verbose          # one stderr line per request, without query strings
```

Home prints its address on stdout and the sign-in link on stderr (or hands it to
your browser). The link works once and for five minutes. With a terminal on
stdin, press Enter in Home's window for a fresh link; a second browser needs one.
Stop Home with Ctrl-C.

## The list

Each row is a project on a host: its host, container state, terminals and
whether the editor is enabled. A host that does not answer shows the last known
projects, marked with when they were seen. A host that is stopped says so.

**Refresh** asks the hosts again. Refresh is read-only: it never starts a host,
a container or an editor, and never prompts. Hosts are asked independently, so
one slow host does not hold up the others.

The search box filters by project and host name.

## Opening a project

| Action | When | What happens |
|---|---|---|
| **Open** | The editor can open the project now | Home opens the editor the way `remo ide` does and then opens a browser tab for it. |
| **Start and open** | The project's Dev Container is stopped or not yet created, or the host is stopped and its provider can start it | Opening starts the container the way `remo ide` does. A stopped host: Home asks first. For a provider that bills a running host, the page shows the provider's cost notice ([costs](costs.md)) and starts nothing until you confirm. The decision (billable, startable, consent needed) and the notice come from the same check `remo shell` and `remo ide` use; those commands name the host, which is the request, so they start it without asking. |
| A blocked row | Something needs a decision from you | The row names the exact `remo` command to run. |

Home holds one SSH forward per host and reuses it for every project on that
host. If a forward drops, Home restarts it on the same port, so open tabs keep
working after a reload; after three failed restarts the host is marked
disconnected until you open a project again.

## What Home will not do

Home never enables a project's editor, recreates a Dev Container, upgrades a
host, trusts a host key or approves a workspace. Each of these is a decision, so
Home explains and names the command:

| Refusal | Command it names |
|---|---|
| The editor is not enabled for the project | `remo ide HOST -p PROJECT` |
| The container must be recreated to carry the editor's mounts | `remo ide HOST -p PROJECT` |
| The project has no Dev Container | `remo ide HOST -p PROJECT` (see the message) |
| The host's tools are too old | `remo configure HOST` (or the provider's `upgrade`) |
| This machine has no editor installed | `remo local setup` |
| The host key is unknown or changed | `remo shell HOST` |
| SSH authentication failed, the host is unreachable, or its name does not resolve | the check the message names |
| The workspace is not approved for the reference CLI | [workspace trust](workspace-trust.md) |
| The host is stopped and its provider cannot start it | `remo TYPE start HOST` when the provider has one, else `remo shell HOST` when connecting starts it; otherwise none: start it with the provider's own tools, then refresh |
| The project moved or the registry changed since the list was drawn | Refresh the list |

## Shutdown

Ctrl-C (or SIGTERM or SIGHUP) closes the forwards Home itself started, lets a
launch in progress finish for up to five seconds, and prints a summary naming
each host whose open tabs lost their connection and the command to reopen them.
Editors, terminals and jobs on the hosts keep running; a forward started by
`remo ide` is left alone. `remo ide HOST --stop` stops editors.

## Limits

- Editors are reached at `*.localhost` names. Browsers resolve these to
  loopback; a browser or resolver that does not will not open them.
- A popup blocker can stop the new tab; the page then shows an "Open project
  tab" button.
- One forward per host. A second `remo home` is independent and does not share
  forwards or sign-in links with the first.
- Home is only as current as its last Refresh; it does not watch hosts.

## Security model

- **Loopback only.** Home binds `127.0.0.1`; there is no option to bind anything
  else.
- **Sign-in.** A 256-bit single-use link, valid for five minutes, handed to your
  browser, or printed only on Home's own terminal (`--no-open`, no browser, or
  Enter for a fresh one). Redeeming it sets an HttpOnly, SameSite=Strict cookie.
- **Per-run token.** Every API call also carries a token that exists only in the
  served page; the cookie alone is not enough.
- **Host and Origin.** Requests must name `127.0.0.1:PORT` exactly, and any
  request that changes something must come from Home's own origin.
- **Launch by POST, by opaque id.** The browser sends an id Home issued, never a
  command, path, URL or SSH option. Home re-checks the id against the registry
  and the host immediately before acting, and refuses if either changed.
- **No secrets at rest.** Sign-in codes, sessions, the token and the editor's
  login secret are never written to a log, the inventory cache or any file. The
  editor's login link reaches the browser once.

See also the [IDE network boundary](operator-handbook.md#ide-network-boundary).
