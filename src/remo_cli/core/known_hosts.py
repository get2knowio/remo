"""Public host-registry API — thin delegates onto :mod:`core.registry`.

Every existing call site in ``providers/*`` and ``cli/*`` keeps working
unchanged (FR-015); the accessor in :mod:`remo_cli.core.registry` owns all
parsing, serialization, validation, locking, and migration.
"""

from __future__ import annotations

from remo_cli.core.errors import UnknownHostError
from remo_cli.core.registry import (
    MigrationReport,
    migrate_if_needed,
    mutate_registry,
    read_registry,
)
from remo_cli.models.host import KnownHost

_migration_notice_shown = False


def display_name_for(host: KnownHost) -> str:
    """Human-friendly name for picker UIs (027 FR-011).

    For providers whose descriptor declares ``NameFormat.HOST_SCOPED`` the
    name encodes both the host node and the container (``host/container``);
    that is formatted as ``"container (on host)"``. Every other type — the
    ``ssh`` pseudo-type, flat providers, unknown types — is returned unchanged.
    ``KnownHost.display_name`` delegates here so ``models/`` stays free of any
    core import at module load.
    """
    if _is_host_scoped_type(host.type) and "/" in host.name:
        node, container = host.name.split("/", maxsplit=1)
        return f"{container} (on {node})"
    return host.name


def _is_host_scoped_type(type_name: str) -> bool:
    """True when *type_name* is a registered provider using "host/container"
    names (018 T048 — replaces the literal ``{"incus", "proxmox"}`` checks).
    ``False`` for the ``ssh`` pseudo-type and any unregistered/unknown type.
    """
    from remo_cli.core.provider_registry import NameFormat, get_descriptor, is_provider_type  # noqa: PLC0415

    return (
        is_provider_type(type_name)
        and get_descriptor(type_name).name_format is NameFormat.HOST_SCOPED
    )


def upgrade_command_for(host: KnownHost, *, host_kind: str | None = None) -> str:
    """The exact command that refreshes *host*'s remo tools (#243).

    One spelling shared by the ``remo shell`` stale-tools prompt, ``remo
    resume``, the web console's remediation text and the ``remo configure``
    guard, so none of them can drift into naming a command that will not run:

    * an added (``type="ssh"``) host -> ``remo configure NAME`` (there is no
      ``remo ssh`` group; ``remo configure`` reaches the same shared role list
      through ``ssh_configure.yml``);
    * a host-scoped provider -> ``remo TYPE upgrade SHORT --host HOST`` plus the
      host-user flag when the entry carries one. The CLI cannot resolve a bare
      container name without ``--host``, and ``--host`` on the command line
      short-circuits the registry lookup ``update_entry`` would otherwise do
      for the host SSH user, falling back to the provider default — so the
      user flag must be spelled out too. Flag and attribute both come from the
      descriptor's ``registry_fields`` entry whose JSON key ends in ``_user``,
      so no provider literal appears here;
    * any other provider, or an unrecognized type -> ``remo TYPE upgrade NAME``
      (for an unknown type this still names the type that is actually wrong;
      ``remo shell`` refuses to run it);
    * any host whose own host-info record says it is managed by ``remo local
      setup`` (*host_kind* ``"local"``, spec 030) and that is not this
      machine's ``local`` entry -> that command, to be run on that machine.
    """
    from remo_cli.core.config import ADDED_HOST_TYPE, LOCAL_HOST_TYPE  # noqa: PLC0415
    from remo_cli.core.provider_registry import get_descriptor  # noqa: PLC0415

    if host_kind == "local" and host.type != LOCAL_HOST_TYPE:
        return "remo local setup (run it on that machine)"

    if host.type == ADDED_HOST_TYPE:
        return f"remo configure {host.name}"
    if host.type == LOCAL_HOST_TYPE:
        return "remo local setup"

    if _is_host_scoped_type(host.type) and "/" in host.name:
        host_part, _, short_name = host.name.partition("/")
        cmd = f"remo {host.type} upgrade {short_name} --host {host_part}"
        for attr, json_key in get_descriptor(host.type).registry_fields:
            if json_key.endswith("_user"):
                user_value = getattr(host, attr, "")
                if user_value:
                    cmd += f" --{json_key.replace('_', '-')} {user_value}"
                break
        return cmd
    return f"remo {host.type} upgrade {host.name}"


