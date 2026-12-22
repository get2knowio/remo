"""The pre-connect steps shared by ``remo shell``, ``remo resume`` and ``remo ide``.

One place for what happens between resolving a host and talking to it
(spec 028 FR-014, spec 032 FR-002, issue #372):

1. :func:`pre_connect` — the refusals that need no network (a bad or taken
   ``-L``), then the instance auto-start through the shared consent gate
   (:func:`auto_start_host`, ``core.start_consent``).
2. :func:`check_host_tools` — `remo shell`'s host-scripts version check with
   its upgrade offer, and the pending tmux-switch notice.
3. :func:`run_tools_upgrade` / :func:`upgrade_tools_reporting` — the one
   upgrade both `remo shell`'s offer and `remo ide`'s capability offer run,
   with the same failure line.

It lives in ``cli/`` rather than ``core/`` because the upgrade dispatches to
provider modules, which core never imports. ``remo home`` does not use it:
it lists hosts nobody named and has its own consent path (spec 042 FR-024).
``remo ide HOST --stop`` / ``--logout`` do not either: stopping must never
start a stopped instance.
"""

from __future__ import annotations

import functools
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    from remo_cli.models.host import KnownHost

__all__ = [
    "auto_start_host",
    "check_host_tools",
    "exit_on_provider_error",
    "pre_connect",
    "run_tools_upgrade",
    "upgrade_command_hint",
    "upgrade_tools_reporting",
]


