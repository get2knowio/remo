"""providers/ide.py — `remo-host ide ...` through the host's transport (spec 032)."""

from __future__ import annotations

import pytest

from remo_cli.core.errors import OperationFailedError, PreconditionError
from remo_cli.core.remo_host_client import RemoHostCommandError, SshTransportError
from remo_cli.models.capability import RemoteCapability
from remo_cli.models.host import KnownHost
from remo_cli.providers import ide as provider

HOST = KnownHost("ssh", "box", "box.example", "dev", instance_id="1", access_mode="direct")
LABEL = "p0123456789ab"
OPEN = {
    "protocol_version": 1,
    "host_id": "h0123456789",
    "label": LABEL,
    "door_socket": "/home/dev/.local/state/remo/ide/door/door.sock",
    "door_port": None,
    "editors": 1,
    "secret": "S" * 30,
}


class _Calls:
    def __init__(self, replies: list[object]) -> None:
        self.replies = replies
        self.words: list[list[str]] = []
        self.timeouts: list[float | None] = []

    def __call__(self, prefix, words, *, timeout=None, **kw):  # noqa: ANN001, ANN003
        self.words.append(words)
        self.timeouts.append(timeout)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture(autouse=True)
def _transport(mocker):
    mocker.patch.object(provider, "_prefix", return_value=["ssh", "box"])


def _script(mocker, *replies):  # noqa: ANN001, ANN002
    calls = _Calls(list(replies))
    mocker.patch.object(provider, "run_remo_host_words", calls)
    return calls


def _caps(**kw) -> RemoteCapability:  # noqa: ANN003
    base = dict(
        protocol_version=1,
        host_tools_version="1",
        projects_root="/p",
        operations=["ide.open"],
        tmux=True,
        ide=True,
    )
    base.update(kw)
    return RemoteCapability(**base)


def test_a_capable_host_has_no_reason(mocker) -> None:
    mocker.patch.object(provider, "get_capabilities", return_value=_caps())
    assert provider.ide_unavailable_reason(HOST) is None


@pytest.mark.parametrize(
    ("caps", "reason"),
    [
        (dict(tmux=False), "tmux"),
        (dict(ide=False), "not installed"),
        (dict(operations=["capabilities"]), "not installed"),
    ],
)
def test_a_host_that_does_not_advertise_the_editor_needs_an_upgrade(mocker, caps, reason) -> None:
    mocker.patch.object(provider, "get_capabilities", return_value=_caps(**caps))
    assert reason in (provider.ide_unavailable_reason(HOST) or "")


def test_a_host_whose_tools_predate_capabilities_needs_an_upgrade(mocker) -> None:
    mocker.patch.object(
        provider,
        "get_capabilities",
        side_effect=RemoHostCommandError(4, "unsupported", verb="capabilities"),
    )
    assert "too old" in (provider.ide_unavailable_reason(HOST) or "")


def test_a_transport_failure_is_an_operation_failure_not_an_upgrade(mocker) -> None:
    mocker.patch.object(provider, "get_capabilities", side_effect=SshTransportError("timed out"))
    with pytest.raises(OperationFailedError, match="timed out"):
        provider.ide_unavailable_reason(HOST)
    mocker.patch.object(
        provider,
        "get_capabilities",
        side_effect=RemoHostCommandError(5, "boom", verb="capabilities"),
    )
    with pytest.raises(OperationFailedError):
        provider.ide_unavailable_reason(HOST)


def test_list_enabled_returns_only_names(mocker) -> None:
    calls = _script(
        mocker,
        {
            "protocol_version": 1,
            "projects": [{"name": "a"}, {"name": ""}, {"x": 1}, "junk", {"name": "b"}],
        },
    )
    assert provider.list_enabled(HOST) == ["a", "b"]
    assert calls.words == [["ide", "list", "--json"]]


def test_list_enabled_without_an_array_is_malformed(mocker) -> None:
    _script(mocker, {"protocol_version": 1})
    with pytest.raises(OperationFailedError, match="no 'projects'"):
        provider.list_enabled(HOST)