def _print_migration_notice(report: MigrationReport) -> None:
    """Print the one-time plain-language migration notice (FR-025/FR-026)."""
    from remo_cli.core.output import print_info, print_warning

    global _migration_notice_shown
    if _migration_notice_shown:
        return
    _migration_notice_shown = True

    print_info(
        f"Migrated {report.migrated_count} registry entr"
        f"{'y' if report.migrated_count == 1 else 'ies'} to the new registry.json "
        f"format (backup saved as {report.backup_path.name})."
    )
    if report.skipped_lines:
        print_warning(
            f"Skipped {len(report.skipped_lines)} unrecognized line(s) during "
            f"migration (left untouched in the backup):"
        )
        for line in report.skipped_lines:
            print_warning(f"  {line!r}")
    print_info(
        "Note: the next `remo web push` will re-verify all instances (the registry format changed)."
    )
    _print_tagging_notice(report)


def _print_tagging_notice(report: MigrationReport) -> None:
    """Point at the command that backfills managed tags (feature 013).

    Managed tagging and registry v2 are unrelated features that ship in the
    same release, so every instance in a migrating registry predates tagging
    and a default `sync` will list it as unmarked. Migration is the one moment
    that reaches exactly that population exactly once, so the notice rides
    along here rather than being discovered later.

    This replaces the implicit backfill that used to run whenever `remo shell`
    offered a tools update: tagging is a provider-side write (an SSH hop to the
    hypervisor for incus/proxmox), and `remo shell` should touch the instance
    only. Only explicit `remo <type> tag` and `remo <type> create` write the
    managed marker — `sync` never does.

    Says "may not be" rather than "are not": we cannot know an instance's tag
    state without reaching the provider, which is the very thing being avoided.
    """
    from remo_cli.core.output import print_info  # noqa: PLC0415
    from remo_cli.core.provider_registry import get_descriptor, is_provider_type  # noqa: PLC0415

    taggable = [
        t
        for t in report.migrated_types
        if is_provider_type(t) and get_descriptor(t).supports_managed_marker
    ]
    if not taggable:
        return

    print_info(
        "Note: instances created before this release may not be tagged as "
        "remo-managed, so a default `sync` will list them as unmarked. Tag "
        "them with:"
    )
    for type_name in taggable:
        scope = " --host <host>" if _is_host_scoped_type(type_name) else ""
        print_info(f"  remo {type_name} tag <name>{scope}")


def _migrate_and_notify() -> None:
    report = migrate_if_needed()
    if report is not None:
        _print_migration_notice(report)


def save_known_host(host: KnownHost) -> None:
    """Add or replace a host entry in the registry (upsert by (type, name))."""
    _migrate_and_notify()

    def _upsert(hosts: list[KnownHost]) -> list[KnownHost]:
        kept = [h for h in hosts if not (h.type == host.type and h.name == host.name)]
        kept.append(host)
        return kept

    mutate_registry(_upsert)


def remove_known_host(type: str, name: str) -> None:
    """Remove the entry matching (type, name) from the registry, if present."""
    _migrate_and_notify()

    def _drop(hosts: list[KnownHost]) -> list[KnownHost]:
        return [h for h in hosts if not (h.type == type and h.name == name)]

    mutate_registry(_drop)


def get_known_hosts(type_filter: str | None = None) -> list[KnownHost]:
    """Return all registered hosts, optionally filtered by type."""
    _migrate_and_notify()
    hosts = read_registry(readonly=False).hosts
    if type_filter is not None:
        hosts = [h for h in hosts if h.type == type_filter]
    return hosts


