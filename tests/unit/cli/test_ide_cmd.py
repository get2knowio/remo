"""CLI-layer tests for `remo ide` (spec 032, contracts/cli.md)."""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from remo_cli.cli.ide import ide
from remo_cli.core import ide as core_ide
from remo_cli.core.config import LOCAL_HOST_TYPE
from remo_cli.core.errors import OperationFailedError
from remo_cli.models.host import KnownHost
from remo_cli.providers import ide as provider
from tests.conftest import seed_registry

HOST = KnownHost("ssh", "box", "box.example", "dev", instance_id="1", access_mode="direct")
LOCAL = KnownHost(LOCAL_HOST_TYPE, "local", "localhost", "me", access_mode="direct")
LABEL = "p0123456789ab"
HOST_ID = "h0123456789"
SECRET = "Z" * 30
SOCKET = "/home/dev/.local/state/remo/ide/door/door.sock"


def _status(**kw):  # noqa: ANN003, ANN202
    base = dict(
        project="app",
        enabled=True,
        devcontainer=True,
        runtime="deacon",
        runtime_supported=True,
        container="running",
        mounted=True,
        terminals=2,
        editor=False,
        editors=0,
    )
    base.update(kw)
    return provider.IdeStatus(**base)


def _opened(**kw):  # noqa: ANN003, ANN202
    base = dict(
        host_id=HOST_ID, label=LABEL, door_socket=SOCKET, door_port=None, editors=1, secret=SECRET
    )
    base.update(kw)
    return provider.OpenResult(**base)


class FakeForward:
    instances: list[FakeForward] = []
    ready_error: Exception | None = None
    wait_error: BaseException | None = None

    def __init__(self, argv, port):  # noqa: ANN001
        self.argv, self.port = argv, port
        self.started = self.closed = False
        FakeForward.instances.append(self)

    def start(self) -> None:
        self.started = True

    def wait_ready(self) -> None:
        if FakeForward.ready_error:
            raise FakeForward.ready_error

    def wait(self) -> int:
        if FakeForward.wait_error:
            raise FakeForward.wait_error
        return 0

    def close(self) -> None:
        self.closed = True

    def __enter__(self):  # noqa: ANN204
        return self

    def __exit__(self, *exc) -> None:  # noqa: ANN002
        self.close()


