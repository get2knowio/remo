"""Hetzner provider descriptor — pure metadata, no hcloud import (FR-024).

The object of this distribution's ``remo.providers`` entry point
(docs/provider-plugins.md). Imported at discovery time on every remo start,
so it imports nothing beyond ``remo_cli.core.provider_registry``.
"""

from __future__ import annotations

from dataclasses import replace

from remo_cli.core.provider_registry import (
    LOCATION,
    VOLUME_SIZE,
    ConnectionSpec,
    NameFormat,
    OptionSpec,
    ProviderDescriptor,
)

#: The provider API this plugin was built against (core/provider_registry.PROVIDER_API_VERSION).
REMO_PROVIDER_API_VERSION = 1

# Provider-local extras (not in the shared catalog — only Hetzner uses these).
_SERVER_TYPE = OptionSpec(
    name="--type", param="server_type", default="", help="Server type (default: cx22)."
)
_REMOVE_VOLUME = OptionSpec(
    name="--remove-volume",
    param="remove_volume",
    is_flag=True,
    help="Also remove persistent volume.",
)

DESCRIPTOR = ProviderDescriptor(
    type_name="hetzner",
    display_name="Hetzner",
    default_instance_name="remo",
    name_format=NameFormat.FLAT,
    registry_fields=(),  # hetzner has no nested registry fields today
    connection=ConnectionSpec(),
    implementation="remo_provider_hetzner.provider",
    # No optional SDK: hcloud is a hard dependency of this distribution, and
    # its only consumer is the hetzner.hcloud Ansible collection.
    sdk_extra=None,
    create_options=(
        _SERVER_TYPE,
        LOCATION,
    ),
    upgrade_options=(),
    resize_dimensions=(VOLUME_SIZE,),
    tag_options=(),
    destroy_options=(_REMOVE_VOLUME,),
    sync_options=(),
    info_options=(),
    extra_commands=(),
    supports_managed_marker=True,
    snapshot_region_scoped=False,
    snapshot_async=True,
    snapshot_excludes=(
        "a snapshot covers the server's own disk only. /home/remo is on the "
        "'{instance}-home' volume, which a snapshot does not capture and a "
        "restore leaves as it is."
    ),
)

#: Shown on stderr before `remo hetzner create` provisions anything (spec 039
#: FR-031). Set only when the installed remo-cli knows the field, so this
#: plugin keeps loading on an older core that predates it.
COST_NOTICE = (
    "Hetzner bills this server for as long as it exists, powered off or not, "
    "and its volume and snapshots separately. Only `remo hetzner destroy` "
    "(and deleting snapshots) ends the charges. See docs/costs.md."
)
if "cost_notice" in getattr(ProviderDescriptor, "__dataclass_fields__", {}):
    DESCRIPTOR = replace(DESCRIPTOR, cost_notice=COST_NOTICE)

#: Read-only server-state query for `remo home` (spec 042), so a powered-off
#: server shows as stopped rather than unreachable. Hetzner declares no
#: ``pre_connect_hook`` (remo never powers a server on), so Home never offers
#: "Start and open" for it. Set only when the installed remo-cli knows the
#: field, so this plugin keeps loading on an older core that predates it.
if "state_hook" in ConnectionSpec.__dataclass_fields__:
    DESCRIPTOR = replace(
        DESCRIPTOR,
        connection=replace(
            DESCRIPTOR.connection,
            state_hook="remo_provider_hetzner.provider.server_state",
        ),
    )