def clear_known_hosts_by_type(type: str) -> None:
    """Remove all entries whose type equals *type*."""
    _migrate_and_notify()

    def _filter(hosts: list[KnownHost]) -> list[KnownHost]:
        return [h for h in hosts if h.type != type]

    mutate_registry(_filter)


def clear_known_hosts_by_prefix(type: str, prefix: str) -> None:
    """Remove entries where type matches and name starts with *prefix*."""
    _migrate_and_notify()

    def _filter(hosts: list[KnownHost]) -> list[KnownHost]:
        return [h for h in hosts if not (h.type == type and h.name.startswith(prefix))]

    mutate_registry(_filter)


def no_hosts_message() -> str:
    """The "nothing registered yet" hint shared by `remo shell` and the picker:
    one create command per installed provider (plugins included), then `remo add`."""
    from remo_cli.core.provider_registry import all_descriptors  # noqa: PLC0415

    lines = ["No remo environments registered.", "", "Create one with:"]
    lines += [f"  remo {d.type_name} create" for d in all_descriptors()]
    lines.append("  remo add NAME [user@]host[:port]")
    return "\n".join(lines)


def guard_not_added_ssh_host(name: str, provider: str) -> None:
    """FR-012: fail clearly when *name* is a manually-registered SSH host.

    Provider lifecycle operations (``destroy``, ``snapshot`` create/restore/
    delete, resize via ``update``) resolve a host by *name* within their own
    inventory. A ``type="ssh"`` host added via ``remo add`` has no managed
    *provider* infrastructure, so such an operation would otherwise silently
    mis-target (e.g. an Incus teardown against ``localhost``) or emit an opaque
    "not found" / "run sync" error that never tells the user what is wrong.

    When *name* matches an added SSH host — and no host of *provider*'s own type
    also matches it — exit with a clear message pointing the user at
    ``remo remove``. When a same-type managed host also matches (e.g. an Incus
    container that happens to share the name), the operation legitimately
    targets that instance and is allowed through.
    """
    all_hosts = get_known_hosts()

    if not any(h.type == "ssh" and h.name == name for h in all_hosts):
        return

    for host in all_hosts:
        if host.type != provider:
            continue
        if host.name == name:
            return
        # HOST_SCOPED-type short-name match (container part of "host/container").
        if _is_host_scoped_type(provider) and "/" in host.name:
            if host.name.split("/", maxsplit=1)[1] == name:
                return

    from remo_cli.core.errors import PreconditionError  # noqa: PLC0415

    raise PreconditionError(
        f"'{name}' is a manually-registered SSH host (added via "
        f"'remo add') with no managed {provider} infrastructure. "
        f"Use 'remo remove {name}' to deregister it."
    )


def guard_not_local_host(name: str, provider: str) -> None:
    """Fail clearly when *name* is this machine's ``local`` host (spec 029).

    The sibling of :func:`guard_not_added_ssh_host`: the local host has no
    managed provider infrastructure, so a provider lifecycle verb that
    resolves *name* would mis-target. A same-type managed host of the same
    name legitimately wins and is let through.
    """
    from remo_cli.core.config import LOCAL_HOST_TYPE  # noqa: PLC0415
    from remo_cli.core.errors import PreconditionError  # noqa: PLC0415

    all_hosts = get_known_hosts()
    if not any(h.type == LOCAL_HOST_TYPE and h.name == name for h in all_hosts):
        return
    if any(h.type == provider and h.name == name for h in all_hosts):
        return
    raise PreconditionError(
        f"'{name}' is this machine's local host, with no managed {provider} "
        f"infrastructure. Use 'remo remove {name}' to deregister it "
        f"(its scripts and project list stay; 'remo local setup' restores it)."
    )


