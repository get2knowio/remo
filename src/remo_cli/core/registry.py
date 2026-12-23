"""Versioned structured host registry accessor (Registry v2).

Single module owning parse/serialize/validate/lock/migrate for the registry
(FR-012). Every consumer — CLI, providers, web service — goes through this
surface. See specs/015-registry-v2/contracts/registry-accessor-api.md for the
authoritative contract.

This module never raises :class:`SystemExit` (FR-013); callers at the CLI or
web boundary translate the error taxonomy below into user-facing behavior.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from remo_cli.core.atomic_file import advisory_lock, atomic_write_text
from remo_cli.core.config import (
    LOCAL_HOST_TYPE,
    get_known_hosts_path,
    get_known_hosts_path_readonly,
    get_registry_backup_path,
    get_registry_lock_path,
    get_registry_path,
    get_registry_path_readonly,
)
from remo_cli.models.host import KnownHost

SUPPORTED_VERSION = 2

#: The one pseudo-type the registry handles without a provider descriptor
#: (`remo add` hosts, feature 014). Never registered; never an entry point.
SSH_PSEUDO_TYPE = "ssh"

#: The second pseudo-type: this machine as a host (feature 029). Same rules as
#: ``ssh`` — no descriptor, nested object keyed by the type name — but only
#: ``projects_dir`` is stored, and only when set.
LOCAL_PSEUDO_TYPE = LOCAL_HOST_TYPE


def is_known_type(type_: str) -> bool:
    """True for the ``ssh`` pseudo-type and every registered provider type —
    built-in or discovered from a ``remo.providers`` entry point (027 FR-006).
    Replaces the pre-027 ``KNOWN_TYPES`` literal set, so a plugin's entries are
    accepted on parse exactly like a built-in's."""
    if type_ in (SSH_PSEUDO_TYPE, LOCAL_PSEUDO_TYPE):
        return True
    from remo_cli.core.provider_registry import is_provider_type  # noqa: PLC0415

    return is_provider_type(type_)


def canonicalize_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """*entry* with a renamed provider's legacy ``type`` (and its nested
    object's key) rewritten to the current type name (descriptor
    ``legacy_type_names``, #258). Returned unchanged -- the same object --
    when nothing is renamed, so a second pass is a no-op (Principle VII)."""
    type_ = entry.get("type")
    if not isinstance(type_, str) or type_ in (SSH_PSEUDO_TYPE, LOCAL_PSEUDO_TYPE):
        return entry
    from remo_cli.core.provider_registry import canonical_type_name  # noqa: PLC0415

    canonical = canonical_type_name(type_)
    if canonical == type_:
        return entry
    renamed = {key: value for key, value in entry.items() if key != type_}
    renamed["type"] = canonical
    if type_ in entry and canonical not in renamed:
        renamed[canonical] = entry[type_]
    return renamed


def _mode_field_aware(type_: str) -> bool:
    """True when *type_*'s descriptor declares ``ConnectionSpec.mode_field_aware``
    (027 FR-008) — the descriptor-driven replacement for the old aws literal in
    the access-mode inference and validation rules."""
    from remo_cli.core.provider_registry import get_descriptor, is_provider_type  # noqa: PLC0415

    return is_provider_type(type_) and get_descriptor(type_).connection.mode_field_aware


def _mode_field_aware_types() -> list[str]:
    from remo_cli.core.provider_registry import all_descriptors  # noqa: PLC0415

    return [d.type_name for d in all_descriptors() if d.connection.mode_field_aware]


# ---------------------------------------------------------------------------
# Error taxonomy (FR-013: never SystemExit)
# ---------------------------------------------------------------------------


class RegistryError(Exception):
    """Base class for all registry accessor errors."""


class RegistryReadError(RegistryError):
    """The registry file is unreadable or its top-level document is invalid."""


class RegistryValidationError(RegistryError):
    """A write would violate validation rules V1-V6; disk is left untouched."""


class RegistryBusyError(RegistryError):
    """The advisory lock could not be acquired within the timeout."""


class RegistryNewerVersionError(RegistryError):
    """The registry file was written by a newer, unsupported format version."""


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class UnknownTypeEntry:
    """A registry entry whose provider type is not installed here: its name and
    type only. The entry itself is kept verbatim in the file; nothing else of
    it (address, user, provider fields) is exposed by a read."""

    name: str
    type: str


