# Provider plugins

remo's providers are declared, not special-cased: every provider is a
metadata-only **descriptor** registered with `core/provider_registry.py`, and
the CLI groups, `remo shell`, completion, snapshots, the registry and the web
console all operate on descriptors. Since spec 027 that registration is open to
**any installed Python distribution** through the `remo.providers` entry-point
group — no edit to remo is needed to add a provider.

Provider API version: **1** (`remo_cli.core.provider_registry.PROVIDER_API_VERSION`).
Compatibility across remo versions is not promised: pin the exact remo version
your plugin was built against.

## What a provider distribution contains

```
acme-provider/
├── pyproject.toml
└── src/acme_provider/
    ├── __init__.py
    ├── descriptor.py     # metadata only — no SDK imports
    └── provider.py       # the implementation, imported lazily on first use
```

### 1. The descriptor module (metadata only)

```python
# src/acme_provider/descriptor.py
from remo_cli.core.provider_registry import (
    NAME, REGION, ConnectionSpec, NameFormat, ProviderDescriptor,
)

REMO_PROVIDER_API_VERSION = 1   # the API this plugin targets

DESCRIPTOR = ProviderDescriptor(
    type_name="acme",                       # lowercase; the CLI group name and registry `type`
    display_name="Acme",
    default_instance_name="acme1",
    name_format=NameFormat.FLAT,            # or HOST_SCOPED for "host/container" names
    registry_fields=(("instance_id", "box_id"), ("region", "zone")),
    connection=ConnectionSpec(),            # see "SSH connections" below
    implementation="acme_provider.provider",
    create_options=(NAME, REGION),
    sync_options=(REGION,),                 # declares `--region` for `remo acme sync`
    region_scoped_sync=True,                # sync scopes by region (like AWS)
)
```

Rules the built-ins follow and plugins must too:

- **No SDK imports in the descriptor module.** It is imported at discovery
  time by every remo command, including `--help` and shell completion.
- `registry_fields` maps `KnownHost` attributes (`instance_id`, `region`) to
  the nested JSON keys under `registry.json`'s `"<type_name>": {...}` block.
  The registry serializes **and parses** through this declaration, so your
  entries round-trip on any machine that has the plugin installed. On a machine
  without it, the entry is preserved verbatim and reported, never dropped.
- `registry_legacy_keys` (optional) lists `(old_json_key, attribute)` pairs to
  read when the current key is absent — a lazy key migration.
