# remo Development Guidelines

Auto-generated from all feature plans. Last updated: 2026-07-27

## Constitution

See `.specify/memory/constitution.md` (v3.0.0) for the full text. The nine
non-negotiable principles, in short:

| # | Principle | One-line rule |
|---|-----------|---------------|
| I | Layered Architecture with One-Way Dependencies | `cli/` → `providers/` → `core/`, never backwards |
| II | Providers Are Declared, Not Special-Cased | A new provider = one module + one descriptor, zero edits elsewhere |
| III | Typed Errors, One Exit Boundary, Actionable Messages | Raise `core/errors.py`; only `provider_command` maps to an exit code |
| IV | Contracts Are Generated, Never Hand-Authored | The FastAPI app is the source of truth for every shape `frontend/` consumes |
| V | Defensive Variable Access (Ansible) | Every registered-variable access uses `\| default()` |
| VI | Test Every Path That Can Skip or Fail | Error/skip/abort paths are covered, not just the happy path |
| VII | Idempotent and Re-runnable by Default | A second run is a no-op; registry writes go through `core/registry.py` |
| VIII | Documentation Reflects Reality, and CI Proves It | Structure diagrams and docs ship in the same change as the code |
| IX | Releases Ship Only Through GitHub Releases — Never PyPI | Nothing is ever uploaded to PyPI/TestPyPI; every release is a GitHub release (wheels + `manifest.json`) installed by `install.sh`; test off-index first (git ref → CI wheel) |