@dataclass(frozen=True)
class RegistryView:
    """The result of a registry read."""

    hosts: list[KnownHost]
    warnings: list[str]
    source_format: str  # "v2" | "legacy" | "empty"
    unknown_entries: int
    #: Name and type of each of the ``unknown_entries``, in file order.
    unknown: tuple[UnknownTypeEntry, ...] = ()


@dataclass(frozen=True)
class MigrationReport:
    """The result of a completed lazy migration (S1 -> S2)."""

    migrated_count: int
    backup_path: Path
    skipped_lines: list[str]
    # Provider types present among the migrated entries, sorted. Lets the
    # one-time notice name the providers the user actually has instead of
    # listing all four (see core/known_hosts._print_migration_notice).
    migrated_types: tuple[str, ...] = ()


@dataclass
class _LegacyParseResult:
    hosts: list[KnownHost]
    unknown_raw: list[dict[str, Any]]
    skipped_lines: list[str]
    warnings: list[str]


@dataclass
class _ParsedDocument:
    hosts: list[KnownHost]
    unknown_raw: list[dict[str, Any]]
    warnings: list[str]
    source_format: str


# ---------------------------------------------------------------------------
# Entry <-> KnownHost mapping (data-model.md §2/§3)
# ---------------------------------------------------------------------------


def _provider_nested_fields(type_: str, instance_id: str, region: str) -> dict[str, Any]:
    """Per-type nested registry v2 fields (018 T048), driven by
    ``ProviderDescriptor.registry_fields`` — replaces the hardcoded
    incus/proxmox/aws if/elif chain (the ``ssh`` pseudo-type is not a
    provider and keeps its own local mapping, including the int ``port``
    conversion, at each call site).

    Falls back to serializing whatever is non-empty under its raw attribute
    name for an unrecognized type (Edge Case "Unknown host type") — a
    hand-edited registry with a not-yet-supported type must never crash
    serialization; the mismatch surfaces as a warning instead.
    """
    from remo_cli.core.provider_registry import get_descriptor, is_provider_type  # noqa: PLC0415

    if is_provider_type(type_):
        values = {"instance_id": instance_id, "region": region}
        nested: dict[str, Any] = {}
        for attr_name, json_key in get_descriptor(type_).registry_fields:
            value = values.get(attr_name, "")
            if value:
                nested[json_key] = value
        return nested

    from remo_cli.core.output import print_warning  # noqa: PLC0415

    print_warning(f"Unknown host type {type_!r}; serializing instance_id/region verbatim.")
    nested = {}
    if instance_id:
        nested["instance_id"] = instance_id
    if region:
        nested["region"] = region
    return nested


def _parse_provider_nested_fields(type_: str, nested: dict[str, Any]) -> tuple[str, str]:
    """Read ``instance_id``/``region`` back from a provider's nested v2 block.

    Primary keys come from ``descriptor.registry_fields``; when an attribute is
    still empty, ``descriptor.registry_legacy_keys`` is consulted (Proxmox's
    pre-rename ``node_user`` -> ``region``), which keeps the lazy key migration
    working: the next write emits the current key (027 FR-007).
    """
    from remo_cli.core.provider_registry import get_descriptor  # noqa: PLC0415

    descriptor = get_descriptor(type_)
    values: dict[str, str] = {"instance_id": "", "region": ""}
    for attr_name, json_key in descriptor.registry_fields:
        if attr_name in values:
            values[attr_name] = str(nested.get(json_key, "") or "")
    for legacy_key, attr_name in descriptor.registry_legacy_keys:
        if attr_name in values and not values[attr_name]:
            values[attr_name] = str(nested.get(legacy_key, "") or "")
    return values["instance_id"], values["region"]