- `ConnectionSpec` says how remo reaches your instances; see
  [Connection hooks](#connection-hooks).
- `sync_scope_description` (optional) is a `str.format` template with `{host}`
  / `{region}` used by `remo <type> sync`'s plan header.
- `cost_notice` (optional) is one or two sentences saying what keeps billing
  (running compute, disks, snapshots) and which command ends it. Declare it
  when your instances cost money while they exist; `remo <type> create` prints
  it on stderr before calling your `create`, without asking anything,
  `remo shell`/`remo ide`/`remo resume` print it before your `pre_connect_hook`
  starts a host your `state_hook` reports stopped, and `remo list` marks your
  hosts `billable`. Leave it `None` for hosts on the
  user's own hardware. To keep loading on a remo-cli that predates the field,
  set it with `dataclasses.replace` only when
  `"cost_notice" in ProviderDescriptor.__dataclass_fields__` (the first-party
  plugins do this).
- Shared options (`NAME`, `HOST`, `REGION`, `VOLUME_SIZE`, …) come from the
  catalog in `core/provider_registry.py`; reuse them so flags stay identical
  across providers (`dataclasses.replace` for a different default).

### 2. The implementation module

Imported lazily by `get_provider()` the first time a verb needs it. It must
satisfy `remo_cli.core.provider_protocol.Provider` — `update_entry`,
`teardown`, `probe`, `snapshot_create/restore/delete/list` — plus the
functions the generated verbs call: `create`, `destroy` (via `teardown`),
`upgrade`, `resize`, `list_hosts`, `info`, `sync` (via `probe`), and any
`CommandSpec.impl` you declare. Raise `remo_cli.core.errors` types
(`PreconditionError`, `OperationFailedError`, `MissingDependencyError`,
`UserAbortedError`); never call `sys.exit`. Registry writes go through
`core.known_hosts` / `core.registry`.

If your implementation needs an optional SDK, importing it lazily inside the
implementation module is enough: an `ImportError` there becomes a
`MissingDependencyError` naming `sdk_extra` when set.

### 3. The entry point

```toml
# pyproject.toml
[project.entry-points."remo.providers"]
acme = "acme_provider.descriptor:DESCRIPTOR"
```

The object may also be a zero-argument callable that returns the descriptor.

### Connection hooks

Everything remo does with a host — `remo shell`, `remo resume`, `remo cp`,
discovery, the web terminal — goes over SSH. `ConnectionSpec` is how a provider
changes that path without core knowing its name. Both hooks are dotted paths,
imported only when a host of your type is being connected to, so your
descriptor stays importable without your SDK:

```python
from remo_cli.core.provider_registry import ConnectionSpec, SshProxyPlan

connection=ConnectionSpec(
    mode_field_aware=True,
    proxy_hook="acme_provider.provider.ssh_proxy_hook",
    pre_connect_hook="acme_provider.provider.start_if_stopped",
)
```

- `mode_field_aware=True` opts the type into the registry's `access` field
  (`direct` / `ssm`); without it every entry is `direct`.
- `proxy_hook` — `(KnownHost) -> SshProxyPlan | None`. Return `None` to connect
  straight to `user@host`. Return an `SshProxyPlan(proxy_command, ssh_target,
  extra_opts=())` and every ssh argv remo builds for that host uses
  `-o ProxyCommand=<proxy_command>`, connects to `ssh_target` instead of
  `user@host`, and appends `extra_opts`. The EC2 plugin's
  `remo_provider_ec2.provider.ssh_proxy_hook` (an `aws ssm start-session`
  ProxyCommand) is the worked example.
- `pre_connect_hook` — `(KnownHost) -> KnownHost`. Runs before `remo shell`
  and `remo resume` talk to the host. Use it to start a stopped instance and
  return the refreshed entry (a new address); return the host unchanged when
  there is nothing to do. Raise `remo_cli.core.errors` types — a
  `PreconditionError` is printed and becomes exit 1. The EC2 plugin's
  `auto_start_aws_if_stopped` is the worked example.

- `state_hook` — `(KnownHost) -> str` (optional, additive; provider API stays
  `1`). Returns `"running"`, `"stopped"` or `"unknown"`; any other value counts
  as `"unknown"`. It must be read-only — never start, stop or modify an
  instance, never prompt — and may raise (treated as `"unknown"`).
  Discovery ([`remo home`](home.md), `remo list`) calls it at the same time as
  the probe of each of your hosts, within the same per-host budget, and uses
  the answer only for a host that did not answer — so it runs on every
  discovery, running host or not. Home offers "Start and open" only for a
  provider that declares both `state_hook` and `pre_connect_hook`. When your provider also declares a
  `cost_notice`, `remo shell`, `remo ide` and `remo resume` call it once before
  your `pre_connect_hook` on every connect, and print the notice only on
  `"stopped"` — so its bound is latency every connect pays. Declare it with the same guarded
  assignment as `cost_notice`, so the plugin still loads on an older core:

  ```python
  if "state_hook" in ConnectionSpec.__dataclass_fields__:
      DESCRIPTOR = replace(
          DESCRIPTOR,
          connection=replace(DESCRIPTOR.connection, state_hook="acme_provider.provider.instance_state"),
      )
  ```

  The EC2 plugin's `instance_state` is the worked example (`describe_instances`
  only).

  Keep the query bounded: one short attempt (a few seconds of connect and read
  timeout, no retries), no stdin, and for SSH `-o BatchMode=yes` so a missing
  key or an unknown host key fails instead of prompting. Map only states you
  are sure of; everything else is `"unknown"`.

  A provider may declare `state_hook` without `pre_connect_hook`. Home then
  shows a stopped host as stopped, not unreachable, never offers "Start and
  open", and names `remo TYPE start HOST` only when the provider has a `start`
  command; with neither, it names no command and says to start the host with
  the provider's own tools. Do not add a `pre_connect_hook` just to get the
  button: that makes `remo shell` start the host too.

  What each first-party provider does:

  | Provider | `state_hook` | Query | `pre_connect_hook` (Home offers "Start and open") |
  |---|---|---|---|
  | EC2 | `remo_provider_ec2.provider.instance_state` | `describe_instances` | yes |
  | Hetzner | `remo_provider_hetzner.provider.server_state` | `GET /servers?name=` (needs `HETZNER_API_TOKEN`; without it, `unknown`) | no |
  | Incus | `remo_cli.providers.incus.instance_state` | `incus list NAME --format=json` on the Incus host | no |
  | Proxmox | `remo_cli.providers.proxmox.instance_state` | `pct status VMID` on the node (needs the VMID in the registry) | no |

  Incus and Proxmox ask the hypervisor host, not the container, so they answer
  only when that host is reachable without a prompt; otherwise the container
  stays "unreachable".