class World:
    """Everything `remo ide` reaches, replaced; records what it was asked."""

    def __init__(self, mocker, host: KnownHost) -> None:  # noqa: ANN001
        FakeForward.instances = []
        FakeForward.ready_error = None
        FakeForward.wait_error = None
        self.opened_urls: list[str] = []
        self.browser = True
        self.open_calls: list[dict] = []
        self.open_targets: list[dict] = []
        self.enabled: list[str] = []
        self.started_hosts: list[KnownHost] = []
        self.upgrades: list[KnownHost] = []
        self.statuses = [_status()]
        self.projects = ["app"]
        self.reasons = [None]
        self.open_results = [_opened()]
        mocker.patch("remo_cli.core.ssh.resolve_remo_host", return_value=host)
        mocker.patch(
            "remo_cli.cli.preconnect.auto_start_host",
            side_effect=lambda h: self.started_hosts.append(h) or h,
        )
        mocker.patch(
            "remo_cli.cli.preconnect.run_tools_upgrade",
            side_effect=lambda h: self.upgrades.append(h),
        )
        mocker.patch.object(
            provider,
            "ide_unavailable_reason",
            side_effect=lambda h: self.reasons.pop(0) if len(self.reasons) > 1 else self.reasons[0],
        )
        mocker.patch.object(provider, "list_enabled", side_effect=lambda h: list(self.projects))
        mocker.patch.object(provider, "status", side_effect=lambda h, p: self.statuses[0])
        mocker.patch.object(
            provider, "enable", side_effect=lambda h, p: self.enabled.append(p) or True
        )
        mocker.patch.object(provider, "open_editor", side_effect=self._open)
        mocker.patch.object(provider, "stop", return_value=(2, True))
        mocker.patch.object(provider, "logout")
        mocker.patch.object(core_ide, "Forward", FakeForward)
        mocker.patch.object(
            core_ide,
            "open_in_browser",
            side_effect=lambda url: self.opened_urls.append(url) or self.browser,
        )
        mocker.patch.object(core_ide, "choose_port", side_effect=lambda p: p or 45678)
        self.provider = provider

    def _open(self, host, project, *, door, mint, recreate, workspace=None, folder=False):  # noqa: ANN001, ANN202
        self.open_calls.append(dict(project=project, door=door, mint=mint, recreate=recreate))
        self.open_targets.append(dict(workspace=workspace, folder=folder))
        reply = self.open_results.pop(0) if len(self.open_results) > 1 else self.open_results[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture(autouse=True)
def _registry(tmp_config_dir):  # noqa: ANN001, ANN202
    seed_registry(tmp_config_dir, [HOST])


@pytest.fixture
def world(mocker):  # noqa: ANN001, ANN201
    return World(mocker, HOST)


def run(*args: str, input: str | None = None):  # noqa: A002, ANN202
    return CliRunner().invoke(ide, list(args), input=input)


# ------------------------------------------------------------------ the happy path


def test_open_forwards_prints_the_address_and_opens_the_login_link(world: World) -> None:
    result = run("box", "-p", "app")
    assert result.exit_code == 0, result.output
    address = f"http://{LABEL}.{HOST_ID}.localhost:45678"
    assert address in result.stdout
    assert result.stdout.strip().splitlines()[0] == address  # stdout: the address only
    assert world.opened_urls == [f"{address}/_remo/login?s={SECRET}"]
    assert world.open_calls == [dict(project="app", door="unix", mint=True, recreate=False)]
    [fwd] = FakeForward.instances
    assert fwd.started and fwd.closed and fwd.port == 45678
    assert "-L" in fwd.argv and f"127.0.0.1:45678:{SOCKET}" in fwd.argv
    assert "Ctrl-C" in result.output and "keeps running" in result.output
    assert world.started_hosts == [HOST]  # the provider's pre-connect hook ran


def test_the_secret_is_never_printed_anywhere(world: World) -> None:
    result = run("box", "-p", "app")
    assert SECRET not in result.output and SECRET not in (result.stderr or "")


def test_ctrl_c_closes_the_forward_only(world: World) -> None:
    FakeForward.wait_error = KeyboardInterrupt()
    result = run("box", "-p", "app")
    assert result.exit_code == 0
    assert FakeForward.instances[0].closed
    assert "Forward closed" in result.output and "--stop" in result.output
    assert not world.provider.stop.called  # the editor and door stay up


def test_port_is_passed_through(world: World) -> None:
    result = run("box", "-p", "app", "--port", "50123")
    assert result.exit_code == 0
    assert FakeForward.instances[0].port == 50123


def test_no_open_mints_nothing_opens_nothing_and_says_so(world: World) -> None:
    world.open_results = [_opened(secret=None)]
    result = run("box", "-p", "app", "--no-open")
    assert result.exit_code == 0
    assert world.open_calls[0]["mint"] is False
    assert world.opened_urls == []
    assert "No login link was made" in result.output and "already holds" in result.output


def test_no_browser_is_not_an_error_and_the_link_is_not_printed(world: World) -> None:
    world.browser = False
    result = run("box", "-p", "app")
    assert result.exit_code == 0
    assert "No browser could be opened" in result.output
    assert SECRET not in result.output
    assert ".localhost:45678" in result.stdout


def test_the_address_of_a_forward_that_never_got_ready_is_not_shown(world: World) -> None:
    FakeForward.ready_error = OperationFailedError(
        "The server refused the port forward (AllowStreamLocalForwarding)"
    )
    result = run("box", "-p", "app")
    assert result.exit_code == 1
    assert "AllowStreamLocalForwarding" in result.output
    assert FakeForward.instances[0].closed
    assert world.opened_urls == []
    assert "localhost:45678" not in result.stdout


# ------------------------------------------------------------------ choosing the project


def test_one_enabled_project_is_used_without_asking(world: World) -> None:
    world.projects = ["only"]
    assert run("box").exit_code == 0
    assert world.open_calls[0]["project"] == "only"


def test_several_enabled_projects_ask_which(world: World) -> None:
    world.projects = ["a", "b", "c"]
    result = run("box", input="2\n")
    assert result.exit_code == 0, result.output
    assert world.open_calls[0]["project"] == "b"
    assert "1) a" in result.output and "3) c" in result.output


def test_several_projects_and_no_answer_is_a_decline_naming_the_flag(world: World) -> None:
    world.projects = ["a", "b"]
    result = run("box", input="")
    assert result.exit_code == 3
    assert "-p PROJECT" in result.output
    assert world.open_calls == []


def test_no_enabled_project_names_the_enabling_command(world: World) -> None:
    world.projects = []
    result = run("box")
    assert result.exit_code == 1
    assert "remo ide box -p PROJECT" in result.output
    assert world.open_calls == []


# ------------------------------------------------------------------ questions


def test_a_project_without_the_marker_asks_then_enables(world: World) -> None:
    world.statuses = [_status(enabled=False)]
    result = run("box", "-p", "app", input="y\n")
    assert result.exit_code == 0, result.output
    assert world.enabled == ["app"]
    assert ".remo-ide" in result.output


def test_enabling_declines_on_end_of_input_and_changes_nothing(world: World) -> None:
    world.statuses = [_status(enabled=False)]
    result = run("box", "-p", "app", input="")
    assert result.exit_code == 3
    assert world.enabled == [] and world.open_calls == []
    assert "--yes" in result.output  # the decline says how to proceed without a prompt
    assert "remo ide box -p app" in result.output


def test_yes_enables_without_asking(world: World) -> None:
    world.statuses = [_status(enabled=False)]
    result = run("box", "-p", "app", "--yes")
    assert result.exit_code == 0
    assert world.enabled == ["app"]


def test_a_non_git_project_warns_that_the_marker_is_not_excluded(world: World, mocker) -> None:
    world.statuses = [_status(enabled=False)]
    mocker.patch.object(provider, "enable", return_value=False)
    result = run("box", "-p", "app", "--yes")
    assert result.exit_code == 0
    assert "add .remo-ide to its ignore list" in result.output


def test_the_reference_runtime_is_refused_before_anything_starts(world: World) -> None:
    world.statuses = [_status(runtime_supported=False, runtime="devcontainer")]
    result = run("box", "-p", "app")
    assert result.exit_code == 1
    assert "deacon" in result.output and "--devcontainer-runtime deacon" in result.output
    assert world.open_calls == []


def test_a_plain_project_on_the_reference_runtime_is_not_refused(world: World) -> None:
    world.statuses = [_status(runtime_supported=False, devcontainer=False)]
    assert run("box", "-p", "app").exit_code == 0


def test_a_container_without_the_mounts_asks_before_recreating(world: World) -> None:
    world.statuses = [_status(mounted=False, terminals=3)]
    result = run("box", "-p", "app", input="y\n")
    assert result.exit_code == 0, result.output
    assert world.open_calls[0]["recreate"] is True
    assert "3 open terminal" in result.output and "files are untouched" in result.output


def test_recreation_declines_on_end_of_input(world: World) -> None:
    world.statuses = [_status(mounted=False, terminals=1)]
    result = run("box", "-p", "app", input="")
    assert result.exit_code == 3
    assert world.open_calls == []
    assert "--yes" in result.output


def test_a_stopped_container_without_the_mounts_also_asks(world: World) -> None:
    world.statuses = [_status(mounted=False, container="stopped", terminals=None)]
    assert run("box", "-p", "app", input="").exit_code == 3


def test_an_absent_container_or_unknown_mounts_ask_nothing(world: World) -> None:
    for status in (
        _status(container="absent", mounted=None),
        _status(mounted=None),
        _status(mounted=True),
    ):
        world.statuses = [status]
        assert run("box", "-p", "app", input="").exit_code == 0
        assert world.open_calls[-1]["recreate"] is False


def test_a_host_that_found_the_mounts_missing_after_all_asks_then_retries(world: World) -> None:
    world.open_results = [provider.NeedsRecreate("must be recreated"), _opened()]
    result = run("box", "-p", "app", input="y\n")
    assert result.exit_code == 0, result.output
    assert [c["recreate"] for c in world.open_calls] == [False, True]


def test_the_retry_declines_on_end_of_input(world: World) -> None:
    world.open_results = [provider.NeedsRecreate("must be recreated")]
    result = run("box", "-p", "app", input="")
    assert result.exit_code == 3
    assert len(world.open_calls) == 1


# ------------------------------------------------------------------ pre-connect (FR-002)


def test_a_host_that_cannot_run_the_editor_offers_the_upgrade_and_continues(world: World) -> None:
    world.reasons = ["the browser editor is not installed on it", None]
    result = run("box", "-p", "app", input="y\n")
    assert result.exit_code == 0, result.output
    assert world.upgrades == [HOST]
    assert "remo configure box" in result.output  # the exact command, as `remo shell` names it


def test_declining_the_upgrade_is_a_precondition_naming_the_command(world: World) -> None:
    world.reasons = ["it has not switched to tmux terminals yet"]
    result = run("box", "-p", "app", input="")
    assert result.exit_code == 1
    assert "tmux" in result.output and "remo configure box" in result.output
    assert world.upgrades == [] and world.open_calls == []


def test_an_upgrade_that_does_not_help_says_so(world: World) -> None:
    world.reasons = ["not installed", "not installed"]
    result = run("box", "-p", "app", "--yes")
    assert result.exit_code == 1
    assert "still cannot run the browser editor" in result.output
    assert world.upgrades == [HOST]


def test_a_failed_upgrade_stops_the_command(world: World, mocker) -> None:
    from remo_cli.core.errors import OperationFailedError as Failed

    world.reasons = ["not installed"]
    mocker.patch("remo_cli.cli.preconnect.run_tools_upgrade", side_effect=Failed("playbook rc=2"))
    result = run("box", "-p", "app", "--yes")
    assert result.exit_code == 1
    assert "Tools upgrade for 'box' failed" in result.output
    assert world.open_calls == []


def test_a_port_that_cannot_be_bound_is_refused_before_anything_connects(
    world: World, mocker
) -> None:
    from remo_cli.core.errors import PreconditionError

    mocker.patch.object(
        core_ide,
        "choose_port",
        side_effect=PreconditionError("Local port 80 needs administrator rights"),
    )
    result = run("box", "-p", "app", "--port", "80")
    assert result.exit_code == 1
    assert world.started_hosts == [] and world.open_calls == []


# ------------------------------------------------------------------ --stop and --logout


def test_stop_runs_the_host_verb_and_never_starts_an_instance(world: World) -> None:
    result = run("box", "--stop")
    assert result.exit_code == 0, result.output
    assert "Stopped 2 editor(s) and the front door" in result.output
    assert "Terminals are untouched" in result.output
    assert world.started_hosts == []
    assert world.open_calls == []


def test_logout_runs_the_host_verb(world: World) -> None:
    result = run("box", "--logout")
    assert result.exit_code == 0
    assert world.provider.logout.called
    assert world.started_hosts == []


@pytest.mark.parametrize(
    "args",
    [
        ["--stop", "--logout"],
        ["--stop", "-p", "app"],
        ["--logout", "--no-open"],
        ["--stop", "--port", "5000"],
    ],
)
def test_stop_and_logout_take_only_a_host(world: World, args: list[str]) -> None:
    result = run("box", *args)
    assert result.exit_code == 2
    assert not world.provider.stop.called and not world.provider.logout.called


# ------------------------------------------------------------------ the local host


def test_the_local_host_listens_on_loopback_directly_with_no_forward(mocker) -> None:
    world = World(mocker, LOCAL)
    world.open_results = [_opened(door_socket=None, door_port=45678)]
    result = run("local", "-p", "app")
    assert result.exit_code == 0, result.output
    assert world.open_calls[0]["door"] == "tcp:45678"
    assert FakeForward.instances == []
    assert ".localhost:45678" in result.stdout
    assert world.opened_urls and world.opened_urls[0].endswith(f"/_remo/login?s={SECRET}")
    assert "--stop" in result.output


def test_the_local_host_uses_the_port_a_running_door_already_has(mocker) -> None:
    world = World(mocker, LOCAL)
    world.open_results = [_opened(door_socket=None, door_port=50999)]
    result = run("local", "-p", "app")
    assert ".localhost:50999" in result.stdout


def test_a_running_local_door_keeps_its_port(mocker) -> None:
    world = World(mocker, LOCAL)
    world.statuses = [_status(door_port=50999)]
    world.open_results = [_opened(door_socket=None, door_port=50999)]
    mocker.patch.object(
        core_ide, "choose_port", side_effect=AssertionError("the running door's port is used")
    )
    result = run("local", "-p", "app")
    assert result.exit_code == 0, result.output
    assert world.open_calls[0]["door"] == "tcp:50999"
    # --port naming the door's own port is not refused as taken (the door holds it).
    result = run("local", "-p", "app", "--port", "50999")
    assert result.exit_code == 0, result.output


def test_a_local_port_other_than_the_running_doors_is_refused_by_name(mocker) -> None:
    world = World(mocker, LOCAL)
    world.statuses = [_status(door_port=50999)]
    result = run("local", "-p", "app", "--port", "50123")
    assert result.exit_code == 1
    assert "--port 50999" in result.output and "remo ide local --stop" in result.output
    assert world.open_calls == []


def test_a_local_port_out_of_range_is_refused_before_anything_starts(mocker) -> None:
    world = World(mocker, LOCAL)
    result = run("local", "-p", "app", "--port", "70000")
    assert result.exit_code == 1
    assert world.started_hosts == [] and world.open_calls == []


def test_a_local_reply_without_a_port_is_an_error(mocker) -> None:
    world = World(mocker, LOCAL)
    world.open_results = [_opened(door_socket=SOCKET, door_port=None)]
    result = run("local", "-p", "app")
    assert result.exit_code == 1
    assert "no door port" in result.output


def test_a_remote_reply_without_a_socket_is_an_error(world: World) -> None:
    world.open_results = [_opened(door_socket=None, door_port=5000)]
    result = run("box", "-p", "app")
    assert result.exit_code == 1
    assert "no door socket" in result.output
    assert FakeForward.instances == []


def test_a_local_machine_that_cannot_run_the_editor_names_local_setup_and_caddy(mocker) -> None:
    world = World(mocker, LOCAL)
    world.reasons = ["the browser editor is not installed on it"]
    result = run("local", "-p", "app", "--yes")
    assert result.exit_code == 1
    assert "remo local setup" in result.output and "Caddy" in result.output
    assert world.upgrades == []  # a local machine is never upgraded behind the person's back


def test_the_command_is_registered_and_documented() -> None:
    from remo_cli.cli.main import cli

    assert "ide" in cli.commands
    text = CliRunner().invoke(cli, ["ide", "--help"]).output
    for needle in ("--no-open", "--port", "--stop", "--logout", "--yes", "-p"):
        assert needle in text


# ------------------------------------------------------------------ the workspace file (2026-12-22)

ADDRESS = f"http://{LABEL}.{HOST_ID}.localhost:45678"


def test_the_only_workspace_file_is_what_opens_and_the_link_still_logs_in(world: World) -> None:
    world.open_results = [
        _opened(
            workspace="/workspaces/app/unified.code-workspace",
            workspaces=("unified.code-workspace",),
        )
    ]
    result = run("box", "-p", "app")
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines()[0] == (
        ADDRESS + "/?workspace=/workspaces/app/unified.code-workspace"
    )
    # The login link is the door's own path; the door sends it on to the workspace.
    assert world.opened_urls == [f"{ADDRESS}/_remo/login?s={SECRET}"]
    assert "unified.code-workspace" in result.stderr and "--folder" in result.stderr
    assert world.open_targets == [dict(workspace=None, folder=False)]  # the host chose it


def test_several_workspace_files_open_the_folder_and_say_how_to_pick(world: World) -> None:
    world.open_results = [_opened(workspaces=("a.code-workspace", "b.code-workspace"))]
    result = run("box", "-p", "app")
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines()[0] == ADDRESS
    assert "a.code-workspace, b.code-workspace" in result.stderr
    assert "remo ide box -p app --workspace FILE" in result.stderr


def test_no_workspace_file_says_nothing_about_workspaces(world: World) -> None:
    result = run("box", "-p", "app")
    assert "workspace" not in result.stderr.lower()


def test_workspace_and_folder_reach_the_host(world: World) -> None:
    assert run("box", "-p", "app", "--workspace", "ws/u.code-workspace").exit_code == 0
    assert run("box", "-p", "app", "--folder").exit_code == 0
    assert run("box", "-p", "app", "--no-workspace").exit_code == 0
    assert world.open_targets == [
        dict(workspace="ws/u.code-workspace", folder=False),
        dict(workspace=None, folder=True),
        dict(workspace=None, folder=True),
    ]


def test_a_forced_folder_is_in_the_address(world: World) -> None:
    world.open_results = [_opened(folder="/workspaces/app", workspaces=("u.code-workspace",))]
    result = run("box", "-p", "app", "--folder")
    assert result.stdout.splitlines()[0] == ADDRESS + "/?folder=/workspaces/app"
    assert "workspace files" not in result.stderr


@pytest.mark.parametrize(
    "value",
    ["../other/u.code-workspace", "/etc/u.code-workspace", "u.json", "ws/../u.code-workspace"],
)
def test_a_workspace_outside_the_project_or_not_a_workspace_is_refused_first(
    world: World, value: str
) -> None:
    result = run("box", "-p", "app", "--workspace", value)
    assert result.exit_code == 2
    assert "--workspace" in result.output
    assert world.open_calls == [] and world.started_hosts == []


def test_workspace_and_folder_together_are_a_usage_error(world: World) -> None:
    result = run("box", "-p", "app", "--workspace", "u.code-workspace", "--folder")
    assert result.exit_code == 2 and "cannot be used together" in result.output
    assert world.open_calls == []



@pytest.mark.parametrize("args", [("--workspace", "u.code-workspace"), ("--folder",)])
def test_stop_and_logout_take_no_workspace_option(world: World, args) -> None:  # noqa: ANN001
    for verb in ("--stop", "--logout"):
        result = run("box", verb, *args)
        assert result.exit_code == 2, (verb, args)

# ------------------------------------------------------------------ choosing the browser (2026-12-22)


@pytest.fixture
def named(mocker):  # noqa: ANN001, ANN201
    calls: list[tuple[str, str]] = []
    mocker.patch.object(
        core_ide, "open_in_named_browser", side_effect=lambda url, name: calls.append((url, name))
    )
    return calls


def _invoke(*args: str, env: dict[str, str] | None = None):  # noqa: ANN202
    return CliRunner().invoke(ide, list(args), env=env)


def test_browser_opens_the_link_in_that_browser_only(world: World, named) -> None:  # noqa: ANN001
    result = run("box", "-p", "app", "--browser", "Google Chrome")
    assert result.exit_code == 0, result.output
    assert named == [(f"{ADDRESS}/_remo/login?s={SECRET}", "Google Chrome")]
    assert world.opened_urls == []  # not the default browser
    assert SECRET not in result.output and SECRET not in result.stderr


def test_remo_browser_sets_the_browser_and_the_flag_wins(world: World, named) -> None:  # noqa: ANN001
    assert _invoke("box", "-p", "app", env={"REMO_BROWSER": "firefox"}).exit_code == 0
    assert (
        _invoke(
            "box", "-p", "app", "--browser", "chromium", env={"REMO_BROWSER": "firefox"}
        ).exit_code
        == 0
    )
    assert [name for _, name in named] == ["firefox", "chromium"]
    assert world.opened_urls == []


def test_an_unknown_browser_fails_and_never_falls_back_to_the_default(world: World, mocker) -> None:  # noqa: ANN001
    from remo_cli.core.errors import PreconditionError

    mocker.patch.object(
        core_ide,
        "open_in_named_browser",
        side_effect=PreconditionError("No browser named 'netscape' was found (tried ...)"),
    )
    result = run("box", "-p", "app", "--browser", "netscape")
    assert result.exit_code == 1
    assert "netscape" in result.output and "tried" in result.output
    assert world.opened_urls == []
    assert SECRET not in result.output
    assert FakeForward.instances[0].closed


def test_browser_on_macos_runs_open_a_then_hands_the_link_over_stdin(world: World, mocker) -> None:  # noqa: ANN001
    import subprocess

    calls: list[tuple[list[str], dict]] = []

    def _run(argv, **kw):  # noqa: ANN001, ANN003, ANN202
        calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, 0)

    mocker.patch("sys.platform", "darwin")
    mocker.patch("remo_cli.core.ide.subprocess.run", _run)
    result = run("box", "-p", "app", "--browser", "Firefox")
    assert result.exit_code == 0, result.output
    assert [argv for argv, _ in calls] == [["open", "-a", "Firefox"], ["osascript", "-"]]
    assert f"{ADDRESS}/_remo/login?s={SECRET}".encode() in calls[1][1]["input"]
    assert all(SECRET not in " ".join(argv) for argv, _ in calls)
    assert world.opened_urls == []