def known_host_to_entry(host: KnownHost) -> dict[str, Any]:
    """Serialize a :class:`KnownHost` into a v2 hostEntry dict (key order fixed)."""
    entry: dict[str, Any] = {
        "type": host.type,
        "name": host.name,
        "host": host.host,
        "user": host.user,
        "access": host.access_mode or "direct",
    }

    if host.type == "ssh":
        nested: dict[str, Any] = {}
        if host.instance_id:
            try:
                nested["port"] = int(host.instance_id)
            except ValueError:
                pass
        if host.region:
            nested["identity_file"] = host.region
    elif host.type == LOCAL_PSEUDO_TYPE:
        nested = {"projects_dir": host.region} if host.region else {}
    else:
        nested = _provider_nested_fields(host.type, host.instance_id, host.region)

    if nested:
        entry[host.type] = nested

    return entry


def canonical_entry(host: KnownHost) -> str:
    """The canonical sort-keys JSON of *host*'s v2 hostEntry (023).

    The ONE equality form shared by the push cache's ``instance_fingerprint``
    (which hashes exactly this string), ``remo web status``'s drift, and
    ``remo web sync``'s three-way merge — so all three agree by construction.
    """
    return json.dumps(known_host_to_entry(host), sort_keys=True)


def canonical_entry_dict(entry: dict[str, Any]) -> str:
    """:func:`canonical_entry` for an already-serialized hostEntry dict."""
    return json.dumps(entry, sort_keys=True)


def entry_to_known_host(entry: dict[str, Any]) -> KnownHost | None:
    """Parse a KNOWN-type hostEntry dict into a :class:`KnownHost`.

    Returns ``None`` if the entry's shape does not match the contract (the
    caller turns this into a tolerant-read warning, never an exception).
    A renamed provider's legacy type is read as the current one.
    """
    entry = canonicalize_entry(entry)
    type_ = entry.get("type")
    name = entry.get("name")
    host = entry.get("host")
    user = entry.get("user")
    access = entry.get("access")

    if not (
        isinstance(type_, str)
        and isinstance(name, str)
        and isinstance(host, str)
        and isinstance(user, str)
        and isinstance(access, str)
    ):
        return None
    if not (type_ and name and host and user):
        return None
    if access not in ("direct", "ssm"):
        return None
    if not is_known_type(type_):
        return None

    instance_id = ""
    region = ""

    nested = entry.get(type_)
    if type_ == LOCAL_PSEUDO_TYPE:
        # Only a direct, on-this-machine host: no ssm, and a relative projects
        # folder is meaningless (contracts/registry-local-entry.md).
        if access != "direct":
            return None
        if isinstance(nested, dict):
            region = str(nested.get("projects_dir", "") or "")
            if region and not region.startswith("/"):
                return None
    elif type_ == SSH_PSEUDO_TYPE:
        if isinstance(nested, dict):
            port = nested.get("port", "")
            instance_id = str(port) if port != "" else ""
            region = str(nested.get("identity_file", "") or "")
    elif isinstance(nested, dict):
        # The exact reverse of _provider_nested_fields (027 FR-007): the
        # descriptor's (attribute, json_key) pairs decide what is read, so
        # parse and serialize agree by construction for built-ins and
        # plugins alike. A provider with no nested fields (hetzner) simply
        # reads nothing.
        instance_id, region = _parse_provider_nested_fields(type_, nested)

    return KnownHost(
        type=type_,
        name=name,
        host=host,
        user=user,
        instance_id=instance_id,
        access_mode=access,
        region=region,
    )


def legacy_fields_to_entry(
    type_: str,
    name: str,
    host: str,
    user: str,
    instance_id: str,
    access_mode: str,
    region: str,
) -> dict[str, Any]:
    """Map legacy 7-field values to a v2 hostEntry dict.

    Keyed on ``type_`` FIRST (research R5): ``instance_id`` is meaningless
    without knowing the type. Shared by CLI migration and setup-API v1
    payload mapping (research R8/R9) — the single legacy->v2 mapper.
    """
    if type_ != SSH_PSEUDO_TYPE:
        from remo_cli.core.provider_registry import canonical_type_name  # noqa: PLC0415

        type_ = canonical_type_name(type_)
    if not is_known_type(type_):
        entry: dict[str, Any] = {
            "type": type_,
            "name": name,
            "host": host,
            "user": user,
            "access": "direct",
        }
        legacy_fields = [instance_id, access_mode, region]
        if any(legacy_fields):
            entry["_legacy_fields"] = legacy_fields
        return entry

    access = "direct"
    # Mode-field-aware providers (AWS today, any plugin that declares it)
    # infer `ssm` from a legacy instance id with no explicit mode (027 FR-008).
    if _mode_field_aware(type_) and (access_mode == "ssm" or (instance_id and not access_mode)):
        access = "ssm"

    entry = {
        "type": type_,
        "name": name,
        "host": host,
        "user": user,
        "access": access,
    }

    nested: dict[str, Any] = {}
    if type_ == "ssh":
        if instance_id:
            try:
                nested["port"] = int(instance_id)
            except ValueError:
                pass
        if region:
            nested["identity_file"] = region
    elif type_ == LOCAL_PSEUDO_TYPE:
        if region:
            nested["projects_dir"] = region
    else:
        nested = _provider_nested_fields(type_, instance_id, region)

    if nested:
        entry[type_] = nested

    return entry