These hooks are SSH-shaped. A provider whose instances are not reachable over SSH at
all has no seam yet (#223).

### 4. Shipping Ansible playbooks

A provider that provisions or configures hosts ships its own playbooks inside
its package and runs them with
`remo_cli.core.ansible_runner.run_playbook(name, extra_vars, playbook_dir=DIR)`:

```python
PLAYBOOK_DIR = Path(__file__).resolve().parent / "ansible"
rc = run_playbook("acme_site.yml", extra_vars, verbose=verbose, playbook_dir=PLAYBOOK_DIR)
```

What remo does with `playbook_dir`:

- Installs `DIR/requirements.yml` (if present) once, and again whenever it
  changes, under a marker of its own — after remo's own requirements, so list
  only the collections you add. If `ansible-galaxy` fails, `run_playbook`
  raises `AnsibleCollectionsError` (an `OperationFailedError`) before any play
  runs; let it propagate, so the command exits 1 and `--json` prints its error
  document. Ctrl-C or SIGTERM during the play kills it and raises
  `OperationInterruptedError` (exit 130); let that propagate too.
- Runs `ansible-playbook DIR/<name>` **from remo's `ansible/` directory**, so
  remo's `ansible.cfg` applies and remo's shared roles (`user_setup`, `docker`,
  `tmux`, …) resolve by name. Roles in `DIR/roles/` resolve too (Ansible looks
  next to the playbook).
- Passes `remo_core_ansible_dir` (an extra var) pointing at remo's `ansible/`.

What your playbooks must do, because Ansible resolves relative paths and
`group_vars/` against the playbook's own directory, not remo's:

- Reach remo's shared tasks absolutely:
  `include_tasks: "{{ remo_core_ansible_dir }}/tasks/configure_dev_tools.yml"`.
- Load remo's shared defaults (`remo_user`, `nodejs_version`, …) in every play:
  `vars_files: ["{{ remo_core_ansible_dir }}/group_vars/all.yml"]`.
- Put your own defaults in `DIR/group_vars/all.yml`, namespaced (`acme_*`).
  `vars_files` outranks `group_vars`, so a name you share with remo's file
  would silently take remo's value.

For remo's own maintainers, the other half of the contract: a shared task file
in remo's `ansible/tasks/` that includes another must spell it
`"{{ remo_core_ansible_dir | default(playbook_dir) }}/tasks/x.yml"`, never
`tasks/x.yml` — a relative include resolves against the plugin's playbook
directory and fails only at run time (`--syntax-check` does not follow dynamic
includes). `tests/ansible/test_shared_tasks_location_independent.py` enforces it.

The Hetzner provider (`plugins/hetzner` in remo's repository) is the
complete, production example, including tests that pin this contract
(`tests/ansible/test_playbook_layout.py`).

### Renaming a provider

A type name is stored in every registry entry, so a rename needs two
descriptor fields (the EC2 plugin, formerly the built-in `aws`, uses both):

- `legacy_type_names=("aws",)` — an entry of the old type, in `registry.json`,
  a legacy `known_hosts` line, or the `remo web` push cache, is read as the
  new type; the next write stores the new name, so the rename migrates once.
- `deprecated_cli_aliases=("aws",)` — a hidden `remo aws …` group that warns
  on stderr and then behaves exactly like `remo ec2 …`, so scripts keep
  working for a release.

Neither name may collide with a registered type or another provider's legacy
name; registration fails if it does.

## Discovery rules

- Built-ins register first (incus, proxmox), then entry points
  in **entry-point-name order**, once per process.
- A plugin that fails to load (import error, wrong object type, descriptor
  validation error) is **skipped with one warning** naming the distribution
  and entry point. remo keeps working; the command's exit code is unaffected.
- A duplicate `type_name` (against a built-in or an earlier plugin) keeps the
  **first** registration and skips the later one with a warning naming both
  distributions.
- A different or missing `REMO_PROVIDER_API_VERSION` warns and still registers.
- `REMO_DISABLE_PROVIDER_PLUGINS=1` skips entry-point discovery entirely.

## Seeing what was discovered

```bash
remo providers          # TYPE / NAME / SOURCE / STATUS, plus skipped plugins with reasons
remo web check          # a `provider_plugins` line (always PASS; lists loaded and skipped)
```

## The web console

> The in-repo web console is deprecated and frozen; see
> [web-session-interface.md](web-session-interface.md).

The console's OpenAPI contract enumerates only the built-in types
(`KnownProviderType`); a plugin's instances are served with their type as a
plain string and the console presents them through its runtime fallback. That
is by design (spec 020 FR-004a): installing a plugin must never change the
generated artifacts.

The service shows a host only when its type's provider is installed *in the
service's own environment*. The published `remo-web` image installs every
first-party plugin; a third-party plugin needs an image built with it
installed, or its hosts are left out of the console (the registry keeps them).

## First-party plugins

Hetzner and AWS EC2 ship this way: `plugins/hetzner` and `plugins/ec2` are
the `remo-provider-hetzner` and `remo-provider-ec2` distributions, uv
workspace members of remo's repository, each with its own version, wheel,
entry point and test suite, installed by the installer's `--with hetzner` / `--with ec2` (see
[install.md](install.md)); they ship as GitHub release assets (remo publishes nothing to PyPI).
It gets nothing a third-party plugin cannot: it is discovered through the same
entry point, its type is an off-union string to the web console (the console
keeps its colour through a hand-written map), and `REMO_DISABLE_PROVIDER_PLUGINS=1`
hides it like any other plugin.

A first-party plugin uses one name for four things: its `remo.providers`
entry-point key (the command), the `remo-cli` extra that requires it, its
distribution name after `remo-provider-`, and so its installer `--with` name.
`tests/unit/test_core_dependency_scope.py` enforces that, because a default
install has no plugin and `remo <name>` then answers with
`install.sh --with <name>` read from `remo-cli`'s own extras
(`core/install_hint.py`). Its SDK is its own dependency, never `remo-cli`'s, and
its Ansible collections go in its own `requirements.yml`.

## Testing your plugin

The in-repo fixture distribution `tests/fixtures/remo_fixture_provider/` is a
complete, minimal example (descriptor + implementation + entry point); remo's
own suite installs it through the `dev` dependency group (`uv sync`) and runs
`tests/integration/test_fixture_plugin_e2e.py` against it. Copy it, rename the
type, and start from there.
