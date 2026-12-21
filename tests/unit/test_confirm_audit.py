"""Every confirmation call site is reviewed (spec 039 FR-006).

All of them go through ``core.output.confirm`` (or a callable standing in for
it), which declines on end of input and says so on stderr. This audit lists
each call site by file and enclosing function; a new or moved ``confirm(``
fails here until someone checks that the prompt guards a change, that a
closed stdin means "no", and — where the command offers ``--yes`` — that the
call passes ``yes_flag="--yes"`` so the decline message names it.

Sites without ``yes_flag`` are deliberate, with the reason recorded:
plugins (they must keep loading on a remo-cli whose ``confirm`` predates the
keyword), injected callables (``providers/connector.py`` gets a wrapper from
its CLI that passes it), and prompts whose command has no ``--yes``.
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

#: (path, enclosing function) -> (number of calls, passes yes_flag, why)
REVIEWED: dict[tuple[str, str], tuple[int, bool, str]] = {
    ("src/remo_cli/cli/connector.py", "unenroll_cmd"): (
        1,
        True,
        "wrapper handed to providers/connector",
    ),
    ("src/remo_cli/cli/ide.py", "_ask"): (
        1,
        True,
        "remo ide --yes; the one place the command asks (enable, upgrade, recreate); EOF declines",
    ),
    ("src/remo_cli/cli/jobs.py", "cancel"): (1, True, "remo jobs cancel --yes"),
    ("src/remo_cli/cli/projects.py", "move.ask"): (
        1,
        True,
        "remo projects move --yes; --json never reaches it",
    ),
    ("src/remo_cli/cli/projects.py", "backups_remove"): (1, True, "remo projects backups remove --yes"),
    ("src/remo_cli/cli/preconnect.py", "check_host_tools"): (
        3,
        False,
        "upgrade offers on connect (remo shell / remo resume); no --yes on shell",
    ),
    ("src/remo_cli/cli/providers/factory.py", "_build_snapshot_group._build_mutating.run"): (
        1,
        True,
        "snapshot restore/delete --yes",
    ),
    ("src/remo_cli/core/lifecycle.py", "run_destroy"): (1, True, "destroy --yes"),
    ("src/remo_cli/core/reconcile.py", "gate_consent"): (
        1,
        False,
        "only on a TTY; non-TTY is NON_INTERACTIVE",
    ),
    ("src/remo_cli/core/snapshot.py", "handle_destroy_snapshot_cleanup"): (
        1,
        False,
        "--yes means keep snapshots, not delete",
    ),
    ("src/remo_cli/core/web_adopt.py", "_push_flow"): (
        1,
        False,
        "deprecated web console, interactive only",
    ),
    ("src/remo_cli/core/web_sync.py", "gate_deletion_consent"): (
        1,
        False,
        "deprecated web console",
    ),
    ("src/remo_cli/core/web_sync.py", "_handle_pulled_hosts"): (1, False, "deprecated web console"),
    ("src/remo_cli/providers/added.py", "add"): (1, True, "remo add --yes"),
    ("src/remo_cli/providers/added.py", "configure"): (1, True, "remo configure --yes"),
    ("src/remo_cli/providers/added.py", "remove"): (2, True, "remo remove --yes"),
    ("src/remo_cli/providers/added.py", "_forget_provider_entry"): (
        1,
        True,
        "remo remove --forget --yes",
    ),
    ("src/remo_cli/providers/project_move.py", "_ask"): (
        1,
        False,
        "injected callable from the CLI",
    ),
    ("src/remo_cli/providers/connector.py", "unenroll"): (
        1,
        False,
        "injected callable from the CLI",
    ),
    ("src/remo_cli/providers/incus.py", "snapshot_restore_legacy"): (
        1,
        False,
        "legacy path, guarded by auto_confirm",
    ),
    ("src/remo_cli/providers/incus.py", "snapshot_delete_legacy"): (
        1,
        False,
        "legacy path, guarded by auto_confirm",
    ),
    ("src/remo_cli/providers/local.py", "configure_ssh_resume"): (
        1,
        True,
        "remo local setup --yes",
    ),
    ("src/remo_cli/providers/local.py", "offer_install"): (
        1,
        True,
        "spec 043: remo local check/setup --yes; the one install prompt, default no, EOF "
        "declines; never reached without a terminal or with --json",
    ),
    ("src/remo_cli/providers/proxmox.py", "snapshot_restore_legacy"): (
        1,
        False,
        "legacy path, guarded by auto_confirm",
    ),
    ("src/remo_cli/providers/proxmox.py", "snapshot_delete_legacy"): (
        1,
        False,
        "legacy path, guarded by auto_confirm",
    ),
    ("src/remo_cli/providers/self_update.py", "run_self_update"): (
        1,
        True,
        "remo self-update --yes",
    ),
    ("plugins/ec2/src/remo_provider_ec2/provider.py", "stop"): (
        1,
        False,
        "plugin: older-core compatible",
    ),
    ("plugins/ec2/src/remo_provider_ec2/provider.py", "reboot"): (
        1,
        False,
        "plugin: older-core compatible",
    ),
    ("plugins/ec2/src/remo_provider_ec2/provider.py", "snapshot_restore_legacy"): (
        1,
        False,
        "plugin",
    ),
    ("plugins/ec2/src/remo_provider_ec2/provider.py", "snapshot_delete_legacy"): (
        1,
        False,
        "plugin",
    ),
    ("plugins/hetzner/src/remo_provider_hetzner/provider.py", "snapshot_restore_legacy"): (
        1,
        False,
        "plugin",
    ),
    ("plugins/hetzner/src/remo_provider_hetzner/provider.py", "snapshot_delete_legacy"): (
        1,
        False,
        "plugin",
    ),
}


def _call_sites() -> tuple[Counter[tuple[str, str]], dict[tuple[str, str], set[bool]]]:
    counts: Counter[tuple[str, str]] = Counter()
    yes_flags: dict[tuple[str, str], set[bool]] = {}
    roots = [REPO / "src" / "remo_cli", *sorted((REPO / "plugins").glob("*/src"))]

    def visit(node: ast.AST, path: str, scope: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, path, [*scope, child.name])
                continue
            if isinstance(child, ast.Call):
                func = child.func
                name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
                if name == "confirm":
                    key = (path, ".".join(scope))
                    counts[key] += 1
                    yes_flags.setdefault(key, set()).add(
                        any(k.arg == "yes_flag" for k in child.keywords)
                    )
            visit(child, path, scope)

    for root in roots:
        for file in sorted(root.rglob("*.py")):
            visit(ast.parse(file.read_text()), file.relative_to(REPO).as_posix(), [])
    return counts, yes_flags


def test_every_confirmation_site_is_reviewed():
    counts, _ = _call_sites()
    unreviewed = sorted(set(counts) - set(REVIEWED))
    assert not unreviewed, (
        f"review these confirm() call sites and add them to REVIEWED: {unreviewed}"
    )
    gone = sorted(set(REVIEWED) - set(counts))
    assert not gone, f"these reviewed sites no longer exist; drop them from REVIEWED: {gone}"
    for key, count in counts.items():
        assert count == REVIEWED[key][0], (
            f"{key}: {count} confirm() calls, {REVIEWED[key][0]} reviewed"
        )


def test_yes_flag_is_passed_where_reviewed():
    _, yes_flags = _call_sites()
    for key, (_, expected, why) in REVIEWED.items():
        assert yes_flags[key] == {expected}, f"{key} ({why}): yes_flag expected={expected}"