Principles I, IV, and VIII are machine-enforced — see [Quality Gates](#quality-gates).
Principle IX is a human gate — see [Pre-release testing](#pre-release-testing-principle-ix).

## Active Technologies
- Ansible 2.14+ / YAML + `ansible.builtin`, `community.general` (existing), Incus CLI (local) (002-incus-container-support)
- N/A (Incus storage pools already configured by 001-bootstrap-incus-host) (002-incus-container-support)
- Python 3.13+ (floor raised from 3.11 with the move to ansible-core 2.22, #271) + Click (CLI framework), InquirerPy (interactive picker), boto3 (unconditional runtime dependency, used by the CLI's own lazy `import boto3` in `providers/aws.py` and by the Ansible `amazon.aws`/`community.aws` collections), hcloud (unconditional runtime dependency, consumed by the Ansible layer, not the CLI's own Python code) (003-python-cli-rewrite)
- ansible-core 2.22.x (`>=2.22.0,<2.23.0`): the first release that runs on Python 3.15, and it needs Python >= 3.13 on the control node; managed hosts still need only Python 3.9+, so Ubuntu 22.04/24.04 and Debian 12 hosts are unaffected. Collection floors in the three `requirements.yml` files follow the Ansible 15.1.0 package, which was validated against 2.22.1. CI tests 3.13/3.14/3.15; the images use `python:3.15-slim` (#271)
- Versioned JSON registry (`~/.config/remo/registry.json`, format v2 — named fields per type, no positional overloading; single accessor `core/registry.py` owns parse/serialize/validate/lock/migrate for CLI, providers, and the web service). Legacy `~/.config/remo/known_hosts` (colon-delimited) is read-only migration input, lazily migrated to v2 on first CLI read and renamed to `known_hosts.v1.bak`. (003-python-cli-rewrite; superseded by 015-registry-v2)
- Cross-provider snapshot model (`models/snapshot.py`) + shared helpers in `core/snapshot.py` (name generator, validator, table formatter, destroy-time cleanup hook). No new runtime deps. (005-provider-snapshots)
- FastAPI/Uvicorn + WebSockets (backend, optional `web` extra), TypeScript/Vite/React + xterm.js (frontend), Bash (`remo-host` host command templated by Ansible) (010-web-session-interface)
- Stdlib `urllib.request` CLI setup client + token-gated `/api/v1/setup/*` FastAPI surface; service state in flat files under the writable `REMO_HOME` volume (`web-identity/` keypair + service known_hosts, `~/.config/remo/web-service.json` saved credentials, `cache_version: 2`) (011-web-adopt; payload versioning updated by 015-registry-v2)
- `core/registry.py`: stdlib `json` (format), `fcntl` (advisory locking via a `registry.lock` sidecar), `os.replace` (atomic writes). No new runtime deps. Setup API mirror payload moved to v2 (`contracts/mirror-payload-v2.md`) with a `payload_versions` capability handshake; an upgraded service still accepts v1 payloads. (015-registry-v2)
- `core/reconcile.py`: provider-agnostic sync-reconcile engine (`SyncScope`, `DiscoveredHost`, `ProbeResult`, `build_plan` (pure), `render_plan`, the consent gate, `apply_plan` via the existing `mutate_registry()`, and the `run_sync` driver). No new runtime deps — stdlib only, built on `core/registry.py`/`core/output.py` as-is. (016-sync-reconcile)
- `core/web_adopt.py` is now the single unified push engine (`run_push`; `run_adopt` is a thin deprecated alias) — first push adopts, later pushes re-sync, plus best-effort `remo-web@` revocation on removal, `--force` full re-authorization, and multi-workstation flap detection against the service's mirror-generation marker. `core/web_drift.py`: new stdlib-only offline registry-vs-push-cache diff (`diff_registry_against_cache`, `select_deployment`, `render_drift`) powering `remo web status` and the shared `out_of_date_notice()`/`emit_out_of_date_notice()` post-mutation nudge (importable without the `web` extra). Push cache bumped to `cache_version: 3` (`~/.config/remo/web-service.json`: per-deployment `{mirror_generation, instances}`, each instance retaining a non-secret connection tuple for revocation). Service side: `web/api/setup.py` writes/serves a `web-identity/mirror-meta.json` marker (generation + last-push descriptor) additively on `/setup/{status,registry}`; `web/state.py` mode detection fixed so a personal `~/.ssh/id_*` no longer forces `mount_configured` (non-writable `REMO_HOME` is the authoritative signal) with a new `REMO_WEB_MODE` override in `web/config.py`. No new runtime deps; no registry schema change. (017-web-adopt-simplify)
- No new runtime deps and no registry schema change. `ansible/ssh_configure.yml` is the first playbook to plumb an SSH **port** at all (`ansible_port` appeared nowhere in the repo before) and the first to take an identity from the registry rather than hardcoding `~/.ssh/id_rsa`; both arrive as namespaced `remo_ssh_*` extra-vars so no `ansible_*` name is ever emitted at extra-var precedence. `core/known_hosts.py` gains `guard_added_ssh_host_only`; `core/web_adopt.py` gains `known_hosts_lookup_key` and a `port=` parameter on `scan_and_verify_host_key`. Host key checking is inherited from `ansible.cfg` (disabled repo-wide) — a play-level override is impossible, since `ssh_common_args` is appended after `ssh_args` and ssh honours the first occurrence. (022-configure-added-hosts)
- No new runtime deps or registry schema change. `pyproject.toml`'s existing `hcloud`/`boto3`/`httpx2` entries gained consumer-attribution comments; `tests/unit/test_docs_structure.py` is a new stdlib-only pytest module (parses the structure diagram below, no new dependency). (019-hygiene-deps-docs)
- No new runtime deps; no registry schema change (the `host_user`/`node_user` JSON keys already matched the new flag spellings). Superseded for Proxmox by the `--node-user` → `--host-user` rename: both host-scoped providers now spell the node/host login `--host-user`/`host_user` on the CLI, in the provider kwargs and in `registry.json`; `core/registry.py` still reads a legacy `proxmox.node_user` key so pre-rename registries load unchanged and migrate on the next write. `core/provider_registry.py` gains `ArgumentSpec` (positional-argument metadata) and `CommandSpec.target`; `ProviderDescriptor.update_options` is replaced by `upgrade_options`/`resize_dimensions`/`resize_options`/`tag_options`/`host_commands`. `cli/providers/factory.py` gains `_build_upgrade`/`_build_resize`/`_build_tag`/`_build_host_group` (dropping `_build_update` and flat-mounted `bootstrap`). (021-cli-plane-separation)
- No new runtime deps; no registry schema change; no new `InstanceStatus` member. `models/discovery.py`'s `DiscoverySnapshot` and `web/api/hosts.py`'s `InstanceOut` gain additive advisory fields (`stale`, `last_ok_at`, `consecutive_failures`); `web/discovery.py` gains retryable-failure retention (last-known-good snapshot kept through a monotonic-clock grace budget) + a 2x-plus-slack outer timeout; `web/config.py` gains `discovery_offline_grace_s` (`REMO_WEB_DISCOVERY_OFFLINE_GRACE_S`, default 120, 0 disables). Frontend: `railModel.ts` `isStale` beside `isError`, `SessionRail` stale chip, `WorkspacePane` in-memory sticky last-known-target map. Generated artifacts regenerated (Principle IV). (024-discovery-resilience)
- No new runtime deps; no registry schema change. New `core/attach.py` (shared attach argv, web wrapper kept), `core/connector.py` + `remo_attach_document.json` (contract v1), `providers/connector.py`, `cli/connector.py`, role `ssm_connector` (025-ssm-connector)
- No new runtime deps; no registry schema change. `core/tab_identity.py` (pure tab-identity precedence + HMAC key), `core/tab_records.py` (workstation store: records + secret), `core/resume.py` (pure decision table + 5 s host lookup), `cli/resume.py`, `remo-host sessions lookup`/`record`, `AcceptEnv TZ REMO_TAB_KEY` (028-tab-resume)
- No new runtime deps; no registry schema change. `core/host_access.py` (SSH vs local transport seam), `cli/local.py` + `providers/local.py` (`remo local`), `ansible/local_setup.yml`, `roles/user_setup/tasks/host_scripts.yml`, templates `remo-lib.sh.j2` (project index) and `remo-session-shell.sh.j2`, the `local` registry pseudo-type (029-local-host)
- No new runtime deps; no registry schema change; remo-host protocol still v1. `models/host_info.py` + `core/ssh.probe_host_tools` (host-info probe), `providers/projects.py` + `cli/projects.py` (`remo projects`), `providers/local.configure_ssh_resume` (`--allow-ssh-resume`), `remo-lib.sh` session-dir pin + tool PATH, template `host-info.j2` (030-local-host-ssh)
- No new runtime deps; no registry schema change. `scripts/release_manifest.py` (stdlib: manifest generate/verify), `core/install_record.py` (install.json + origin detection), `providers/self_update.py` + `cli/self_update.py` (`remo self-update`), `install.sh` rewritten around the release manifest, `release.yml` single build feeding the GitHub Release (no PyPI upload: Constitution IX v3.0.0) (031-install-path)
- No new runtime deps; no registry schema change; remo-host protocol 1, additive. `ansible/roles/tmux` (+ `remo-term`, `tmux.conf`), `ansible/tasks/multiplexer_switch_probe.yml`, `scripts/tmux/` + `.github/workflows/tmux-build.yml` (static tmux release), `models/host_info.py` `multiplexer`, `models/capability.py` `tmux`, `core/remo_host_client.py` `ProjectEntry.terminals`, `providers/local.py` tmux >= 3.4 detection, `remo-lib.sh` `remo_stop_rule_check`. (033-tmux-terminals)
- No new runtime deps; no registry schema change; remo-host protocol unchanged. `providers/local_packages.py` (prerequisite catalog per package manager, manager detection, command building, docs table, foreground runner), `providers/local.offer_install`/`ensure_prerequisites`/`require_prerequisites`/`InstallReport`, `core/errors.PrerequisiteInstallError`, `--json` on `remo local check`/`setup` (043-local-prereq-install)

- No new runtime deps; no registry schema change. `core/web_sync.py` (stdlib + core only: three-way merge engine + `remo web sync` driver, push-cache v4 `entry` merge base, PUT v3 `base_generation` precondition with bounded 409 re-merge retry), `web/mirror_meta.py` (single marker writer: generation + `last_push` + additive `last_change`), `web/trust_store.py` (per-instance known_hosts slices), `web/jobs.py` (detached restart-surviving embedded-CLI jobs under `<REMO_HOME>/web-jobs`), `web/api/registry_admin.py` (REMO_WEB_REGISTRY_ADMIN dormant-404 surface). `core/ssh.py` gains the `$REMO_SSH_IDENTITY_FILE` fallback (arg → registry → env → ambient); `registry.py` gains public `canonical_entry`. Docker image bakes Galaxy collections; entrypoint seeds `collections.lock`. (023-web-registry-sync)

- Ansible 2.14+ / YAML + `ansible.builtin`, `community.general` (for zypper module) (001-bootstrap-incus-host)
- Formal provider abstraction: `core/provider_registry.py` (`ProviderDescriptor`/`OptionSpec`/`CommandSpec`/`ConnectionSpec` + registry), `core/provider_protocol.py` (`Provider` Protocol), `core/errors.py` (typed taxonomy: `ProviderError`/`MissingDependencyError`/`PreconditionError`/`OperationFailedError`/`UserAbortedError`), `core/lifecycle.py` (shared `run_destroy` template), `cli/providers/factory.py` (generates all four provider CLI groups from descriptors). No new runtime deps. (018-provider-abstraction)
- The FastAPI service is the machine-checked source of truth for every shape `frontend/` consumes. `scripts/export_openapi.py` (stdlib, new) exports `frontend/src/api/generated/openapi.json` (`create_app().openapi()`) and `terminal-frames.json` (`TypeAdapter(...).json_schema()` over the six new `web/frames.py` control-frame models); `openapi-typescript` v7 (exact-pinned frontend devDependency) generates `schema.d.ts`/`terminal-frames.d.ts` (the latter via a small synthetic-OpenAPI wrapper, `frontend/scripts/generate-frame-types.mjs`, since openapi-typescript requires a genuine OpenAPI document). `web/api/hosts.py` gained `KnownProviderType(str, Enum)` (fixed to the built-in provider set, not the live registry — FR-004a) and enum-typed `InstanceOut`/`SessionTargetOut` fields; new `ErrorEnvelope`/`HealthResponse`/`ReadinessResponse`/`MintPairingResponse`/`DetailResponse` response models declare what each route already returns (no serialized byte moves). `web/api/terminals.py`'s five ad-hoc WS control-frame dict literals are gone, replaced by `web/frames.py` models (`_handle_control` preserves its exact silent-drop behavior for malformed/unknown inbound frames). Three drift checks (`tests/unit/test_schema_drift.py` for REST + frame freshness against the Python app; `frontend/scripts/check-types-fresh.mjs` for the generated `.d.ts` files) fail the build with an actionable message — never skip — when a checked-in artifact goes stale; `frontend/src/api/client.ts` and `frontend/src/components/providerMeta.ts` now import/derive from the generated types instead of hand-declaring parallel copies (a schema-derived `Record<InstanceStatus/KnownProviderType, …>` makes a new enum member a compile error while keeping a runtime fallback for off-union values, FR-013a). No registry schema change; no new service runtime dependency. (020-openapi-type-generation)

## Project Structure

```text
src/remo_cli/              # Python CLI package (src layout, hatchling build)
├── __init__.py            # Version from importlib.metadata
├── __main__.py            # python -m remo_cli entry point
├── cli/                   # Click command layer (parsing only, no business logic)
│   ├── main.py            # Root CLI group; mounts one group per remo_cli.core.provider_registry.all_descriptors() — built-ins first, then `remo.providers` entry-point plugins in name order (027)
│   ├── plugins.py         # remo providers — lists every provider with its source (builtin / distribution version) and load status, incl. skipped plugins with reasons (027)
│   ├── ide.py             # remo ide [HOST] [-p] [--no-open] [--port] [--stop] [--logout] (032): foreground ssh -L forward to the host's door; one `_ask` confirm site; pre-connect steps and its upgrade offer through cli/preconnect.py; local hosts use a loopback door and no forward
│   ├── home.py            # remo home [--port] [--no-open] [--timeout] [--verbose] (042): foreground loopback launcher; Click wiring, lazy imports, exit summary of the forwards it owned; no remo_cli.web import
│   ├── shell.py           # remo shell — the post-resolution flow is the public connect_to_host() (shared with `remo resume`): preconnect.pre_connect() + preconnect.check_host_tools() + core/ssh.shell_connect(); tab_recorder() records the tab for every non-detach shell once ssh is about to run (028)
│   ├── preconnect.py      # the pre-connect steps shared by remo shell/resume/ide (#372): pre_connect() refuses a bad -L then auto-starts through core/start_consent (auto_start_host); check_host_tools() is the version check for EVERY host type with its upgrade offer (an added host with no `~/.remo-version` marker connects silently, FR-011); run_tools_upgrade() dispatches to the provider's update_entry() (delegates to upgrade()) or, for type="ssh", providers/added.configure() — unknown type raises (no silent no-op); upgrade_command_hint() names the exact command it will run; upgrade_tools_reporting() prints the one failure line shell and ide share. Not used by remo home or `remo ide --stop/--logout`
│   ├── resume.py          # remo resume [NAME] [-L …] [--forget|--forget-all] — reattach this tab's last project session; gathers identity/record/registry state (NAME resolved like `remo shell NAME`, HOST_SCOPED short names included, via known_hosts.find_remo_host_by_name), runs the lookup only when the decision needs it, prints exactly one line, refreshes the tab record on attach/menu, then connect_to_host(); Click wiring only (028)
│   ├── cp.py              # remo cp — upload/download via core/rsync.transfer(host_label=); a directory needs -r in both directions (037); `node/name:path` is remote only when `node/name` is a registered full name (else a local path); refuses an unsuitable local rsync before resolving the host (core/rsync.local_rsync)
│   ├── added.py           # remo add / remo remove / remo configure — provider-neutral SSH host registration (014) and configure (022)
│   ├── web.py             # remo web {serve,check,sync,push,status,adopt} — serve/check lazy-import remo_cli.web.* (NFR-008); sync/push/status/adopt use core/web_sync + core/web_adopt + core/web_drift only (adopt aliases push; push is the deprecated one-way force path — sync is the bi-directional merge)
│   ├── connector.py       # remo connector {enroll,expose,unexpose,attach,document,status,unenroll} — SSM connector, a preview (025, 037); Click wiring only, lazy imports, no remo_cli.web import
│   ├── projects.py        # remo projects {list,add,remove} HOST — any host's project index from anywhere (030); remo projects move NAME --to HOST and remo projects backups {list,remove} HOST (041); Click wiring only, lazy provider import
│   ├── inventory.py       # remo list [--json] [--offline] [--timeout] (039); also the registry-only host-name and cached project-name shell completers
│   ├── doctor.py          # remo doctor [NAME...] [--all] [--json] [--timeout] (039); exit 1 when a check fails
│   ├── jobs.py            # remo jobs {list,show,cancel} HOST — detached jobs (039); cancel confirms (--yes), end of input declines with exit 3
│   ├── _json.py           # json_command: the shared --json boundary — one document on stdout, {"error":{kind,message}} on a typed failure, exit code kept (039)
│   ├── self_update.py     # remo self-update [--check] [--yes] — Click wiring only; confirm/exit-code mapping via @provider_command (031)
│   ├── local.py           # remo local {setup,check,add,remove,list} — this machine as a host (029); Click wiring only, lazy provider import; check/setup --yes/--json (043: one document on stdout, provider output redirected to stderr)
│   └── providers/
│       └── factory.py     # build_provider_group(descriptor) generates create/destroy/upgrade/resize/list/info/sync/snapshot for every provider, plus tag (iff supports_managed_marker) and a host subgroup (iff host_commands non-empty) — the four hand-written per-provider CLI modules are gone
├── providers/             # Business logic (no Click imports); Provider Protocol (update_entry/teardown/probe/snapshot_*) + heterogeneous create/destroy/upgrade/resize/tag/extra verbs, all raising core/errors.py taxonomy errors (never sys.exit); update_entry delegates to upgrade
│   ├── ide.py             # `remo-host ide ...` calls and exit-status → typed-error mapping (032); no Click
│   ├── home.py            # `remo home` business logic (042): HomeService — inventory view with opaque target ids, launch jobs over the remo ide path, host start after consent, shutdown; no Click
│   ├── incus.py            # Incus provider implementation
│   ├── proxmox.py          # Proxmox provider implementation
│   ├── incus_descriptor.py    # metadata-only ProviderDescriptor declaration, no SDK imports
│   ├── proxmox_descriptor.py  # metadata-only ProviderDescriptor declaration, no SDK imports
│   ├── added.py            # Business logic for remo add / remo remove / remo configure — registration (014) + generic configure play (022)
│   ├── connector.py        # SSM connector business logic: launcher (attach), document, enroll/status/unenroll (025); prepare_enroll()/run_enroll(): install-pin origin gate + registration probe (037); change_exposure(): expose/unexpose one pair over SSH (#210)
│   ├── projects.py         # remo projects business logic: generic add/remove/list over any host via get_host_access + remo-host, upgrade-command advice on unsupported verbs (030)
│   ├── project_move.py     # remo projects move/backups business logic (041): resolve/detect the source, preflight both hosts (`move state`), stop → `move pack` piped into `move receive` through this process → compare manifests → install → retire with a re-check; reruns finish from host-side records; typed MoveInterruptedError naming the stage
│   ├── jobs.py             # remo jobs business logic: list/show/cancel over any host via get_host_access + remo-host jobs verbs; upgrade-command advice on hosts that predate them (039)
│   ├── self_update.py      # remo self-update business logic: run_self_update (+ detect_with_names for the switch-from-PyPI hint); runs the target release's own install.sh with the recorded set, guidance for pypi/source origins; injectable seams, typed errors (031)
│   ├── local.py            # remo local business logic: check_prerequisites (detect: bash >= 4, git, tmux >= 3.4, fzf…), offer_install (043: the one consent-gated install — one batch command, [y/N], EOF declines, --yes; re-detects after), setup (local_setup.yml, single `local` entry, no-op re-run; install_yes separate from assume_yes), add/remove/list via remo-host projects through LocalAccess (029)
│   ├── local_packages.py   # The local prerequisite catalog (043): package per manager (brew/apt/dnf/pacman) or advice, detect_manager, install_argv (documented command; -y/--noconfirm only under --yes; no sudo as root), hint_for, render_docs_table (docs/local.md is checked against it), run_install (argument list, foreground, no shell)
│   └── builtin.py         # register_builtins(): the two built-in descriptors (incus, proxmox) in fixed order — Hetzner and EC2 (formerly the built-in aws, #258) are the plugins/hetzner and plugins/ec2 distributions; called by provider_registry._ensure_discovered() before entry-point discovery (027)
├── core/                  # Shared utilities (no provider knowledge)
│   ├── ide.py             # Browser-editor client side (032): label/host-id/secret validators, origin + login URL, free-port choice, the `ssh -N -L 127.0.0.1:PORT:/door.sock` argv + `Forward`, door probe; never prints or logs the secret (no provider knowledge)
│   ├── home_security.py   # Home sign-in codes, sessions, per-run token, Host/Origin checks and secret redaction (042); stdlib only
│   ├── home_server.py     # Home's loopback ThreadingHTTPServer: closed route table, validation order, response headers, error envelopes (042); stdlib only
│   ├── home_forwards.py   # ForwardPool: one core.ide.Forward per host, bounded restarts on the same port, close_all() releases only what Home owns (042)
│   ├── home_assets/       # index.html, home.js, home.css — the static page (no inline script or style), shipped as package data (042)
│   ├── config.py          # REMO_HOME, paths, read-only registry accessor
│   ├── platform.py        # POSIX-only startup gate: is_supported_platform() + the WSL2 message cli/main.py exits on (no remo_cli imports — it runs before them)
│   ├── atomic_file.py     # atomic_write_text/atomic_write_json (same-dir temp + os.replace, temp unlinked on failure) + advisory_lock (sidecar flock, bounded wait, one-time ENOLCK/EOPNOTSUPP degrade) shared by every state-file writer (#244)
│   ├── errors.py          # ProviderError taxonomy (contracts/errors.md); single CLI translation boundary is factory.py's provider_command wrapper
│   ├── provider_registry.py  # ProviderDescriptor/OptionSpec/CommandSpec/ConnectionSpec/ArgumentSpec + shared OptionSpec catalog + register/get_descriptor/get_provider/all_descriptors/builtin_descriptors/descriptor_source/is_provider_type/temporary_registration; PROVIDER_API_VERSION; _ensure_discovered() = builtins then entry points (027); descriptor fields registry_legacy_keys/region_scoped_sync/sync_scope_description carry the last per-type facts out of core
│   ├── install_hint.py    # install_command(name) (the one `install.sh --with` / `uv sync --extra` remedy line) + missing_first_party_component(name) read from remo-cli's own Requires-Dist; cli/main.py's root group appends it to "No such command" for an uninstalled first-party plugin (#94); no provider names
│   ├── provider_plugins.py   # `remo.providers` entry-point discovery (stdlib importlib.metadata): one warning per broken plugin, first-wins duplicates, REMO_DISABLE_PROVIDER_PLUGINS, REMO_PROVIDER_API_VERSION handshake, PluginLoadRecord/plugin_load_records() for `remo providers` + `remo web check` (027)
│   ├── provider_protocol.py  # Provider Protocol (uniform entry-based surface: update_entry, teardown, probe, snapshot_create/restore/delete/list)
│   ├── lifecycle.py       # run_destroy(): guard → snapshot pre-cleanup → confirm → teardown → best-effort registry removal (the one destroy sequence; providers implement only teardown())
│   ├── diagnostics.py     # remo doctor checks (039): workstation (platform, install origin, tools, collections, plugins, registry, state-dir modes, completion) + per-host (reachable with ssh-error classification, tools drift + upgrade command, protocol, tmux, container engine, IDE, disk); sanitize() strips secrets; read-only, never a pre-connect hook
│   ├── inventory.py       # remo list core (039): collect_inventory() — concurrent, bounded (timeout + 2 s overall), read-only (capabilities + projects list only, never sessions list or a pre-connect hook); states reachable/unreachable/needs-upgrade/not-probed; <REMO_HOME>/inventory-cache.json (0600, atomic) for stale/offline projects and completion; billable from descriptor.cost_notice
│   ├── upgrade_plan.py    # --dry-run for remo configure / <provider> upgrade (039): UpgradePlan (current vs target host-tools version, --only/--skip, exact command, recovery note) from one bounded probe; runs nothing
│   ├── output.py          # Colored output, confirm(), Column/render_host_table (shared list-table renderer)
│   ├── validation.py      # Name, port, region, tool validation
│   ├── registry.py        # Registry v2 accessor: parse/serialize/validate/lock/migrate (registry.json + legacy known_hosts); parse AND serialize driven by descriptor.registry_fields (+ registry_legacy_keys), access-mode rules by ConnectionSpec.mode_field_aware, is_known_type() = ssh pseudo-type or any registered provider incl. plugins (KNOWN_TYPES literal gone, 027); an entry of an uninstalled type is preserved verbatim and warned, never dropped
│   ├── known_hosts.py     # Thin delegates onto registry.py (public API unchanged: get/save/remove/clear_known_hosts*); HOST_SCOPED short-name matching and display_name_for() driven by descriptor.name_format (models/host.py's display_name is a lazy shim onto it, 027); upgrade_command_for() is the one descriptor-driven "how to upgrade this host" spelling shared by remo shell/resume, the web console remediation and the configure guard (#243); no_hosts_message() lists one `remo <type> create` per installed provider; names no provider type (literal-gated since #221)
│   ├── host_access.py     # HostAccess seam: SshAccess (byte-identical to pre-029 ssh argv) vs LocalAccess (bash -c with the bash >= 4 from local.env, user's TTY, no tunnels); get_host_access(host) picks by type; no provider names (029)
│   ├── ssh.py             # build_ssh_base_cmd(), SSH options, terminal reset, timezone; SSM ProxyCommand construction lives behind descriptor.connection.proxy_hook (EC2 plugin: remo_provider_ec2.provider.ssh_proxy_hook), not hardcoded here; run_pre_connect_hook() runs descriptor.connection.pre_connect_hook before remo shell/resume connect (EC2: start a stopped instance) (#258); shell_connect(tab_key=) forwards REMO_TAB_KEY via SendEnv (028); -L: parse_tunnels()/TunnelSpec/check_local_port() (127.0.0.1 bind, ExitOnForwardFailure, unshared tunnel session: ControlPath=none) (037)
│   ├── start_consent.py   # One start decision shared by remo home and remo shell/ide/resume auto-start (#379): start_decision(host, confirmed=) → StartDecision(billable, startable, consent_required, cost_notice) from the descriptor (cost_notice, state_hook + pre_connect_hook); gate_start() raises ConsentRequiredError with consent_message() + the notice; CLI passes confirmed=True (naming the host is the request, no prompt), Home the page confirmation; notice_before_start(decision, host) → the cost notice the CLI prints on stderr before a start (billable + startable + state_hook "stopped" only; state queried only when billable and startable; owner decision 2026-12-21); no provider names
│   ├── stale_scripts.py   # Stale host-scripts warning: note_local_host() (LocalAccess.command_prefix/interactive_argv read ~/.remo-version, no extra process) and note_scripts_version(host, caps.host_tools_version) from capabilities answers remo ide / projects move already fetch; one stderr line per host per invocation naming both versions and upgrade_command_for(); releases/pre-releases only (dev/unknown/unparsable or newer scripts → silent); remo shell (mark_reported) and remo doctor (suppress) compare versions themselves
│   ├── attach.py          # build_attach_argv() — host-agnostic "ssh -tt … remo-host sessions attach" builder shared by web/terminal.py (now a thin wrapper) and the SSM connector launcher; no remo_cli.web import (025)
│   ├── connector.py       # SSM connector contract: TargetV1 codec, exposure gate (default deny), ErrorCode/format_error_line, ConnectorState, document loader (ships core/remo_attach_document.json), connector_attach_argv() (025); PREVIEW_NOTICE, release_predates_contract() (037)
│   ├── connector_exposure_edit.py # stdlib-only script piped to the connector's python3 by `remo connector expose/unexpose`: one pair added/removed in exposure.json (refuses unenrolled/invalid, atomic 0600 run-as-owned write, role-identical format) (#210)
│   ├── tab_identity.py    # Tab identity precedence (TMUX_PANE > WEZTERM_PANE > KITTY_WINDOW_ID > ITERM_SESSION_ID > TERM_SESSION_ID > WT_SESSION), derive_tab_key() HMAC → 32 hex, TAB_KEY_RE; pure, stdlib only (028)
│   ├── tab_records.py     # Workstation tab store under REMO_HOME: tab-records.json + tab-secret (0600) + lock sidecar; record/load/forget/forget_all/repoint (041), 30-day/500 prune, TabRecordError (028)
│   ├── project_move.py    # Project-move pure pieces (041): move id, HostMoveState/Manifest parsing, describe_difference(), decide_stage() over both hosts' state, MOVE_OPERATIONS; no I/O, no provider names
│   ├── resume.py          # decide_resume() (pure; the 11-row table), resume_message(), run_lookup()/is_project_live() with a 5 s BatchMode budget (run_lookup first warms the connection: warm_connection(), 30 s, #246/037); no Click, no provider literals (028)
│   ├── reconcile.py       # SyncScope/DiscoveredHost/build_plan/run_sync; DiscoveredHost.observed (frozenset[str] | None) + observed-aware merge_entry (closes #87 — a provider-filled default never clobbers a hand-edited registry value); SyncScope validation/scoping/describe() driven by descriptor name_format + region_scoped_sync + sync_scope_description, no provider literals at all (027)
│   ├── remo_host_client.py  # Versioned remo-host protocol client (shared by CLI + web); lookup_tab()/TabLookup/TabLookupUnsupported for `sessions lookup` (028); run_remo_host_words()/remo_host_command_words() for the move verbs (041)
│   ├── web_adopt.py       # Unified workstation push engine: run_push (adopt-or-resync), run_adopt alias, keyscan trust verify, authorized_keys authorize + best-effort revoke, verification-driven self-heal of `unchanged` instances that verify auth_failed (#122), --force, flap detection, push cache v3, --via tunnel (stdlib HTTP)
│   ├── web_drift.py       # Offline registry-vs-push-cache diff + shared out-of-date nudge (stdlib + core/models only; no web extra)
│   ├── web_sync.py        # `remo web sync` three-way merge engine + driver (base = push-cache v4 entries, PUT v3 base_generation, 409 re-merge retry; stdlib + core only) (023)
│   ├── ansible_runner.py  # Ansible playbook subprocess; build_configure_extra_vars() (timezone+tools+version, replaces 8 inline copies) and run_resize_playbook() (raises OperationFailedError on nonzero rc)
│   ├── snapshot.py        # Name generation/validation/table formatting; list_all_snapshots(type_name, lister) aggregates across a provider's registry slice (replaces 4 CLI-layer loops)
│   ├── completion.py      # Shell-completion layout/detect/install/staleness ($SHELL-based;
│   │                      #   drop-in file + one idempotent rc `source` line, never a `>>` dump)
│   ├── picker.py          # InquirerPy fuzzy picker
│   ├── rsync.py           # File transfer: rsync argv (-e quoting by rsync's own splitting rule, --no-recursive without -r, --no-owner/--no-group), skipped-directory errors, failure hints (037); local_rsync() probes `rsync --version` once per process: GNU >= 3.2.4 runs unchanged, 3.0.0–3.2.3 gets --protect-args, openrsync/older/unrecognised raise LocalRsyncError; RSYNC_OLD_ARGS is never passed on
│   ├── install_record.py  # <REMO_HOME>/install.json loader (InstallRecord, load_record) + detect_origin() (recorded/source/pypi/unknown via PEP 610); stdlib only (031)
│   └── version.py         # Version check, passive update notification (origin-aware; GitHub release lookup for recorded installs, 031)
├── web/                    # remo-web service — FastAPI; optional `web` extra, lazily imported
│   ├── app.py               # FastAPI factory: routers, Host/Origin+CSP middleware, serves built SPA
│   ├── config.py             # WebSettings (REMO_WEB_* env vars incl. api_token, see docs/web-session-interface.md)
│   ├── state.py              # ConfigurationState detection (unconfigured/adopted/mount_configured/broken) + service identity generation
│   ├── discovery.py          # Concurrent per-instance discovery via remo-host + SSH
│   ├── ssh_master.py         # Per-instance SSH ControlMaster lifecycle
│   ├── terminal.py           # PTY + `ssh -tt … remo-host sessions attach`, resize/backpressure
│   ├── terminal_registry.py  # Terminal lifecycle, global/per-client caps (32/16 default)
│   ├── frames.py              # remo-terminal.v1 control-frame Pydantic models (resize/ping/ready/exit/error/pong) + InboundFrame/OutboundFrame discriminated unions
│   ├── tokens.py              # Single-use, 30s-TTL WS terminal tokens
│   ├── health.py              # GET /api/v1/health, /api/v1/ready
│   ├── mirror_meta.py         # Mirror-identity marker accessor (read_mirror_meta/record_change): generation + last_push + last_change, shared by setup + registry-admin writers (023)
│   ├── trust_store.py         # Service known_hosts helpers: line validation, atomic writes, per-instance set/remove slices (023)
│   ├── jobs.py                # CliJobRunner — detached, restart-surviving `remo` CLI subprocess jobs under <REMO_HOME>/web-jobs (023)
│   ├── check.py               # `remo web check` diagnostic
│   ├── logging_config.py      # Secret/token/proxy-command redaction in logs
│   ├── models.py               # Service-only entities: TerminalAttachment, WsToken, SshMaster
│   ├── operator_auth.py        # Pluggable operator-authentication seam gating pairing-code minting (forward-auth header today; OIDC deferred)
│   ├── pairing.py              # In-memory, single-live, TTL'd pairing-code session manager replacing the static setup API token
│   └── api/
│       ├── hosts.py            # GET /api/v1/hosts, /sessions, /hosts/{id}/stats (ungated, TTL-coalesced), POST /discovery/refresh; shared remo-host call plumbing
│       ├── gating.py           # Shared dormant-404 gate for flag-guarded admin routers (one 404 shape, one operator-auth check)
│       ├── host_admin.py       # Gated maintenance API (REMO_WEB_HOST_ADMIN, dormant-404 like /setup): project clone/delete/rebuild + job polling
│       ├── registry_admin.py   # Gated registry-admin API (REMO_WEB_REGISTRY_ADMIN, dormant-404): add/remove/configure SSH hosts via the embedded CLI + job polling (023)
│       ├── setup.py            # Pairing-gated /api/v1/setup/{status,identity,registry,verify,end} (011-web-adopt; `end` added by #158)
│       ├── terminals.py        # POST/GET/DELETE /api/v1/terminals, WS /api/v1/terminals/{id}
│       └── pairing.py          # POST /api/v1/pairing/{mint,end} — operator-auth-gated pairing-code control plane, outside the dormant setup router
└── models/
    ├── host.py             # KnownHost dataclass
    ├── snapshot.py         # Cross-provider snapshot model
    ├── capability.py       # RemoteCapability (remo-host capabilities; additive host_kind, 030; additive tmux, 033)
    ├── host_info.py        # HostInfo: parsed ~/.local/state/remo/host-info record (host_kind, menu_command, installed_by, multiplexer) read by the pre-connect probe (030)
    ├── session_target.py   # SessionTarget (opaque id, session/devcontainer state; `zellij_state` keeps its name, 033)
    ├── host_stats.py       # HostStats/DiskUsage/TempReading (remo-host host stats snapshot; tolerant from_dict)
    ├── host_job.py         # JobRef/JobState/JobStatus (detached clone/rebuild jobs)
    ├── detached_job.py     # DetachedJob for remo jobs (039): wire state + derived status (running/succeeded/failed/cancelled/interrupted); JobStatus left as the web console's
    └── discovery.py        # DiscoverySnapshot + typed InstanceStatus

frontend/                  # remo-web browser SPA (Vite + React + TypeScript)
├── src/
│   ├── api/client.ts        # REST + WS terminal client (remo-terminal.v1 subprotocol)
│   ├── components/          # Dashboard, InstanceGroup, TargetCard, GridView, TabView, TerminalCard
│   │                        #   + masterLayout.ts (pure pane geometry: uniform grid + master/stack tiling)
│   │                        #   + HostDetailPage.tsx (full-screen host overlay: live stats strip, projects
│   │                        #   table, host-admin-gated clone/rebuild/delete + capability nudge) with
│   │                        #   HostShellPanel.tsx (TerminalConnection host_shell origin + renderer + fitLoop,
│   │                        #   NOT a TerminalCard), JobProgressPanel.tsx (2s job poll, log tail, refresh on
│   │                        #   terminal state), RebuildConfirmDialog.tsx / DeleteProjectDialog.tsx (consent ladder)
│   ├── state/                # discovery.ts, workspace.ts (layout persisted to localStorage), settings.ts (display prefs: site light/dark mode, accent, fonts, terminal theme + per-target overrides)
│   │                        #   + hostStats.ts (useHostStats: 5s poll, visibility pause/resume,
│   │                        #   stops + surfaces the nudge on a 409 unsupported_host_tools)
│   │                        #   + diagnostics.ts (read-only snapshot: pane registry + `window.__remo.diagnostics()`;
│   │                        #   redaction contract — no buffer text, no ws_token, no socket url/protocol)
│   ├── terminal/              # RendererAdapter (seam), XtermRenderer (the one engine), TerminalConnection, keymap
│   │                        #   + fitLoop.ts (the container->emulator->PTY fit, extracted so the
│   │                        #   browser geometry suite drives the shipped code and not a copy)
│   └── theme/                 # tokens.css (light-dark() palette, one pair per token), fonts.ts, terminalThemes.ts (8 terminal color schemes: a token-derived Remo Dark/Light pair the default 'auto' selection tracks, plus 6 curated third-party)
└── tests/
    ├── e2e/               # Playwright console suite — needs a live `remo web serve` (REMO_E2E_BASE_URL)
    └── geometry/          # Playwright terminal-geometry suite — no backend, gates CI
        └── harness/       # Vite fixture mounting the REAL TerminalCard + paneLayout

plugins/                   # First-party provider plugins: uv workspace members, each its own distribution
├── ec2/                   # remo-provider-ec2 — the former built-in `aws` (#258); installed by `remo-cli[ec2]`.
│   │                      #   Same layout as hetzner/ below: descriptor.py (type `ec2`, legacy_type_names +
│   │                      #   deprecated_cli_aliases = ("aws",)), provider.py (boto3; SSM proxy_hook +
│   │                      #   pre_connect_hook auto-start), ansible/ (aws_*.yml, roles/aws_server, aws_*
│   │                      #   group_vars, requirements.yml: amazon.aws + community.aws), tests/
│   ├── pyproject.toml     # own version + wheel; depends on remo-cli and boto3
│   └── src/remo_provider_ec2/
└── hetzner/               # remo-provider-hetzner — installed by `remo-cli[hetzner]`, found via the
    │                      #   `remo.providers` entry point like any third-party plugin
    ├── pyproject.toml     # own version + wheel; depends on remo-cli and hcloud (the hetzner.hcloud
    │                      #   collection's consumer); never in remo-cli's own dependencies
    ├── src/remo_provider_hetzner/
    │   ├── descriptor.py  # metadata-only ProviderDescriptor (the entry point's object) + REMO_PROVIDER_API_VERSION
    │   ├── provider.py    # Hetzner Cloud business logic; PLAYBOOK_DIR → run_playbook(playbook_dir=)
    │   └── ansible/       # hetzner_*.yml, roles/hetzner_server, group_vars/all.yml (hetzner_* defaults),
    │                      #   requirements.yml (hetzner.hcloud). Every play loads remo's shared defaults
    │                      #   via vars_files "{{ remo_core_ansible_dir }}/group_vars/all.yml" and remo's
    │                      #   shared tasks via "{{ remo_core_ansible_dir }}/tasks/…"
    └── tests/             # the plugin's own suite (unit/, cli/, ansible/) — run with the plugin installed

docker/                    # remo-web container packaging (010-web-session-interface, US4)
├── Dockerfile               # multi-stage: frontend build -> wheel build (remo-cli + every plugins/* wheel) -> slim Python runtime
├── bake_collections.py      # build-time: installs remo's + each installed plugin's Galaxy collections, writes their markers to /app/collections-seed
├── entrypoint.sh             # seeds the baked collections markers, `remo web check` gate, then `exec remo web serve`
└── compose.example.yml       # Home-lab Compose example (RO mounts, tmpfs, hardening flags)

ansible/                   # Ansible playbooks (invoked by Python via subprocess)
├── roles/
│   ├── incus_bootstrap/
│   ├── nested_docker/     # Hosts whose kernel refuses NESTED overlayfs mounts (OrbStack): a
│   │   │                  #   native-snapshotter buildx builder + a devcontainer shim (#160/#171).
│   │   │                  #   Gated on group_vars' docker_nested_overlayfs; no-op elsewhere
│   │   └── templates/
│   │       └── devcontainer-shim.sh.j2  # /usr/local/bin/devcontainer: picks DOCKER_BUILDKIT /
│   │                                    #   COMPOSE_BAKE / updateUID per project, per invocation
│   ├── ssm_connector/     # SSM connector (025): install/register SSM Agent, run-as user, pinned
│   │   │                  #   remo, private registry/exposure/identity, exposed-host key trust
│   │   └── tasks/
│   │       └── scan_and_trust_host_key.yml  # trust-on-first-enrollment per exposed host
│   ├── deacon/            # Pinned deacon devcontainer runtime (default for new hosts since 026)
│   ├── ide/               # browser editor host parts (032): pinned code-server + Caddy (SHA-256 verified before unpacking; pins committed, code-server's not yet compared with the publisher's), files/remo_ide_door.py (the door's login, cookie and Host/Origin checks), files/remo_ide_bridge.py (macOS-local relay: unix socket → fixed `exec` command), files/remo-terminals/ (terminal-panel extension, packed offline by files/pack_vsix.py), templates/Caddyfile.j2 (unix-socket door; `Caddyfile.loopback` for local hosts); included by user_setup, `--only ide`, and `local_setup.yml`
│   ├── tmux/              # remo's own static tmux (033; replaces roles/zellij): defaults (release + SHA-256 pins, verified before unpacking), host build + container-tools folder, prune, templates/remo-term.sh.j2 (POSIX sh, every terminal verb) + tmux.conf.j2 (only `Ctrl ]` reserved; one status row)
│   └── user_setup/
│       ├── tasks/
│       │   └── host_scripts.yml  # The script-render tasks shared by remote hosts and `remo local setup` (parametrized by remo_scripts_home; owner omitted when remo_local_install); includes remo-lib (029)
│       └── templates/
│           ├── remo-lib.sh.j2        # Per-host project index resolver (projects.tsv) + macOS-portability helpers + tmux helpers (`remo_host_term`, `remo_container_term`, `remo_tmux_socket_dir`) + `remo_stop_rule_check` + project-move file list/manifest helpers (`remo_move_*`, 041), sourced by every script (029, 033)
│           ├── remo-session-shell.sh.j2  # `--project NAME [--exec CMD]`: brings the devcontainer up (read-only tools mount on create, tar stream into a running one), runs `remo-term view` INSIDE it, then the stop rule; a plain project runs it on the host (029, 033)
│           ├── remo-ide.sh.j2        # `remo-ide` (032): host launcher behind `remo-host ide {list,status,enable,open,stop,logout}` (+ internal `forget`, `launch`); starts the door and one editor per project exactly once, private 0700 state under ~/.local/state/remo/ide, host editor-tree clean-up, idle stop 1800 s; every host-side run of workspace content goes through `remo_prepare_runtime`. The FR-031 mounts are added on every `up` by `remo_up_mounts` in remo-lib.sh.j2
│           └── remo-host.sh.j2   # Versioned `remo-host` command (additive `move {state,stop,pack,manifest,receive,discard,install,retire}` + `backups {list,delete}`, 041; capabilities incl. `tmux`/`terminals.*`; sessions list adds `terminals` and runs the stop rule for containers with none left; projects.rebuild advertised for the reference CLI and deacon; internal unadvertised `sessions record` for per-tab resume records, 028)
├── tasks/
│   ├── cloud_host_key_bootstrap.yml  # new EC2/Hetzner hosts: a one-time ECDSA host key for cloud-init user data (docs/ssh-host-trust.md)
│   ├── cloud_host_key_pin.yml  # pins that one-time key as `remo-bootstrap` right after create
│   ├── cloud_host_key_promote.yml  # over the first verified connection: pin the host's own Ed25519 key, retire the bootstrap key, drop its pin
│   ├── cloud_host_key_pins.py  # locked in-place known_hosts edits for the three steps above
│   ├── multiplexer_switch_probe.yml  # live Zellij sessions of projects defer the switch to tmux; sets remo_switch_deferred (033)
│   ├── multiplexer_switch_deferred.yml  # the deferral warning, included only when deferred
│   └── resolve_devcontainer_runtime.yml  # `auto` → effective runtime: explicit > marker > legacy CLI > nested-overlayfs > deacon (026)
├── incus_bootstrap.yml
├── local_setup.yml        # `remo local setup` (029): localhost, connection local, become false, no rc-file edits; renders host_scripts.yml into $HOME
├── ssh_configure.yml      # Generic configure play for `remo add` hosts (022): maps remo_ssh_*
│                          #   -> ansible_port/ansible_ssh_private_key_file, binds remo_user to the
│                          #   registered account, reuses tasks/configure_dev_tools.yml
├── ssm_connector_enroll.yml    # SSM connector (025): 3 plays — role ssm_connector, then
│                                #   ansible.posix.authorized_key on every exposed host
├── ssm_connector_unenroll.yml  # SSM connector (025): stop/disable agent, remove local state
└── requirements.yml

scripts/                   # Repo-root utility scripts (not part of the installed package)
├── export_openapi.py        # Exports frontend/src/api/generated/{openapi.json,terminal-frames.json} (feature 020)
├── release_manifest.py      # Release manifest `generate`/`verify` (stdlib): the wheel set + SHA-256 + URLs every GitHub release carries and install.sh reads (031)
├── tmux/                    # remo's own static tmux (033): build.sh (musl, in a digest-pinned Alpine image) + sources.sha256 (source-tarball digests, checked before unpacking) + licenses/musl-COPYRIGHT (musl is linked statically); built by .github/workflows/tmux-build.yml, published as the non-latest release `tmux-<version>-r<N>`
├── check_plugin_wheels.sh   # Proves `remo.providers` discovery on BUILT wheels (fixture + hetzner + ec2 plugins; remo-cli alone has no boto3/hcloud; legacy aws entry migration; install size, #222/#258); CI + dev-build
└── palette-check.sh         # Prints every ANSI colour x normal/bold/dim/bright in a live terminal — audits a theme's legibility where contrast maths can't

pyproject.toml             # Build config, dependencies (incl. `web` extra), console_scripts entry point
```

## Ansible Standards (Constitution Principle V)

### Variable Access - CRITICAL

**NEVER** access registered variable attributes directly. **ALWAYS** use `| default()` filters:

```yaml
# WRONG - will fail if task was skipped
when: my_result.rc == 0
msg: "{{ my_result.stdout }}"

# CORRECT - safe for skipped tasks
when: my_result.rc | default(1) == 0
msg: "{{ my_result.stdout | default('N/A') }}"
```

### Facts and apt sources (forward-compatible with later ansible-core)

- Read facts only as `ansible_facts['os_family']`, never as a top-level fact variable: ansible-core 2.24 stops injecting those by default, and `ansible/ansible.cfg` already sets `inject_facts_as_vars = False`. Magic/connection variables (`ansible_host`, `ansible_user`, `ansible_become`, ...) are unaffected.
- Add apt repositories with `ansible.builtin.deb822_repository` (needs `python3-debian` on the host), never `apt_repository` (removed in ansible-core 2.25); a role that used to write a one-line `.list` file deletes it first. `tests/unit/test_ansible_deprecations.py` enforces both.

### Ansible Pre-Commit Checklist

Before committing Ansible code (the repo-wide checklist is under [Quality Gates](#quality-gates)):

1. Grep for unsafe patterns: `grep -r '\.rc ==' ansible/` and `grep -r '\.stdout' ansible/`
2. Verify all matches use `| default()`
3. Test playbook on fresh system AND system with existing state
4. Update README if behavior changed

### Safe Task Registration Pattern

```yaml
- name: Check something
  ansible.builtin.command: some_command
  register: check_result
  changed_when: false
  failed_when: false
  when: some_condition

- name: Use the result safely
  ansible.builtin.debug:
    msg: "Result: {{ check_result.stdout | default('skipped') }}"
  when: check_result.stdout is defined
```

## Commands

```bash
# Development setup
uv sync --all-extras              # Install with all optional deps + dev tools
uv sync --extra web               # Install with web service (FastAPI/Uvicorn) only

# Verify installation
uv run remo --version
uv run remo --help
uv run remo providers             # every provider + source (builtin / distribution) + plugin load status (027)
REMO_DISABLE_PROVIDER_PLUGINS=1 uv run remo --help   # built-ins only (diagnostic escape hatch)

# Run tests — core and each plugin separately, as CI does
uv sync --all-extras --no-extra hetzner --no-extra ec2 && uv run --no-sync pytest   # core suite, no plugin installed
uv sync --all-extras && uv run --no-sync pytest plugins/hetzner/tests  # the Hetzner plugin's suite
uv sync --all-extras && uv run --no-sync pytest plugins/ec2/tests      # the EC2 plugin's suite
scripts/check_plugin_wheels.sh dist   # after `uv build --wheel --all-packages -o dist`

# Type checking, linting and formatting
uv run mypy src/remo_cli
uv run ruff check src/remo_cli scripts/release_manifest.py scripts/release_integrity.py
uv run ruff format --check --exclude src/remo_cli/web \
  src/remo_cli scripts/release_manifest.py scripts/release_integrity.py
uv run ruff format --check plugins/hetzner plugins/ec2   # CI-enforced for the plugins (src + tests)

# Regenerate the console's generated API/frame types (feature 020) after a service
# model or control-frame change; see docs/maintaining-generated-types.md
uv run python scripts/export_openapi.py     # openapi.json + terminal-frames.json
cd frontend && npm run generate:types        # schema.d.ts + terminal-frames.d.ts
cd frontend && npm run check:types-fresh     # drift check B/C-node (no write)
uv run pytest tests/unit/test_schema_drift.py  # drift check A/C-python (no write)

# Provider-neutral SSH registration
uv run remo add NAME [user@]host[:port]   # remo add — register any SSH-reachable environment
uv run remo remove NAME                   # remo remove — deregister (local registry only)

# This machine as a host — no SSH, no VM (029, docs/local.md)
uv run remo local check [--yes] [--json] # detect prerequisites; offers to install missing ones (asks first)
uv run remo local setup [--name N] [--projects-dir DIR]   # install scripts under ~/.local, register the `local` host
uv run remo local add PATH [--name N]     # add an existing checkout in place
uv run remo local remove NAME             # drop it from the list (files untouched)
uv run remo local list

# Move a project between hosts, keeping uncommitted work; the source keeps a backup (041, docs/moving-projects.md)
uv run remo projects move NAME --to HOST [--from HOST] [--path P] [--include-ignored] [--delete-source] [--yes] [--json]
uv run remo projects backups list HOST [--json]
uv run remo projects backups remove HOST ID [--yes]

# Shell completion
uv run remo completion bash               # remo completion {bash,zsh,fish} — print activation script

# Web service (requires the `web` extra)
uv run remo web check             # Validate registry/SSH/runtime-dir/reachability
uv run remo web serve             # Run the browser terminal broker locally
uv run remo web sync URL          # Bi-directional registry sync with a deployment (023)

# SSM connector (preview) — reach an exposed project through AWS Systems Manager (025, docs/ssm-connector.md; transports: docs/transports.md)
uv run remo connector enroll NAME --activation-id ID --region REGION --expose HOST/PROJECT
uv run remo connector attach -- TARGET    # invoked by the remo-attach session document only
uv run remo connector document            # print the shipped remo-attach session document
uv run remo connector expose NAME HOST/PROJECT [--json]    # add one pair, no re-enrollment (#210)
uv run remo connector unexpose NAME HOST/PROJECT [--json]  # remove one pair
uv run remo connector status NAME
uv run remo connector unenroll NAME [--purge] [--yes]

# Pre-release testing, off-index (Constitution IX) — remo is never uploaded to PyPI
uvx --from git+https://github.com/get2knowio/remo@BRANCH remo --help  # Tier 1, zero footprint
uv tool install git+https://github.com/get2knowio/remo@BRANCH         # Tier 1, daily-drive the branch
uv tool install "remo-cli[web] @ git+https://github.com/get2knowio/remo@BRANCH"  # with extras
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh | bash  # back to the released build

# install.sh is the one install path for every release (031): it reads the release's
# manifest.json from GitHub Releases, sha256-verifies the wheels and installs them in one
# uv/pipx command. Stable and RC differ only in which manifest. It is the only install
# channel: no remo build is ever uploaded to PyPI (Constitution IX). `--with` takes `web` and any plugin in the manifest (ec2, hetzner).
# Picks uv, or pipx when that is what is already installed; never bare pip
# (PEP 668). Refuses Git Bash/MSYS2/Cygwin before installing anything.
curl -fsSL https://raw.githubusercontent.com/get2knowio/remo/main/install.sh | bash
# URLs in full, never elided: an elided one cannot be pasted.
INSTALL_URL=https://raw.githubusercontent.com/get2knowio/remo/main/install.sh
curl -fsSL "$INSTALL_URL" | bash -s -- --prerelease            # newest GitHub pre-release
curl -fsSL "$INSTALL_URL" | bash -s -- --prerelease 4.4.0rc3   # a specific one
curl -fsSL "$INSTALL_URL" | bash -s -- --with ec2,web          # stable + EC2 plugin + web console
curl -fsSL "$INSTALL_URL" | bash -s -- --prerelease 5.0.0rc1 --with ec2   # RC with a plugin
curl -fsSL "$INSTALL_URL" | bash -s -- --without web           # additive re-runs; this drops one
uv run remo self-update [--check] [--yes]  # move a recorded install to the newest release on its channel
curl -fsSL "$INSTALL_URL" | bash -s -- --prerelease --dry-run  # print the command, change nothing
REMO_VERSION=4.4.0rc3 curl -fsSL "$INSTALL_URL" | bash         # env twin of --version
# Flag spelling, env-var names and grep/sed release resolution are kept in
# parity with try-hola/hola's cli-install.sh; `--pre-release` stays an alias.

# Tier 2 — the real wheel, built in clean CI. Two shapes, and the difference is
# whether the artifact can later be promoted to a release as-is:
gh workflow run dev-build.yml                                         # dev build: X.Y.Z.devN+g<sha>,
                                                                      #   un-uploadable, validation only
gh workflow run dev-build.yml -f version=X.Y.ZrcN                     # RC: canonical, no local segment,
                                                                      #   so it stays promotable
gh workflow run dev-build.yml -f version=X.Y.ZrcN -f prerelease=true  # GitHub pre-release (tag rc-<ver>)
                                                                      #   + remo-web:<ver> image (image=true is the DEFAULT)
gh workflow run dev-build.yml -f version=X.Y.ZrcN -f prerelease=true -f image=false  # CLI-only RC, skips the arm64 build
gh workflow run rc-image.yml -f version=X.Y.ZrcN                      # image only, for an existing rc-<ver> tag

# Install a run artifact (needs gh auth on that machine):
gh run download <run-id> -R get2knowio/remo -n remo-wheel -D ./dl
uv tool install --force "remo-cli[web] @ ./dl/remo_cli-<version>-py3-none-any.whl"

# Install from the GitHub pre-release (no gh auth needed anywhere):
uv tool install --force "remo-cli[web] @ https://github.com/get2knowio/remo/releases/\
download/rc-<version>/remo_cli-<version>-py3-none-any.whl"

# Frontend (requires Node; see frontend/package.json)
cd frontend && npm ci
npm run build                     # tsc -b && vite build -> frontend/dist
npm run lint                      # tsc --noEmit + ESLint (typescript-eslint, react-hooks; 0 warnings)
npm run test                      # Vitest unit/component suite (jsdom, no backend)
npm run test:geometry             # Playwright terminal-geometry suite (no backend; serves its own
                                  #   fixture. jsdom has no layout engine, so this is the only place
                                  #   the terminal grid is checked against the box that clips it)
npm run test:e2e                  # Playwright (needs REMO_E2E_BASE_URL -> live remo web serve)
```

## Architecture

### System layers

| Layer | Path | Depends on |
|-------|------|------------|
| Browser console (React/TS SPA) | `frontend/` | The web service's **generated** types only |
| Web service (FastAPI, optional `web` extra) | `src/remo_cli/web/` | `core/`, `models/`, `providers/` (catches `ProviderError` directly) |
| CLI package (Python) | `src/remo_cli/{cli,providers,core,models}/` | Ansible via subprocess |
| Configuration (Ansible roles) | `ansible/` | — |

The service is an optional extra: `remo --help` and every non-web command work
without it installed, and web imports are lazy (NFR-008).

### Python package (three layers, one-way)

- **cli/** → Click commands, argument parsing only. No business logic.
- **providers/** → Business logic. No Click imports. No `sys.exit`. Called by cli layer.
- **core/** → Shared utilities. No provider knowledge. Used by both layers.

`tests/unit/test_architecture.py` enforces this with zero-tolerance (empty)
allowlists: no `sys.exit` in `providers/`, and no `cli/` reach-ins to a
`providers/` module's private helpers.

Provider-varying behavior lives behind a `ProviderDescriptor` field or hook —
never a `host.type` string literal in `core/`. EC2's SSM `ProxyCommand` is the
worked example: it sits in the ec2 plugin's `remo_provider_ec2/provider.py:ssh_proxy_hook`, reached via
`descriptor.connection.proxy_hook`; starting a stopped instance before
`remo shell`/`remo resume` connect is `descriptor.connection.pre_connect_hook`
(`remo_provider_ec2/provider.py:auto_start_aws_if_stopped`). Both are public plugin API
(`docs/provider-plugins.md#connection-hooks`).

Failures raise the `core/errors.py` taxonomy (`MissingDependencyError`,
`PreconditionError`, `OperationFailedError`, `UserAbortedError`).
`cli/providers/factory.py`'s `provider_command` wrapper is the *only*
exception-to-exit-code boundary: `0` success, `1` failure, `3` user-aborted.

Provider implementation modules are lazily imported by `core/provider_registry.get_provider()`; an `ImportError` during that import becomes a `MissingDependencyError` naming `descriptor.sdk_extra` (e.g. "ec2") and the `uv sync --extra <name>` install command; the mechanism is exercised by third-party providers that do have an optional SDK. Neither cloud provider is a built-in any more: Hetzner and EC2 are the `remo-provider-hetzner` and `remo-provider-ec2` distributions in `plugins/` (uv workspace members, installed by `remo-cli[hetzner]` / `remo-cli[ec2]`), so `hcloud` and `boto3` are those plugins' dependencies, not remo-cli's (#258 subsumes #94).

## Quality Gates

These run in CI and must pass before merge. None may be skipped, `xfail`ed, or
made conditional to get a build green — fix the code or amend the gate by PR.

| Gate | Command | Enforces |
|------|---------|----------|
| Tests (3.13/3.14/3.15) | `uv run pytest` (core only: synced with `--no-extra hetzner --no-extra ec2`) | Principles III, VI, VII |
| Hetzner plugin (3.13/3.14/3.15) | `uv run pytest plugins/hetzner/tests` + ruff/mypy on `plugins/hetzner/src` | Principles II, VI |
| EC2 plugin (3.13/3.14/3.15) | `uv run pytest plugins/ec2/tests` + ruff/mypy on `plugins/ec2/src` | Principles II, VI |
| Architecture | `uv run pytest tests/unit/test_architecture.py` | Principle I |
| Docs structure | `uv run pytest tests/unit/test_docs_structure.py` | Principle VIII |
| Schema drift (Python) | `uv run pytest tests/unit/test_schema_drift.py` | Principle IV |
| Schema drift (Node) | `cd frontend && npm run check:types-fresh` | Principle IV |
| Lint & Types | Ruff lint, Ruff formatting (active CLI and release tools), and mypy | Code Style |
| Frontend | `cd frontend && npm run lint && npm run test && npm run build` | Code Style |
| Browser geometry | `cd frontend && npm run test:geometry` | Terminal grid fits its box (jsdom cannot check this) |
| Host scripts (macOS) | `host-scripts-macos` job: Homebrew bash + tmux + fzf, host-script tests on `macos-latest` | Host scripts run on BSD userland (029) |
| Fish completion | `./tests/integration/fish_completion.sh` | Principle VI (completion runs, not just reads) |
| Real sshd (037) | part of the core `Tests` job: `tests/integration/test_transport_*.py` + `test_resume_slow_connect.py` against a loopback OpenSSH server; the job installs `openssh-server rsync` and sets `REMO_REQUIRE_SSHD_FIXTURE=1`, so a missing tool fails instead of skipping | Principle VI (forwarding, copy and resume proven against a real server) |
| Packaging | wheel install smoke + `scripts/check_plugin_wheels.sh` on the built wheels, Docker amd64+arm64 | Distribution integrity |
| Security | CodeQL, dependency review | Supply chain |

Provider smoke tests (`smoke-test.yml`) are deliberately **not** in that table —
they are not all merge gates, because they provision real instances and what runs
when is a cost decision:

| Trigger | Providers | Cost |
|---------|-----------|------|
| pull request | `incus` only | runner minutes (local container) |
| push to `main`, weekly cron | `aws` (the ec2 plugin) + `hetzner` + `incus` | aws/hetzner are billable |
| `workflow_dispatch` | whichever `provider` is chosen | as chosen |

So a PR still proves the real create → configure → destroy path, for free, while
the billable providers validate `main` right after merge. Paths exclude
`src/remo_cli/web/**` — the web service has no part in provisioning.
`tests/unit/test_smoke_test_scope.py` pins the split; the asymmetry between the
jobs is intentional and must not be "made consistent".

`ruff` and `mypy` share the one `Lint & Types` job. That job must keep
installing the `web` extra (`uv sync --all-extras`): with
`ignore_missing_imports = true`, an uninstalled FastAPI/pydantic would degrade
every `src/remo_cli/web/` module to `Any` and leave the type gate passing while
checking nothing.

### Pre-release testing (Principle IX)

No remo build — stable, RC or plugin — is ever uploaded to PyPI or TestPyPI.
Every release is a GitHub release carrying the wheels, `manifest.json` and
attestations, installed by `install.sh`; the GHCR `remo-web` image is the only
other published artifact. Everything before a stable release flows off-index,
escalating only as needed: **Tier 1** git refs (`uvx --from git+…`,
`uv tool install git+…`) for the inner loop, **Tier 2** the real wheel built by
`dev-build.yml` — mandatory for any change to packaging surfaces (entry points,
extras, package data, build config), since Tier 1 exercises the sdist path and
not the wheel that ships. Non-final versions are PEP 440 pre-release/dev forms;
dev builds carry a `+g<sha>` local segment that no release (and no public
index) accepts, so a dev build can never be promoted. An **RC is different**: `dev-build.yml` stamps an explicit
`X.Y.ZrcN` verbatim with *no* local segment, precisely so the artifact stays
promotable — promotion releases the *identical* validated wheel, never a
rebuild. With `-f prerelease=true` that same wheel is attached to a GitHub
pre-release under an `rc-<version>` tag (never `v*`, which would trigger
`release.yml` and its stable GitHub release + GHCR `latest` image), giving a plain URL that installs
without `gh` auth. That same run also publishes
`ghcr.io/get2knowio/remo-web:<version>` — the deployable half of an RC, for
Compose-based installs such as a Hola catalog channel — tagged only by its
exact version, never `latest`. That is the default (`image=true`), because a
wheel without its image is a partial artifact and the pre-release does not say
which half you have; pass `-f image=false` for a CLI-only RC to skip the
emulated arm64 build, or run `rc-image.yml` alone to backfill an image for an
existing `rc-<version>` tag. `v*` tags come only from release-please. Principle
IX has no CI row of its own — it is enforced by the `release` skill's
validation gate (which also requires explicit approval before the release PR
is merged or any tag pushed), by that unremovable local segment, by review, and
by `tests/unit/test_release_workflows.py`, which fails if any workflow uses a
PyPI publish action or a `pypi` environment; name the tier that validated a packaging change in the
PR description.

### Repo-wide pre-commit checklist

1. **Layer boundaries** — no Click in `providers/`, no provider names in `core/`, no `sys.exit` in `providers/`.
2. **Variable safety (Ansible)** — grep for `.rc ==` and `.stdout` without `| default`.
3. **Conditional coverage** — every branch touched has both sides exercised.
4. **Regeneration** — a service model or WS frame change regenerates and commits all four artifacts.
5. **Documentation sync** — `README.md`, `docs/*.md`, and the structure diagrams above match the change.
6. **Idempotency** — the mutating path runs twice; the second run is a no-op.

## Code Style

- Python: Type hints, `from __future__ import annotations`, no docstrings on obvious methods.
  Docstrings explain *why*, and cite the spec/contract they implement when one exists.
- Web service: every route declares a response model; a route returning a `Response`
  subclass must still construct that model (FastAPI skips `response_model` otherwise).
  Closed domains are enums; open wire fields are `KnownEnum | str`. Enums exported into
  the OpenAPI artifact are fixed at their declared set, never derived from a live registry.
- Frontend: service-shaped types come from `src/api/generated/`; console-owned shapes may be
  hand-written and are commented as such. Presentation maps key off a generated union via
  `Record<GeneratedUnion, …>` so a new member is a compile error — while keeping the runtime
  fallback for off-union values (deleting that fallback is a defect, not a cleanup).
- Generated artifacts (`openapi.json`, `terminal-frames.json`, `schema.d.ts`,
  `terminal-frames.d.ts`) are checked in but never hand-edited. See
  `docs/maintaining-generated-types.md`.
- Ansible 2.14+ / YAML: Follow standard conventions plus Constitution principles

## Recent Changes
- 043-local-prereq-install: `remo local check [--yes] [--json]` and `remo local setup [--yes] [--json]` now offer to install missing or too-old prerequisites, always asking first. **Catalog**: `providers/local_packages.py` is the single source of truth for the per-platform packages (`CATALOG`), the per-row hint, the one batch command and the `docs/local.md` table (rendered by `render_docs_table`, compared byte for byte by `tests/unit/test_docs_local_prereqs.py`). **One package manager**: Homebrew when `brew` is on PATH (macOS and Linux), else the distribution's apt/dnf/pacman when its program is on PATH. **Consent**: `providers/local.offer_install` is the one install path and the one `confirm` (`[y/N]`, EOF declines, pinned in the confirm audit); no terminal or `--json` without `--yes` prints the command and installs nothing; `--yes` adds only the manager's own `-y`/`--noconfirm`; `setup(install_yes=)` is separate from `assume_yes`, so `remo shell`'s automatic local upgrade grants no install. **Run**: an argument list in the foreground (no shell, nothing captured, no password handling; `sudo` dropped only when already root), then a fresh detection in the same run; a failure raises `PrerequisiteInstallError` (command + exit status) before anything is registered; a declined required tool exits 3. **Advice only**: container engine, any package manager, deacon (no Homebrew formula yet), Caddy through apt (older than 2.11), tmux through apt on Debian 12 / Ubuntu 22.04. Supersedes spec 030's "never installs" rule and spec 032 FR-062 for local hosts; remote hosts unchanged. No new runtime deps; no registry or host-protocol change. Spec: `specs/043-local-prereq-install/`.
- 042-remo-home: `remo home [--port] [--no-open] [--timeout] [--verbose]` starts a foreground, loopback-only (127.0.0.1) browser launcher that lists the projects of every registered host and local machine and opens one in its browser editor. **Security**: a single-use five-minute sign-in link printed only to Home's own terminal, an HttpOnly SameSite=Strict session cookie plus a per-run token on every API call, exact Host/Origin checks, launch by POST only with Home-issued opaque target ids re-checked against the registry; the browser never supplies commands, paths, URLs or SSH options; no secret reaches a log, the inventory cache or disk. **Discovery** is bounded, read-only and per host (`collect_inventory(on_host=)`, additive `container`/`ide` fields on `remo-host projects list --json` under protocol 1, optional read-only `ConnectionSpec.state_hook`; EC2 declares `instance_state`); it never starts a host, container or editor. **Launch** reuses the `remo ide` path (`providers/ide.open_blocker`, `open_editor`) and one `core.ide.Forward` per host (`core/home_forwards.ForwardPool`); "Start and open" needs in-page consent with the provider's cost notice; Home never enables a project, recreates a container, upgrades a host or approves a workspace, it names the CLI step. Closing Home releases only the forwards it owns. stdlib `http.server` only, no new runtime dependency, independent of the frozen web console. Spec: `specs/042-remo-home/`.
- 032-browser-session (slices 2 and 3): `remo ide [HOST] [-p] [--no-open] [--port] [--stop] [--logout]` opens a project's code-server (inside its deacon devcontainer) through the host's login door and an SSH `-L` forward bound to 127.0.0.1; additive remo-host verbs `ide.{list,status,enable,open,stop,logout}` advertised only with `capabilities.ide`; `remo-ide` launcher template; FR-031 mounts on every `up`/rebuild of a marked project (`remo_up_mounts`); the `ide` role is in every configure play, `--only ide` and `remo local setup` (Caddy >= 2.11 detected, never installed; `REMO_CADDY`); local hosts use a loopback TCP door, macOS through a host-side exec relay (unverified). Host protocol 1, additive; no registry schema change; no new runtime deps. Pins committed (T040) but code-server's are not yet compared with the publisher's digests; real-host runs are owner checks (T049, T064). Spec: `specs/032-browser-session/`.
Only the newest three entries live here — `update-agent-context.sh` discards the rest on every run. The complete history is archived in [`docs/feature-history.md`](docs/feature-history.md); move displaced entries there rather than letting the generator drop them.


<!-- MANUAL ADDITIONS START -->
**The in-repo web console is deprecated and frozen** (`web` extra, `src/remo_cli/web/`, `frontend/`,
`remo web ...`, the `remo-web` image): no new features, only fixes for security problems and
breakage. It will not be removed before the release after the one that ships a working browser
IDE for every kind of host remo supports, and only after a check that nothing else depends on it.
`remo ide` is implemented on `main`. See `docs/support-matrix.md` for host qualification
and `docs/web-session-interface.md` for the removal policy.
<!-- MANUAL ADDITIONS END -->

<!-- SPECKIT START -->
For additional context about technologies to be used, project structure,
shell commands, and other important information, read the current plan
at specs/043-local-prereq-install/plan.md
<!-- SPECKIT END -->