def test_status_is_typed_and_tolerates_unknowns(mocker) -> None:
    calls = _script(
        mocker,
        {
            "enabled": True,
            "devcontainer": True,
            "runtime": "deacon",
            "runtime_supported": True,
            "container": "running",
            "mounted": False,
            "terminals": 3,
            "editor": False,
            "editors": 2,
        },
        {
            "enabled": False,
            "devcontainer": False,
            "container": "weird",
            "mounted": None,
            "terminals": None,
            "editors": "x",
        },
    )
    st = provider.status(HOST, "app")
    assert (st.enabled, st.devcontainer, st.mounted, st.terminals, st.editors) == (
        True,
        True,
        False,
        3,
        2,
    )
    assert calls.words[0] == ["ide", "status", "--project", "app", "--json"]
    other = provider.status(HOST, "app")
    assert (
        other.mounted is None
        and other.terminals is None
        and other.editors == 0
        and other.enabled is False
    )


def test_enable_reports_the_git_exclusion(mocker) -> None:
    calls = _script(
        mocker, {"enabled": True, "excluded": True}, {"enabled": True, "excluded": False}
    )
    assert provider.enable(HOST, "app") is True
    assert provider.enable(HOST, "app") is False
    assert calls.words[0] == ["ide", "enable", "--project", "app", "--json"]


def test_open_builds_the_host_call_and_validates_the_reply(mocker) -> None:
    calls = _script(mocker, dict(OPEN))
    result = provider.open_editor(HOST, "app", door="unix", mint=True, recreate=False)
    assert calls.words == [["ide", "open", "--project", "app", "--door", "unix", "--json"]]
    assert calls.timeouts == [provider.OPEN_TIMEOUT_S]
    assert (result.label, result.host_id, result.door_socket, result.door_port, result.editors) == (
        LABEL,
        "h0123456789",
        OPEN["door_socket"],
        None,
        1,
    )
    assert result.secret == "S" * 30


def test_open_flags_no_mint_and_recreate(mocker) -> None:
    calls = _script(mocker, {**OPEN, "secret": None})
    result = provider.open_editor(HOST, "app", door="tcp:5000", mint=False, recreate=True)
    assert calls.words[0][-3:] == ["--json", "--no-mint", "--recreate"]
    assert result.secret is None


def test_an_open_reply_without_workspace_fields_is_as_before(mocker) -> None:
    _script(mocker, dict(OPEN))
    result = provider.open_editor(HOST, "app", door="unix", mint=True, recreate=False)
    assert (result.workspace, result.folder, result.workspaces) == (None, None, ())


def test_the_open_reply_names_the_workspace_and_the_candidates(mocker) -> None:
    _script(
        mocker,
        {
            **OPEN,
            "workspace": "/workspaces/app/u.code-workspace",
            "folder": None,
            "workspaces": ["u.code-workspace", "", 7],
        },
    )
    result = provider.open_editor(HOST, "app", door="unix", mint=True, recreate=False)
    assert result.workspace == "/workspaces/app/u.code-workspace"
    assert result.workspaces == ("u.code-workspace",)


@pytest.mark.parametrize("bad", ["relative.code-workspace", 7, "/a\nb"])
def test_an_invalid_workspace_or_folder_path_is_refused(mocker, bad) -> None:
    for key in ("workspace", "folder"):
        _script(mocker, {**OPEN, key: bad})
        with pytest.raises(OperationFailedError, match=key):
            provider.open_editor(HOST, "app", door="unix", mint=True, recreate=False)


def test_workspace_and_folder_reach_a_host_that_advertises_them(mocker) -> None:
    mocker.patch.object(
        provider, "get_capabilities", return_value=_caps(operations=["ide.open", "ide.workspace"])
    )
    calls = _script(mocker, dict(OPEN), dict(OPEN))
    provider.open_editor(
        HOST, "app", door="unix", mint=True, recreate=False, workspace="w/u.code-workspace"
    )
    provider.open_editor(HOST, "app", door="unix", mint=True, recreate=False, folder=True)
    assert calls.words[0][-2:] == ["--workspace", "w/u.code-workspace"]
    assert calls.words[1][-1] == "--folder"


@pytest.mark.parametrize("choice", [dict(workspace="u.code-workspace"), dict(folder=True)])
def test_a_host_without_the_workspace_operation_is_told_to_upgrade(mocker, choice) -> None:
    mocker.patch.object(provider, "get_capabilities", return_value=_caps())
    calls = _script(mocker)
    with pytest.raises(PreconditionError, match="too old for --"):
        provider.open_editor(HOST, "app", door="unix", mint=True, recreate=False, **choice)
    assert calls.words == []  # nothing was opened


def test_no_choice_asks_no_capability(mocker) -> None:
    caps = mocker.patch.object(provider, "get_capabilities")
    _script(mocker, dict(OPEN))
    provider.open_editor(HOST, "app", door="unix", mint=True, recreate=False)
    assert not caps.called