# ---------------------------------------------------------------------------
# Validation (data-model.md §5, rules V1-V6)
# ---------------------------------------------------------------------------


def _has_forbidden_chars(value: str) -> bool:
    return any(ord(c) < 0x20 or ord(c) == 0x7F for c in value)


def _validate_single_host(h: KnownHost) -> str | None:
    """Validate one host's fields (rules V2-V6). Returns an error message
    naming the field + entry, or ``None`` when valid. Does NOT check
    cross-entry uniqueness (V1) — that is the caller's responsibility.
    """
    entry_label = f"{h.type}:{h.name}"
    for field_name, value in (
        ("type", h.type),
        ("name", h.name),
        ("host", h.host),
        ("user", h.user),
    ):
        if not value:
            return f"{field_name} must not be empty (entry: {entry_label})"
        if _has_forbidden_chars(value):
            return f"{field_name} contains control characters or newlines (entry: {entry_label})"
    for field_name, value in (
        ("instance_id", h.instance_id),
        ("region", h.region),
    ):
        if value and _has_forbidden_chars(value):
            return f"{field_name} contains control characters or newlines (entry: {entry_label})"

    # An empty access_mode is KnownHost's dataclass default and has always
    # meant "direct" (matches known_host_to_entry's own `or "direct"`
    # normalization) — accept it here rather than rejecting every call site
    # that relies on the default instead of setting it explicitly.
    effective_access = h.access_mode or "direct"
    if effective_access not in ("direct", "ssm"):
        return f"access must be 'direct' or 'ssm', got {h.access_mode!r} (entry: {entry_label})"
    if effective_access == "ssm" and not _mode_field_aware(h.type):
        # Byte-identical to the pre-027 message for the built-in set ("type
        # 'aws'"); lists every mode-field-aware type once plugins declare one.
        aware = ", ".join(repr(t) for t in _mode_field_aware_types()) or "(none registered)"
        return f"access 'ssm' is only valid for type {aware} (entry: {entry_label})"

    if h.type == LOCAL_PSEUDO_TYPE and h.region and not h.region.startswith("/"):
        return f"projects_dir must be an absolute path (entry: {entry_label})"

    if h.type == "ssh" and h.instance_id:
        try:
            port = int(h.instance_id)
        except ValueError:
            return f"ssh port must be an integer (entry: {entry_label})"
        if not (1 <= port <= 65535):
            return f"ssh port {port} is out of range 1-65535 (entry: {entry_label})"

    return None


def validate_hosts(hosts: list[KnownHost]) -> None:
    """Validate rules V1-V6. Raises :class:`RegistryValidationError` naming
    field + entry on the first violation found; callers must not write to
    disk when this raises (FR-016).
    """
    seen: set[tuple[str, str]] = set()
    for h in hosts:
        error = _validate_single_host(h)
        if error is not None:
            raise RegistryValidationError(error)
        key = (h.type, h.name)
        if key in seen:
            raise RegistryValidationError(f"duplicate entry for type={h.type!r} name={h.name!r}")
        seen.add(key)


# ---------------------------------------------------------------------------
# Legacy codec (tolerant colon-line parse)
# ---------------------------------------------------------------------------


