# Quickstart: Move a Project Between Hosts

Prerequisites: both hosts' tools are current (`remo local setup` on this machine,
`remo <type> upgrade NAME` / `remo configure NAME` on a server).

```bash
# On this machine, in project app: an uncommitted change and a stash
cd ~/projects/app && echo wip >> README.md && git stash push -m keep && echo more >> README.md

remo projects move app --to box          # asks before stopping app if it is open
remo shell box -p app                    # first start builds the dev container
git status && git stash list             # the change and the stash are there

remo projects move app --to local        # and back
remo projects backups list local         # the backup from the first move
remo projects backups remove local <ID>  # asks first
```

Scripted: `remo projects move app --to box --yes --json | jq .move.outcome`.

Developer checks:

```bash
uv run --no-sync pytest tests/unit/test_host_move_verbs.py tests/unit/providers/test_project_move.py \
  tests/unit/core/test_project_move.py tests/unit/cli/test_projects_move_cmd.py \
  tests/integration/test_project_move_sshd.py
```