@pytest.mark.parametrize(
    "patch",
    [
        {"label": "nope"},
        {"host_id": "nope"},
        {"secret": "short"},
        {"door_socket": None},  # neither socket nor port
        {"door_port": 5000},  # both
        {"door_socket": 7},
    ],
)
def test_a_malformed_open_reply_is_refused(mocker, patch) -> None:
    _script(mocker, {**OPEN, **patch})
    with pytest.raises(OperationFailedError):
        provider.open_editor(HOST, "app", door="unix", mint=True, recreate=False)


def test_a_local_door_reply_carries_a_port_not_a_socket(mocker) -> None:
    _script(mocker, {**OPEN, "door_socket": None, "door_port": 5000})
    result = provider.open_editor(HOST, "app", door="tcp:5000", mint=True, recreate=False)
    assert result.door_port == 5000 and result.door_socket is None
    _script(mocker, {**OPEN, "door_socket": None, "door_port": 80})
    with pytest.raises(OperationFailedError, match="door port"):
        provider.open_editor(HOST, "app", door="tcp:5000", mint=True, recreate=False)


@pytest.mark.parametrize(
    ("code", "needle"),
    [
        (10, "not enabled"),
        (11, "--devcontainer-runtime deacon"),
        (12, "image cannot run the editor"),
        (13, "matching uid"),
        (14, "not installed"),
        (16, "stop it first"),
        (17, "container engine"),
        (18, "workspace file was not found"),
    ],
)
def test_each_open_refusal_is_a_precondition_error_with_the_hosts_line(
    mocker, code, needle
) -> None:
    _script(mocker, RemoHostCommandError(code, "remo-ide: the host's own words\n", verb="ide open"))
    with pytest.raises(PreconditionError) as exc:
        provider.open_editor(HOST, "app", door="unix", mint=True, recreate=False)
    assert needle in str(exc.value) and "the host's own words" in str(exc.value)
    assert not isinstance(exc.value, provider.NeedsRecreate)


def test_exit_15_is_the_recreate_refusal(mocker) -> None:
    _script(mocker, RemoHostCommandError(15, "recreated\n", verb="ide open"))
    with pytest.raises(provider.NeedsRecreate, match="recreated"):
        provider.open_editor(HOST, "app", door="unix", mint=True, recreate=False)
    assert issubclass(provider.NeedsRecreate, PreconditionError)


def test_exit_5_is_an_operation_failure_naming_the_hosts_message(mocker) -> None:
    _script(
        mocker,
        RemoHostCommandError(
            5, "remo-ide: the editor failed to start (see /x/log)\n", verb="ide open"
        ),
    )
    with pytest.raises(OperationFailedError, match=r"see /x/log"):
        provider.open_editor(HOST, "app", door="unix", mint=True, recreate=False)


def test_exit_3_is_a_precondition_error(mocker) -> None:
    _script(mocker, RemoHostCommandError(3, "unknown project: app\n", verb="ide status"))
    with pytest.raises(PreconditionError, match="unknown project"):
        provider.status(HOST, "app")


def test_exit_4_names_the_upgrade_command(mocker) -> None:
    _script(mocker, RemoHostCommandError(4, "unsupported\n", verb="ide list"))
    with pytest.raises(PreconditionError, match="too old for the browser editor"):
        provider.list_enabled(HOST)


def test_a_transport_failure_is_an_operation_failure(mocker) -> None:
    _script(mocker, SshTransportError("ssh exited 255"))
    with pytest.raises(OperationFailedError, match="255"):
        provider.stop(HOST)


def test_stop_and_logout(mocker) -> None:
    calls = _script(
        mocker,
        {"editors_stopped": 2, "door_stopped": True},
        {"editors_stopped": "x"},
        {"logged_out": True},
    )
    assert provider.stop(HOST) == (2, True)
    assert provider.stop(HOST) == (0, False)
    provider.logout(HOST)
    assert calls.words == [
        ["ide", "stop", "--json"],
        ["ide", "stop", "--json"],
        ["ide", "logout", "--json"],
    ]


def test_the_module_has_no_click_or_exit() -> None:
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(provider))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            names = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
            assert not any(n.split(".")[0] == "click" for n in names)
        if isinstance(node, ast.Call):
            assert ast.unparse(node.func) not in {"sys.exit", "input", "print", "exit"}


def test_status_reports_the_port_of_a_running_loopback_door(mocker) -> None:
    _script(
        mocker,
        {"enabled": True, "door_port": 50123},
        {"enabled": True, "door_port": "x"},
        {"enabled": True, "door_port": 80},
        {"enabled": True},
    )
    assert provider.status(HOST, "app").door_port == 50123
    for _ in range(3):
        assert provider.status(HOST, "app").door_port is None