def guard_added_ssh_host_only(name: str) -> KnownHost:
    """Return *name*'s added-SSH entry, or raise explaining what to run instead.

    The counterpart of :func:`guard_not_added_ssh_host`. ``remo configure`` runs
    the *generic* ``ssh_configure.yml`` play; resolving *name* to a
    provider-managed entry would run the wrong one. The five configure plays are
    not interchangeable — AWS builds an SSM ``ProxyCommand``, Hetzner bootstraps
    the cloud-injected key, incus/proxmox deliberately suppress that bootstrap
    (#121) — so a mis-target would *succeed* while configuring the host wrongly.
    Refusing is the only behavior whose failure mode is a message.
    """
    from remo_cli.core.config import ADDED_HOST_TYPE, LOCAL_HOST_TYPE  # noqa: PLC0415
    from remo_cli.core.errors import PreconditionError  # noqa: PLC0415

    hosts = get_known_hosts()

    if any(h.type == LOCAL_HOST_TYPE and h.name == name for h in hosts):
        raise PreconditionError(
            f"'{name}' is this machine's local host; there is nothing to "
            f"configure over SSH. Refresh its tools with: remo local setup"
        )

    entry = next((h for h in hosts if h.type == ADDED_HOST_TYPE and h.name == name), None)
    if entry is not None:
        return entry

    # Match as broadly as resolve_remo_host_by_name (including the host-scoped
    # "node/container" short name) so a provider host produces the *right*
    # message rather than a misleading "not registered".
    other = next((h for h in hosts if h.name == name), None)
    if other is None:
        other = next(
            (
                h
                for h in hosts
                if _is_host_scoped_type(h.type)
                and "/" in h.name
                and h.name.split("/", maxsplit=1)[1] == name
            ),
            None,
        )

    if other is not None:
        raise PreconditionError(
            f"'{name}' is a {other.type}-managed host, not one added with "
            f"'remo add'. Refresh its dev tools with: "
            f"{upgrade_command_for(other)}"
        )

    raise PreconditionError(
        f"No environment named '{name}' is registered. Add it first: "
        f"remo add {name} <host>   (list registered environments with 'remo shell')"
    )


def _match_host_name(all_hosts: list[KnownHost], name: str) -> KnownHost | None:
    # First pass: exact name match.
    for host in all_hosts:
        if host.name == name:
            return host

    # Second pass: HOST_SCOPED-type short-name match (container part of "host/container").
    for host in all_hosts:
        if _is_host_scoped_type(host.type) and "/" in host.name:
            _, container = host.name.split("/", maxsplit=1)
            if container == name:
                return host
    return None


def match_host_name(hosts: list[KnownHost], name: str) -> KnownHost | None:
    """Match *name* against *hosts* exactly as ``remo shell NAME`` does, with
    no registry read of its own (``remo doctor`` passes a read-only view)."""
    return _match_host_name(hosts, name)


def find_remo_host_by_name(name: str) -> KnownHost | None:
    """:func:`resolve_remo_host_by_name` without the exit: ``None`` on a miss.

    For callers that must know which host *name* would resolve to before
    deciding anything (``remo resume NAME`` compares it with the tab's record,
    spec 028), so a short name matches exactly as it would for ``remo shell``.
    """
    return _match_host_name(get_known_hosts(), name)


def resolve_remo_host_by_name(name: str) -> KnownHost:
    """Find a registered host by name, matching across all types.

    For *incus* and *proxmox* entries whose name is in ``"host/container"``
    form, this function also matches when *name* equals the container part
    alone (the portion after ``"/"``).

    Raises :exc:`~remo_cli.core.errors.UnknownHostError` (exit 1) when no
    match is found, listing the available environment names so the user can
    correct the typo. A typed error, not ``sys.exit``, so a ``--json`` caller
    still gets its error document.
    """

    all_hosts = get_known_hosts()
    found = _match_host_name(all_hosts, name)
    if found is not None:
        return found

    # Nothing matched — build a helpful error message.
    available = [h.display_name for h in all_hosts]
    if available:
        listing = "\n  ".join(available)
        raise UnknownHostError(
            f"no environment named '{name}' found in the registry.\n"
            f"Available environments:\n  {listing}"
        )
    raise UnknownHostError(
        f"no environment named '{name}' found in the registry.\n"
        "The registry is empty. Use 'remo add' to register an environment."
    )
