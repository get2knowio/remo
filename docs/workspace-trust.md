# Dev Container workspace trust

Review a checkout's Dev Container configuration and the files its hooks call
before granting approval. A host hook runs as the Remo host account and can use
that account's files and credentials. Remo project registration, clone, and
console adoption do not grant workspace trust.

## Deacon

Deacon 0.5.0 predates [upstream dependency fixes](https://github.com/get2knowio/deacon/pull/810).
For deployments that require those fixes, select the verified reference
runtime with `--devcontainer-runtime devcontainer`. Review its workspace
approval procedure below.

Remo uses Deacon's native workspace trust checks. A project that needs a
host-side hook such as `initializeCommand` needs an approval for the project's
canonical path. On the machine that runs the workspace, sign in as the same
user that runs its Remo sessions and review the configuration. To approve this
workspace for future Remo launches, run this command from its directory.

```sh
deacon --user-data-folder "$HOME/.local/state/remo/deacon" up \
  --workspace-folder "$PWD" --trust-workspace-persist
```

This command runs the reviewed configuration now and remembers the approval
for later launches. Use `--trust-workspace` in a manual invocation for a
one-time decision. Where the runtime needs no host hook, no approval is
required.

The Remo-specific Deacon folder starts with an empty trust store after the
upgrade. Older Remo hosts recorded automatic grants in Deacon's default store,
so review those workspaces again before granting trust to Remo. Direct Deacon
invocations can still use their own user-data folder. Remove the workspace's
entry from `trusted_workspaces.json` in the Remo-specific folder to revoke it.
Revoke an approval before reusing the same path for a different checkout.

## Reference Dev Containers CLI

The reference runtime has no equivalent host-hook check. Remo requires a
per-workspace approval before handing it a Dev Container project. This also
applies on systems where Remo selects the reference runtime for compatibility.
After reviewing the configuration, add the physical workspace path to the
operator's approval file on the host. Run this from the reviewed directory.

```sh
(
  umask 077
  mkdir -p "$HOME/.local/state/remo"
  printf '%s\n' "$(pwd -P)" >> "$HOME/.local/state/remo/reference-trusted-workspaces"
)
```

Remove the corresponding line to revoke approval or before reusing an approved
path for a different checkout. Keep the file under the host account's control.
The approval covers future starts using the configuration at that path, so
review changes to its hooks and build inputs as they arrive.

[`remo home`](home.md) never approves a workspace. When the reference runtime
refuses an untrusted one, Home reports the refusal and points here; the approval
stays a step you take on the host.

On older hosts, first update the Remo host scripts using the normal provider
upgrade or `remo local setup`. The check applies when Remo invokes the runtime.
Manually invoking a runtime follows that runtime's own policy.