def _parse_legacy_lines(lines: list[str]) -> _LegacyParseResult:
    hosts: list[KnownHost] = []
    unknown_raw: list[dict[str, Any]] = []
    skipped_lines: list[str] = []
    warnings: list[str] = []

    for raw_line in lines:
        line = raw_line.rstrip("\n")
        if not line.strip():
            continue
        try:
            kh = KnownHost.from_line(line)
        except ValueError:
            skipped_lines.append(line)
            warnings.append(f"skipped unparseable legacy line: {line!r}")
            continue

        if not (kh.type and kh.name and kh.host and kh.user):
            skipped_lines.append(line)
            warnings.append(f"skipped legacy line with an empty required field: {line!r}")
            continue

        entry = legacy_fields_to_entry(
            kh.type, kh.name, kh.host, kh.user, kh.instance_id, kh.access_mode, kh.region
        )
        if is_known_type(entry["type"]):
            known_host = entry_to_known_host(entry)
            if known_host is None:
                skipped_lines.append(line)
                warnings.append(f"skipped malformed legacy line: {line!r}")
                continue
            hosts.append(known_host)
        else:
            unknown_raw.append(entry)

    return _LegacyParseResult(
        hosts=hosts, unknown_raw=unknown_raw, skipped_lines=skipped_lines, warnings=warnings
    )


def _read_legacy_file(path: Path) -> _ParsedDocument:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise RegistryReadError(f"could not read {path}: {e}") from e
    result = _parse_legacy_lines(text.splitlines())
    return _ParsedDocument(
        hosts=result.hosts,
        unknown_raw=result.unknown_raw,
        warnings=result.warnings,
        source_format="legacy",
    )


# ---------------------------------------------------------------------------
# v2 file codec
# ---------------------------------------------------------------------------


def _read_v2_file(path: Path) -> _ParsedDocument:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise RegistryReadError(f"could not read {path}: {e}") from e

    try:
        doc = json.loads(text)
    except json.JSONDecodeError as e:
        raise RegistryReadError(f"{path} is not valid JSON: {e}") from e

    if not isinstance(doc, dict):
        raise RegistryReadError(f"{path}: top-level document must be a JSON object")

    version = doc.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise RegistryReadError(f"{path}: missing or invalid 'version' field")
    if version > SUPPORTED_VERSION:
        raise RegistryNewerVersionError(
            f"{path} was written by a newer version of remo (format {version}); "
            f"upgrade remo, or restore the {get_registry_backup_path().name} backup"
        )
    if version < SUPPORTED_VERSION:
        raise RegistryReadError(f"{path}: unsupported registry version {version}")

    raw_hosts = doc.get("hosts")
    if not isinstance(raw_hosts, list):
        raise RegistryReadError(f"{path}: 'hosts' field must be a list")

    hosts: list[KnownHost] = []
    unknown_raw: list[dict[str, Any]] = []
    warnings: list[str] = []

    for i, raw_entry in enumerate(raw_hosts):
        if not isinstance(raw_entry, dict):
            warnings.append(f"skipped malformed entry at index {i}: not an object")
            continue
        raw_entry = canonicalize_entry(raw_entry)
        type_ = raw_entry.get("type")
        if not isinstance(type_, str) or not type_:
            warnings.append(f"skipped entry at index {i}: missing or invalid 'type'")
            continue
        if not is_known_type(type_):
            # No provider for this type is installed here (a plugin present on
            # the machine that wrote the file, absent on this one). Keep the
            # entry byte-for-byte so the next write never drops it (027 FR-009).
            unknown_raw.append(raw_entry)
            name = raw_entry.get("name", "?")
            warnings.append(
                f"entry {name!r} has type {type_!r} with no installed provider; "
                f"preserved verbatim (install the provider plugin to manage it)"
            )
            continue
        known_host = entry_to_known_host(raw_entry)
        if known_host is None:
            name = raw_entry.get("name", "?")
            warnings.append(
                f"skipped malformed {type_} entry {name!r}: does not match the expected shape"
            )
            continue
        hosts.append(known_host)

    return _ParsedDocument(
        hosts=hosts, unknown_raw=unknown_raw, warnings=warnings, source_format="v2"
    )


def _write_v2_file(path: Path, hosts: list[KnownHost], unknown_raw: list[dict[str, Any]]) -> None:
    entries = [known_host_to_entry(h) for h in hosts] + list(unknown_raw)
    entries.sort(key=lambda e: (str(e.get("type", "")), str(e.get("name", ""))))
    doc = {"version": SUPPORTED_VERSION, "hosts": entries}
    text = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    _atomic_write_text(path, text)