def test_browser_elsewhere_uses_webbrowser_get(world: World, mocker) -> None:  # noqa: ANN001
    opened: list[str] = []

    class _Browser:
        def open(self, url: str) -> bool:
            opened.append(url)
            return True

    mocker.patch("sys.platform", "linux")
    get = mocker.patch("remo_cli.core.ide.webbrowser.get", return_value=_Browser())
    result = run("box", "-p", "app", "--browser", "firefox")
    assert result.exit_code == 0, result.output
    get.assert_called_once_with("firefox")
    assert opened == [f"{ADDRESS}/_remo/login?s={SECRET}"]
    assert world.opened_urls == []


def test_print_link_prints_the_link_with_a_warning_and_opens_nothing(world: World, named) -> None:  # noqa: ANN001
    result = run("box", "-p", "app", "--print-link")
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines()[:2] == [ADDRESS, f"{ADDRESS}/_remo/login?s={SECRET}"]
    assert SECRET not in result.stderr
    assert "whoever opens it first" in result.stderr
    assert f"expires {core_ide.LOGIN_LINK_TTL_S} seconds" in result.stderr
    assert world.opened_urls == [] and named == []
    assert world.open_calls[0]["mint"] is True


def test_print_link_overrides_remo_browser(world: World, named) -> None:  # noqa: ANN001
    result = _invoke("box", "-p", "app", "--print-link", env={"REMO_BROWSER": "firefox"})
    assert result.exit_code == 0, result.output
    assert SECRET in result.stdout and named == []
    result = _invoke("box", "-p", "app", "--no-open", env={"REMO_BROWSER": "firefox"})
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize(
    "args",
    [
        ("--print-link", "--no-open"),
        ("--print-link", "--browser", "firefox"),
        ("--browser", "firefox", "--no-open"),
    ],
)
def test_the_three_ways_to_launch_exclude_each_other(world: World, args) -> None:  # noqa: ANN001
    result = run("box", "-p", "app", *args)
    assert result.exit_code == 2 and "cannot be used together" in result.output
    assert world.open_calls == []