def exit_on_provider_error(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Print a ``ProviderError`` and exit with its code.

    ``remo shell`` / ``remo resume`` are not provider commands, so they have no
    ``provider_command`` wrapper; the typed refusals the local host raises
    (setup not completed, ``-L`` on the local host) must still end as one
    actionable line, never a traceback.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        from remo_cli.core.errors import ProviderError  # noqa: PLC0415
        from remo_cli.core.output import print_error  # noqa: PLC0415

        try:
            return fn(*args, **kwargs)
        except ProviderError as e:
            print_error(str(e))
            raise SystemExit(e.exit_code) from e

    return wrapper


def auto_start_host(host):  # noqa: ANN001, ANN201
    """Start a stopped instance before anything talks to it; return the
    refreshed host (new IP). The provider decides, through its
    ``ConnectionSpec.pre_connect_hook``; a no-op for a provider without one.

    Shared by ``remo shell``, ``remo ide`` and ``remo resume`` (through
    :func:`pre_connect`), which must start the instance *before* its host
    lookup or the lookup hits a stopped box / stale IP and falls back instead
    of resuming (spec 028 FR-014).

    The decision goes through ``core.start_consent``, the gate ``remo home``
    uses too (#379). The command names the host, which is the person's request
    to connect and so to start it: ``confirmed=True``, no prompt, as before.
    When a start is about to happen on a billable host, the provider's cost
    notice is printed once on stderr first (owner decision 2026-12-21;
    :func:`~remo_cli.core.start_consent.notice_before_start`).
    """
    from remo_cli.core import start_consent  # noqa: PLC0415
    from remo_cli.core.errors import ProviderError  # noqa: PLC0415
    from remo_cli.core.output import print_error, print_warning  # noqa: PLC0415
    from remo_cli.core.ssh import run_pre_connect_hook  # noqa: PLC0415

    try:
        decision = start_consent.gate_start(host, confirmed=True)
        notice = start_consent.notice_before_start(decision, host)
        if notice:
            # stderr, never stdout; a notice, not a question (spec 039 FR-031).
            print_warning(notice)
        return run_pre_connect_hook(host)
    except ProviderError as e:
        print_error(str(e))
        raise SystemExit(e.exit_code) from e


def pre_connect(
    host: KnownHost,
    *,
    tunnels: tuple[str, ...] | list[str] = (),
    auto_started: bool = False,
) -> KnownHost:
    """Run the steps every connecting command takes first; return the host
    to connect to (refreshed when the instance was started).

    *tunnels*: ``-L`` requests, refused before anything connects — no
    instance auto-start, version probe or upgrade offer first (spec 037
    FR-004); a refusal is one line and its exit code. *auto_started*: the
    caller already ran this on *host* (resume does, before its lookup), so
    the instance-state query is not repeated.
    """
    if tunnels:
        from remo_cli.core.ssh import preflight_tunnels  # noqa: PLC0415

        exit_on_provider_error(preflight_tunnels)(host, tunnels)

    if not auto_started:
        host = auto_start_host(host)
    return host


def check_host_tools(
    host: KnownHost,
    *,
    no_update_check: bool,
    terminal_selection: bool = False,
) -> bool:
    """`remo shell`'s host-scripts check before it connects; return whether
    the host asks for the project menu as an explicit command (spec 030).

    With *terminal_selection* (``--new`` / ``--terminal``) the host must
    support terminal selection, or the connection is refused. Otherwise,
    unless *no_update_check*, the host's tools version is compared with this
    client's and an upgrade is offered when the host is behind.
    """
    from remo_cli.core.config import LOCAL_HOST_TYPE  # noqa: PLC0415
    from remo_cli.core.errors import OperationFailedError, PreconditionError  # noqa: PLC0415
    from remo_cli.core.output import confirm, print_warning  # noqa: PLC0415
    from remo_cli.core.ssh import probe_host_tools  # noqa: PLC0415
    from remo_cli.core.version import get_current_version, version_is_newer  # noqa: PLC0415

    # Pre-shell remote version check.
    #
    # Applies to every host type, added SSH hosts included. Feature 014 skipped
    # type="ssh" outright on the premise that such hosts "have no remo-managed
    # tooling" — true then, false since 022 gave them `remo configure`, which
    # runs the same shared `tasks/configure_dev_tools.yml` role list every
    # provider upgrade runs and writes the very `~/.remo-version` marker this
    # check reads. A configured added host is version-managed like any other,
    # and skipping it meant an arbitrarily stale one was never surfaced.
    #
    # What survives from FR-011 is narrower and lives in the no-marker branch
    # below: an added host that was never configured is a plain SSH box by the
    # operator's choice, and still drops straight into a login shell.
    menu_command = False
    pending_switch = False
    pending_host_kind: str | None = None
    if not terminal_selection:
        from remo_cli.core.stale_scripts import mark_reported  # noqa: PLC0415

        # This check compares the versions itself (and offers the upgrade), or
        # the person turned it off: the shared stale-scripts warning that the
        # connection would otherwise print stays silent for this host.
        mark_reported(host)
    if terminal_selection:
        probe = probe_host_tools(host)
        if probe.error is not None:
            raise OperationFailedError(
                f"Could not check terminal selection on '{host.name}': {probe.error}"
            )
        if probe.info.multiplexer != "tmux" or not probe.info.terminal_selection:
            command = upgrade_command_hint(host, host_kind=probe.info.host_kind)
            raise PreconditionError(
                f"Host '{host.name}' does not support terminal selection yet. Run: {command}"
            )
    elif not no_update_check:
        local_version = get_current_version()
        # The probe also carries the host-info record (spec 030), so it runs
        # even when the local version is unknown; only the comparison is skipped.
        probe = probe_host_tools(host)
        menu_command = probe.info.menu_command
        # A configured host (it has a version marker) that has not switched from
        # Zellij to tmux yet (spec 033, FR-082): said once below, no new SSH call.
        pending_host_kind = (
            "local" if probe.info.is_local_managed and host.type != LOCAL_HOST_TYPE else None
        )
        pending_switch = (
            probe.error is None and probe.version is not None and probe.info.multiplexer != "tmux"
        )
        if local_version != "unknown":
            remote_version, remote_err = probe.version, probe.error
            # A host set up by `remo local setup` is upgraded by running that
            # on the host itself; remo configure/upgrade would fight it.
            locally_managed = probe.info.is_local_managed and host.type != LOCAL_HOST_TYPE

            should_update = False
            if remote_err is not None:
                # SSH itself failed — we can't tell whether the marker exists
                # or what version is on the box. Don't prompt to update from
                # an unknown baseline; surface the error so the user can fix
                # it (DNS, host key, auth, ...) and re-run.
                print_warning(
                    f"Could not check tools version on '{host.name}':\n"
                    f"  {remote_err}\n"
                    f"  Skipping update check; proceeding with connection."
                )
            elif remote_version is None and host.type == LOCAL_HOST_TYPE:
                # Unlike an added SSH host (a plain box by choice), the local
                # host's scripts ARE remo's: no marker means setup never
                # completed, and `remo shell` cannot work without them.
                raise PreconditionError(
                    "remo local setup has not completed on this machine — run: remo local setup"
                )
            elif remote_version is None and host.type == "ssh":
                # An added host with no marker was never `remo configure`d.
                # Prompting to configure a box the operator deliberately left
                # unmanaged would nag on every single connect, so stay silent
                # (FR-011). Once configured it has a marker and takes the
                # ordinary comparison branches below.
                pass
            elif remote_version is None and locally_managed:
                _warn_locally_managed(host, "has no version info")
            elif remote_version is None:
                # No marker file on remote
                should_update = confirm(
                    f"Instance '{host.name}' has no version info. "
                    f"Run `{upgrade_command_hint(host)}`?",
                    default=True,
                )
            elif version_is_newer(local_version, remote_version) and locally_managed:
                _warn_locally_managed(
                    host, f"tools are v{remote_version}, local is v{local_version}"
                )
            elif version_is_newer(local_version, remote_version):
                # Remote is behind local
                should_update = confirm(
                    f"Instance '{host.name}' tools are v{remote_version}, "
                    f"local is v{local_version}. Run `{upgrade_command_hint(host)}`?",
                    default=True,
                )
            elif version_is_newer(remote_version, local_version):
                # Remote is ahead of local
                print_warning(
                    f"Instance '{host.name}' has newer tools (v{remote_version}) "
                    f"than your client (v{local_version}). "
                    f"Consider: remo self-update"
                )

            if should_update:
                from remo_cli.core.errors import ProviderError  # noqa: PLC0415

                try:
                    upgrade_tools_reporting(host)
                    pending_switch = False  # the upgrade says what happened itself
                except ProviderError as e:
                    # The playbook log has already been dumped, but the SSH
                    # connection (and any remote project picker) would scroll
                    # it offscreen immediately. Pause so the user can read it.
                    if not confirm(
                        "Connect anyway?",
                        default=False,
                    ):
                        raise SystemExit(e.exit_code) from e

    if pending_switch:
        print_warning(
            f"This host still uses Zellij: its switch to tmux is pending (live "
            f"sessions: run `{upgrade_command_hint(host, host_kind=pending_host_kind)}` "
            f"after ending them)."
        )
    return menu_command


def _warn_locally_managed(host, what: str) -> None:  # noqa: ANN001
    """Advice for a host that `remo local setup` manages (spec 030 FR-011)."""
    from remo_cli.core.output import print_warning  # noqa: PLC0415

    print_warning(
        f"Instance '{host.name}' {what}. It is managed from its own machine: "
        f"run `{upgrade_command_hint(host, host_kind='local')}` to update it."
    )


def upgrade_command_hint(host, *, host_kind: str | None = None) -> str:  # noqa: ANN001
    """Render the exact command that accepting the prompt will run (SC-003).

    The spelling itself lives in
    :func:`remo_cli.core.known_hosts.upgrade_command_for` so the web console
    and the configure guard name the same command (#243).
    """
    from remo_cli.core.known_hosts import upgrade_command_for  # noqa: PLC0415

    return upgrade_command_for(host, host_kind=host_kind)


def upgrade_tools_reporting(host) -> None:  # noqa: ANN001
    """:func:`run_tools_upgrade`, printing the one failure line both
    `remo shell` and `remo ide` show before the ``ProviderError`` propagates.

    The caller decides what a failure means: `remo shell` asks whether to
    connect anyway, `remo ide` stops."""
    from remo_cli.core.errors import ProviderError  # noqa: PLC0415
    from remo_cli.core.output import print_error  # noqa: PLC0415

    try:
        run_tools_upgrade(host)
    except ProviderError as e:
        print_error(f"Tools upgrade for '{host.name}' failed: {e}")
        raise


def run_tools_upgrade(host) -> None:  # noqa: ANN001
    """Refresh remo's tooling on *host*, whichever kind of host it is.

    Two paths onto the same shared ``tasks/configure_dev_tools.yml`` role list:
    ``providers.added.configure()`` for an added (type="ssh") host, and the
    provider's own ``update_entry()`` for a managed one. Must stay in step with
    :func:`upgrade_command_hint`, which promises the user exactly one of them.

    Raises :class:`~remo_cli.core.errors.ProviderError` on failure (including
    an unrecognized provider type — no more silent no-op).
    """
    from remo_cli.core.errors import PreconditionError  # noqa: PLC0415
    from remo_cli.core.output import print_info  # noqa: PLC0415
    from remo_cli.core.provider_registry import get_provider, is_provider_type  # noqa: PLC0415

    print_info(f"Upgrading instance '{host.name}'...")

    from remo_cli.core.config import LOCAL_HOST_TYPE  # noqa: PLC0415

    if host.type == LOCAL_HOST_TYPE:
        from remo_cli.providers import local  # noqa: PLC0415

        # `remo local setup` is idempotent and never escalates, so the
        # confirmed prompt is all the consent it needs.
        local.setup(assume_yes=True)
        return

    if host.type == "ssh":
        from remo_cli.providers import added  # noqa: PLC0415

        # assume_yes: the caller already confirmed the named `remo configure`
        # command. configure()'s own prompt warns about apt-upgrade and
        # passwordless sudo — consent the operator necessarily gave when this
        # host was first configured, which is what put the marker there that
        # brought us here. Provider upgrades don't re-prompt either.
        added.configure(name=host.name, assume_yes=True)
        return

    if not is_provider_type(host.type):
        raise PreconditionError(
            f"Unknown provider type '{host.type}' for '{host.name}'; cannot upgrade tools."
        )

    module = get_provider(host.type)
    module.update_entry(host)