def _atomic_write_text(path: Path, text: str) -> None:
    # Kept as a module-level seam: tests (and test_setup_api's flaky-write
    # fixture) patch this name to simulate a crash mid-write.
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, text, prefix=".registry_tmp_")


def _non_clobbering_backup_path() -> Path:
    base = get_registry_backup_path()
    if not base.exists():
        return base
    i = 1
    while True:
        candidate = base.with_name(f"{base.name}.{i}")
        if not candidate.exists():
            return candidate
        i += 1


def _canonical_entries(hosts: list[KnownHost], unknown_raw: list[dict[str, Any]]) -> set[str]:
    canon = {json.dumps(known_host_to_entry(h), sort_keys=True) for h in hosts}
    canon |= {json.dumps(u, sort_keys=True) for u in unknown_raw}
    return canon


def _entries_equivalent(legacy_result: _LegacyParseResult, v2_parsed: _ParsedDocument) -> bool:
    """Data-model §6 footnote: equivalence excludes unparseable lines/warnings."""
    legacy_set = _canonical_entries(legacy_result.hosts, legacy_result.unknown_raw)
    v2_set = _canonical_entries(v2_parsed.hosts, v2_parsed.unknown_raw)
    return legacy_set == v2_set


_DIVERGENCE_WARNING = (
    "both registry.json and known_hosts are present and their contents differ; "
    "registry.json is authoritative and known_hosts is being ignored (never "
    "merged). Delete known_hosts if it is stale, or re-add any hosts that are "
    "missing from registry.json, to resolve this."
)
_BOTH_PRESENT_READONLY_NOTE = (
    "known_hosts is also present alongside registry.json; registry.json is "
    "authoritative and known_hosts is being ignored."
)


def _resolve_both_present(
    v2_parsed: _ParsedDocument, legacy_path: Path, *, readonly: bool
) -> _ParsedDocument:
    if readonly:
        # Read-only callers never reconcile or rename; they only note that a
        # legacy file is being ignored. So there is no need to read it at all —
        # skipping the read also removes any window for a concurrent migration
        # (which renames the legacy file under the lock) to turn a pure read
        # into a `RegistryReadError` crash.
        return replace(v2_parsed, warnings=[*v2_parsed.warnings, _BOTH_PRESENT_READONLY_NOTE])

    # The `legacy_exists` check in `_read_document` ran unlocked, so the file
    # may have been renamed away by a concurrent migration before we read it.
    # Treat a vanished/unreadable legacy file as "nothing to reconcile" —
    # registry.json is authoritative regardless — rather than crashing.
    legacy_result = _try_parse_legacy_lines_from_path(legacy_path)
    if legacy_result is None:
        return v2_parsed

    if _entries_equivalent(legacy_result, v2_parsed):
        try:
            with registry_lock():
                if legacy_path.exists() and get_registry_path().exists():
                    os.rename(legacy_path, _non_clobbering_backup_path())
        except RegistryBusyError:
            pass  # best-effort; will retry to complete on a future command
        return v2_parsed

    return replace(v2_parsed, warnings=[*v2_parsed.warnings, _DIVERGENCE_WARNING])


def _resolve_both_present_locked(v2_parsed: _ParsedDocument, legacy_path: Path) -> _ParsedDocument:
    """Same as :func:`_resolve_both_present` for a non-readonly caller that
    already holds ``registry_lock()`` (avoids a self-deadlock on re-entry)."""
    legacy_result = _try_parse_legacy_lines_from_path(legacy_path)
    if legacy_result is None:
        return v2_parsed
    if _entries_equivalent(legacy_result, v2_parsed):
        if legacy_path.exists():
            os.rename(legacy_path, _non_clobbering_backup_path())
        return v2_parsed
    return replace(v2_parsed, warnings=[*v2_parsed.warnings, _DIVERGENCE_WARNING])


def _parse_legacy_lines_from_path(path: Path) -> _LegacyParseResult:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise RegistryReadError(f"could not read {path}: {e}") from e
    return _parse_legacy_lines(text.splitlines())