def test_stop_waits_as_long_as_the_host_waits_for_the_editors(mocker) -> None:
    calls = _script(mocker, {"editors_stopped": 3, "door_stopped": True})
    assert provider.stop(HOST) == (3, True)
    # remo-ide stop waits up to 150 seconds for every supervisor together.
    assert calls.timeouts == [provider.STOP_TIMEOUT_S]
    assert provider.STOP_TIMEOUT_S > 150


# ---------------------------------------------------------------------------
# Shared non-interactive decisions (spec 042): local_door_port, open_blocker
# ---------------------------------------------------------------------------


def _status(**over):  # noqa: ANN003
    base = {
        "project": "app",
        "enabled": True,
        "devcontainer": True,
        "runtime": "deacon",
        "runtime_supported": True,
        "container": "running",
        "mounted": True,
        "terminals": 0,
        "editor": False,
        "editors": 0,
    }
    base.update(over)
    return provider.IdeStatus(**base)


class TestLocalDoorPort:
    def test_none_running_none_requested_picks_a_free_port(self, mocker):
        choose = mocker.patch.object(provider.workstation, "choose_port", return_value=41000)
        assert provider.local_door_port(HOST, None, None) == 41000
        choose.assert_called_once_with(None)

    def test_none_running_requested_is_validated_by_choose_port(self, mocker):
        choose = mocker.patch.object(provider.workstation, "choose_port", return_value=41001)
        assert provider.local_door_port(HOST, 41001, None) == 41001
        choose.assert_called_once_with(41001)

    def test_running_door_port_is_used_without_asking_for_another(self, mocker):
        choose = mocker.patch.object(provider.workstation, "choose_port")
        assert provider.local_door_port(HOST, None, 41002) == 41002
        assert provider.local_door_port(HOST, 41002, 41002) == 41002
        choose.assert_not_called()

    def test_a_different_requested_port_while_running_names_port_and_stop(self):
        with pytest.raises(PreconditionError) as e:
            provider.local_door_port(HOST, 41003, 41002)
        assert "--port 41002" in str(e.value) and "--stop" in str(e.value)


class TestOpenBlocker:
    def test_an_openable_project_has_no_blocker(self):
        assert provider.open_blocker(HOST, _status()) is None

    def test_not_enabled_names_the_enable_step(self):
        b = provider.open_blocker(HOST, _status(enabled=False))
        assert b is not None and b.kind == "not-enabled"
        assert b.next_step == "remo ide box -p app"

    def test_runtime_unsupported_names_deacon(self):
        b = provider.open_blocker(HOST, _status(runtime_supported=False))
        assert b is not None and b.kind == "runtime-unsupported"
        assert "--devcontainer-runtime deacon" in b.next_step
        assert "--devcontainer-runtime deacon" in b.message

    @pytest.mark.parametrize("container", ["running", "stopped"])
    def test_a_container_without_the_mounts_needs_recreating(self, container):
        b = provider.open_blocker(HOST, _status(mounted=False, container=container))
        assert b is not None and b.kind == "needs-recreate"
        assert b.next_step == "remo ide box -p app"

    @pytest.mark.parametrize("container", ["absent", "none", "unknown"])
    def test_no_container_to_recreate_is_not_a_blocker(self, container):
        assert provider.open_blocker(HOST, _status(mounted=False, container=container)) is None

    def test_unknown_mount_state_is_not_a_blocker(self):
        assert provider.open_blocker(HOST, _status(mounted=None)) is None

    def test_no_devcontainer_is_a_blocker_for_home(self):
        b = provider.open_blocker(HOST, _status(devcontainer=False, mounted=None))
        assert b is not None and b.kind == "no-devcontainer"
        assert "box" in b.next_step

    def test_remo_ide_does_not_require_a_devcontainer(self):
        assert provider.open_blocker(HOST, _status(devcontainer=False), require_devcontainer=False) is None

    def test_runtime_flag_is_ignored_without_a_devcontainer(self):
        st = _status(devcontainer=False, runtime_supported=False, mounted=None)
        assert provider.open_blocker(HOST, st, require_devcontainer=False) is None

    def test_decisions_are_made_without_changing_anything(self, mocker):
        run = mocker.patch.object(provider, "run_remo_host_words")
        provider.open_blocker(HOST, _status(enabled=False))
        run.assert_not_called()