@pytest.mark.parametrize("args", [("--print-link",), ("--browser", "firefox")])
def test_stop_and_logout_take_none_of_the_open_options(world: World, args) -> None:  # noqa: ANN001
    for verb in ("--stop", "--logout"):
        result = run("box", verb, *args)
        assert result.exit_code == 2, (verb, args)


def test_stop_with_remo_browser_set_still_stops(world: World) -> None:
    result = _invoke("box", "--stop", env={"REMO_BROWSER": "firefox"})
    assert result.exit_code == 0, result.output


def test_without_print_link_the_secret_is_never_printed_on_any_path(world: World, named) -> None:  # noqa: ANN001
    for args in ((), ("--browser", "firefox")):
        result = run("box", "-p", "app", *args)
        assert SECRET not in result.stdout and SECRET not in result.stderr, args
    world.browser = False
    result = run("box", "-p", "app")
    assert SECRET not in result.stdout and SECRET not in result.stderr


def test_an_unknown_host_is_one_error_line(mocker):
    """resolve_remo_host raises a typed UnknownHostError now (not SystemExit)."""
    from click.testing import CliRunner as _Runner

    mocker.patch("remo_cli.core.known_hosts.get_known_hosts", return_value=[])
    result = _Runner().invoke(ide, ["nosuch"])
    assert result.exit_code == 1, result.output
    assert "Error: no environment named 'nosuch'" in result.output