def _try_parse_legacy_lines_from_path(path: Path) -> _LegacyParseResult | None:
    """Like :func:`_parse_legacy_lines_from_path`, but returns ``None`` when the
    file cannot be read (e.g. a concurrent migration renamed it away, or it is
    momentarily unreadable). Used only by both-present reconciliation, where an
    unreadable legacy file simply means "nothing to reconcile against".
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    return _parse_legacy_lines(text.splitlines())


# ---------------------------------------------------------------------------
# Locking (research R3)
# ---------------------------------------------------------------------------

_lock_degradation_warned = False


def _warn_lock_unavailable_once() -> None:
    global _lock_degradation_warned
    if _lock_degradation_warned:
        return
    _lock_degradation_warned = True
    from remo_cli.core.output import print_warning

    print_warning("registry locking unavailable on this filesystem; concurrent writes may race.")


@contextmanager
def registry_lock(timeout_s: float = 5.0) -> Iterator[None]:
    """Advisory lock on the sidecar ``registry.lock`` file (FR-017/FR-019).

    ``fcntl.flock(LOCK_EX | LOCK_NB)`` with a 50ms retry loop up to
    *timeout_s*, then :class:`RegistryBusyError`. Degrades to an unlocked
    proceed (with a one-time warning) when the filesystem does not support
    ``flock`` (e.g. some network filesystems). The mechanics live in
    :func:`remo_cli.core.atomic_file.advisory_lock` (#244).
    """
    with advisory_lock(
        get_registry_lock_path(),
        timeout_s=timeout_s,
        file_mode=0o644,
        busy_error=lambda: RegistryBusyError(
            "registry is busy — another remo process is writing; retry in a moment"
        ),
        on_unsupported=_warn_lock_unavailable_once,
    ):
        yield


# ---------------------------------------------------------------------------
# Migration (research R6)
# ---------------------------------------------------------------------------


def _migrate_locked() -> MigrationReport | None:
    """Perform the migration; caller MUST already hold ``registry_lock()``."""
    registry_path = get_registry_path()
    legacy_path = get_known_hosts_path()

    if registry_path.exists():
        return None
    if not legacy_path.exists():
        return None

    legacy_result = _parse_legacy_lines_from_path(legacy_path)

    # Tolerant migration (FR-009/FR-014): a legacy entry that parses but fails
    # v2 validation (e.g. a duplicate (type, name), or an out-of-range ssh
    # port) is skipped and reported — never fatal. Aborting the whole migration
    # over one bad entry would brick every subsequent CLI command until the
    # user hand-edited known_hosts. The original bytes are preserved verbatim
    # in the renamed backup regardless, so nothing is lost.
    valid_hosts: list[KnownHost] = []
    seen: set[tuple[str, str]] = set()
    skipped = list(legacy_result.skipped_lines)
    for h in legacy_result.hosts:
        error = _validate_single_host(h)
        if error is not None:
            skipped.append(f"{h.type}:{h.name} — {error}")
            continue
        key = (h.type, h.name)
        if key in seen:
            skipped.append(
                f"{h.type}:{h.name} — duplicate entry for type={h.type!r} name={h.name!r}"
            )
            continue
        seen.add(key)
        valid_hosts.append(h)

    _write_v2_file(registry_path, valid_hosts, legacy_result.unknown_raw)
    backup_path = _non_clobbering_backup_path()
    os.rename(legacy_path, backup_path)

    return MigrationReport(
        migrated_count=len(valid_hosts) + len(legacy_result.unknown_raw),
        backup_path=backup_path,
        skipped_lines=skipped,
        migrated_types=tuple(sorted({h.type for h in valid_hosts})),
    )


def migrate_if_needed() -> MigrationReport | None:
    """CLI-only trigger; no-op when ``registry.json`` already exists (FR-010)."""
    if get_registry_path().exists():
        return None
    if not get_known_hosts_path().exists():
        return None
    with registry_lock():
        return _migrate_locked()


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------


def _read_document(*, readonly: bool, allow_migrate: bool) -> _ParsedDocument:
    if readonly:
        registry_path = get_registry_path_readonly()
        legacy_path = get_known_hosts_path_readonly()
    else:
        registry_path = get_registry_path()
        legacy_path = get_known_hosts_path()

    registry_exists = registry_path.exists()
    legacy_exists = legacy_path.exists()

    if not registry_exists and not legacy_exists:
        return _ParsedDocument(hosts=[], unknown_raw=[], warnings=[], source_format="empty")

    if not registry_exists and legacy_exists:
        if allow_migrate:
            migrate_if_needed()
            return _read_document(readonly=readonly, allow_migrate=False)
        return _read_legacy_file(legacy_path)

    v2_parsed = _read_v2_file(registry_path)
    if legacy_exists:
        v2_parsed = _resolve_both_present(v2_parsed, legacy_path, readonly=readonly)
    return v2_parsed


def read_registry(*, readonly: bool = False) -> RegistryView:
    """Read the registry. See contracts/registry-accessor-api.md for semantics."""
    parsed = _read_document(readonly=readonly, allow_migrate=not readonly)
    return RegistryView(
        hosts=parsed.hosts,
        warnings=parsed.warnings,
        source_format=parsed.source_format,
        unknown_entries=len(parsed.unknown_raw),
        unknown=_unknown_summary(parsed.unknown_raw),
    )


def _unknown_summary(unknown_raw: list[dict[str, Any]]) -> tuple[UnknownTypeEntry, ...]:
    """Name and type of each unknown-type entry. Nothing in such an entry was
    validated, so a missing or non-string value reads ``?`` and control
    characters are replaced, keeping a terminal that prints it safe."""

    def text(value: object) -> str:
        if not isinstance(value, str) or not value:
            return "?"
        return "".join("?" if ord(c) < 32 or ord(c) == 127 else c for c in value)

    return tuple(
        UnknownTypeEntry(name=text(entry.get("name")), type=text(entry.get("type")))
        for entry in unknown_raw
    )


# ---------------------------------------------------------------------------
# Write
# ---------------------------------------------------------------------------


def _current_document_locked() -> _ParsedDocument:
    """Read current state while already holding ``registry_lock()``.

    Assumes ``_migrate_locked()`` has already run in this same lock scope.
    """
    registry_path = get_registry_path()
    legacy_path = get_known_hosts_path()

    if not registry_path.exists():
        return _ParsedDocument(hosts=[], unknown_raw=[], warnings=[], source_format="empty")

    v2_parsed = _read_v2_file(registry_path)
    if legacy_path.exists():
        v2_parsed = _resolve_both_present_locked(v2_parsed, legacy_path)
    return v2_parsed


def mutate_registry(mutator: Callable[[list[KnownHost]], list[KnownHost]]) -> RegistryView:
    """The only read-modify-write primitive (FR-017 lost-update-safe)."""
    with registry_lock():
        _migrate_locked()
        current = _current_document_locked()
        new_hosts = mutator(list(current.hosts))
        validate_hosts(new_hosts)
        _write_v2_file(get_registry_path(), new_hosts, current.unknown_raw)
        return RegistryView(
            hosts=new_hosts,
            warnings=[],
            source_format="v2",
            unknown_entries=len(current.unknown_raw),
            unknown=_unknown_summary(current.unknown_raw),
        )


def replace_registry(hosts: list[KnownHost], *, allow_empty: bool = False) -> RegistryView:
    """Wholesale replacement (web setup PUT apply).

    Web wholesale-replace semantics: this deliberately does NOT migrate or
    merge any legacy ``known_hosts`` file. The only caller (web setup
    ``_apply_payload``) removes the legacy mirror file explicitly afterward
    (contracts/mirror-payload-v2.md §3), so migrating it here would (a) leave a
    stray ``known_hosts.v1.bak`` on the service volume and (b) let a *malformed*
    stale mirror abort an otherwise-valid apply with a validation error. Only
    unknown-type entries already in ``registry.json`` are preserved.
    """
    if not hosts and not allow_empty:
        raise RegistryValidationError(
            "refusing to write an empty registry without allow_empty=True"
        )
    with registry_lock():
        registry_path = get_registry_path()
        unknown_raw = _read_v2_file(registry_path).unknown_raw if registry_path.exists() else []
        validate_hosts(hosts)
        _write_v2_file(registry_path, hosts, unknown_raw)
        return RegistryView(
            hosts=hosts,
            warnings=[],
            source_format="v2",
            unknown_entries=len(unknown_raw),
            unknown=_unknown_summary(unknown_raw),
        )
