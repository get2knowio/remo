"""providers/local.py — prerequisites, setup, and the project verbs (spec 029)."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from remo_cli.core.errors import OperationFailedError, PreconditionError
from remo_cli.core.known_hosts import get_known_hosts, save_known_host
from remo_cli.core.remo_host_client import RemoHostCommandError, SshTransportError
from remo_cli.models.host import KnownHost
from remo_cli.providers import local
from remo_cli.providers import projects as projects_mod
from tests.conftest import seed_registry

LOCAL = KnownHost("local", "local", "localhost", "paul", access_mode="direct")


def _shim(directory: Path, name: str, body: str) -> None:
    path = directory / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def toolbox(tmp_path, monkeypatch):
    """A PATH holding only shims, plus a controllable platform."""
    bin_dir = tmp_path / "shims"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.delenv("HOMEBREW_PREFIX", raising=False)
    monkeypatch.setattr(local.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(local, "OS_RELEASE_PATH", tmp_path / "no-os-release")
    # Hints drop `sudo` as root (spec 043 FR-005); these tests may run as root.
    monkeypatch.setattr(local.packages, "is_root", lambda: False)
    # The two absolute Homebrew candidates must not leak the host's own bash.
    monkeypatch.setattr(
        local, "_bash_candidates",
        lambda: [str(bin_dir / "bash")],
    )
    return bin_dir


def _full(toolbox: Path, *, docker_ok: bool = True) -> None:
    _shim(toolbox, "bash", 'echo "5 5.2.37"')
    # `bash -c '<printf ...>'` — answer the probe the way real bash would.
    (toolbox / "bash").write_text('#!/bin/sh\nprintf "5 5.2.37"\n')
    for tool in ("git", "fzf", "deacon", "gh"):
        _shim(toolbox, tool, "exit 0")
    _shim(toolbox, "tmux", 'echo "tmux 3.8"')
    _shim(toolbox, "caddy", 'echo "v2.11.9 h1:abc"')
    _shim(toolbox, "docker", "exit 0" if docker_ok else "exit 1")


def _by_name(results):
    return {r.name: r for r in results}


class TestCheckPrerequisites:
    def test_everything_present(self, toolbox):
        _full(toolbox)
        results = _by_name(local.check_prerequisites())
        assert all(r.status == "present" for r in results.values())
        assert results["bash >= 4"].detail.endswith("(5.2.37)")
        assert results["devcontainer runtime"].detail.startswith("deacon")
        assert local.missing_required(list(results.values())) == []

    @pytest.mark.parametrize(
        "tool,hint",
        [
            ("git", "brew install git"),
            ("tmux", "brew install tmux"),
            ("fzf", "brew install fzf"),
        ],
    )
    def test_each_missing_required_tool_is_reported_with_a_brew_hint(self, toolbox, tool, hint):
        _full(toolbox)
        (toolbox / tool).unlink()
        results = _by_name(local.check_prerequisites())
        name = "tmux >= 3.4" if tool == "tmux" else tool
        assert results[name].status == "missing" and results[name].required
        assert results[name].install_hint == hint
        assert [r.name for r in local.missing_required(list(results.values()))] == [name]

    @pytest.mark.parametrize(
        ("version_line", "status"),
        [
            ("tmux 3.8", "present"),
            ("tmux 3.4", "present"),
            ("tmux next-3.5", "present"),
            ("tmux 4.0", "present"),
            ("tmux 3.3a", "missing"),
            ("tmux 2.9", "missing"),
            ("not a version", "missing"),
        ],
    )
    def test_tmux_must_be_3_4_or_later(self, toolbox, version_line, status):
        _full(toolbox)
        _shim(toolbox, "tmux", f'echo "{version_line}"')
        r = _by_name(local.check_prerequisites())["tmux >= 3.4"]
        assert r.status == status and r.required
        if status == "missing":
            assert r.install_hint == "brew install tmux"
            assert ("3.4 or later" in r.detail) or ("did not report" in r.detail)
        assert (local.detect_tmux() is not None) is (status == "present")

    def test_zellij_is_no_longer_required_or_even_looked_for(self, toolbox):
        _full(toolbox)
        names = [r.name for r in local.check_prerequisites()]
        assert not any("zellij" in n for n in names)
        assert "tmux >= 3.4" in names

    def test_bash_3_2_only_is_missing(self, toolbox):
        _full(toolbox)
        (toolbox / "bash").write_text('#!/bin/sh\nprintf "3 3.2.57"\n')
        r = _by_name(local.check_prerequisites())["bash >= 4"]
        assert r.status == "missing" and r.install_hint == "brew install bash"

    def test_no_devcontainer_runtime(self, toolbox):
        _full(toolbox)
        (toolbox / "deacon").unlink()
        r = _by_name(local.check_prerequisites())["devcontainer runtime"]
        assert r.status == "missing" and "deacon" in r.install_hint

    def test_deacon_wins_over_the_reference_cli(self, toolbox):
        _full(toolbox)
        _shim(toolbox, "devcontainer", "exit 0")
        assert local.detect_devcontainer_runtime()[0] == "deacon"
        (toolbox / "deacon").unlink()
        assert local.detect_devcontainer_runtime()[0] == "devcontainer"

    def test_no_docker_is_missing(self, toolbox):
        _full(toolbox)
        (toolbox / "docker").unlink()
        r = _by_name(local.check_prerequisites())["container engine"]
        assert r.status == "missing" and r.required

    def test_docker_present_but_not_running(self, toolbox):
        _full(toolbox, docker_ok=False)
        r = _by_name(local.check_prerequisites())["container engine"]
        assert r.status == "not_running"
        assert "Docker Desktop" in r.detail
        assert local.missing_required(local.check_prerequisites()) == []

    def test_gh_is_optional(self, toolbox):
        _full(toolbox)
        (toolbox / "gh").unlink()
        results = local.check_prerequisites()
        gh = _by_name(results)["gh"]
        assert gh.status == "missing" and not gh.required
        assert local.missing_required(results) == []

    def test_caddy_is_optional_and_versioned(self, toolbox):
        _full(toolbox)
        row = _by_name(local.check_prerequisites())["caddy >= 2.11"]
        assert row.status == "present" and not row.required
        assert "2.11" in row.detail

    def test_missing_caddy_is_optional(self, toolbox):
        _full(toolbox)
        (toolbox / "caddy").unlink()
        results = local.check_prerequisites()
        row = _by_name(results)["caddy >= 2.11"]
        assert row.status == "missing" and not row.required
        assert row.install_hint
        assert local.missing_required(results) == []

    def test_an_older_caddy_counts_as_missing(self, toolbox):
        _full(toolbox)
        _shim(toolbox, "caddy", 'echo "v2.10.0 h1:abc"')
        row = _by_name(local.check_prerequisites())["caddy >= 2.11"]
        assert row.status == "missing" and "2.10" in row.detail and "2.11" in row.detail

    def test_a_caddy_that_does_not_report_a_version_counts_as_missing(self, toolbox):
        _full(toolbox)
        _shim(toolbox, "caddy", "echo nonsense; exit 0")
        row = _by_name(local.check_prerequisites())["caddy >= 2.11"]
        assert row.status == "missing" and "version" in row.detail

    def test_detect_caddy(self, toolbox):
        assert local.detect_caddy() is None  # absent
        _shim(toolbox, "caddy", 'echo "v2.10.3 h1:x"')
        assert local.detect_caddy() is None  # too old
        _shim(toolbox, "caddy", "exit 1")
        assert local.detect_caddy() is None  # not answering
        _shim(toolbox, "caddy", 'echo "v2.11.9 h1:x"')
        found = local.detect_caddy()
        assert found is not None and found[0] == str(toolbox / "caddy") and found[1] == "2.11"

    @pytest.mark.parametrize(
        "os_release,expected",
        [
            ('ID=ubuntu\nID_LIKE=debian\n', "sudo apt install git"),
            ('ID=fedora\n', "sudo dnf install git"),
            ('ID=endeavouros\nID_LIKE=arch\n', "sudo pacman -S git"),
            ('ID=nixos\n', "https://git-scm.com/downloads"),
        ],
    )
    def test_linux_hints_follow_os_release(self, toolbox, monkeypatch, tmp_path, os_release, expected):
        _full(toolbox)
        (toolbox / "git").unlink()
        release = tmp_path / "os-release"
        release.write_text(os_release)
        monkeypatch.setattr(local.platform, "system", lambda: "Linux")
        monkeypatch.setattr(local, "OS_RELEASE_PATH", release)
        assert _by_name(local.check_prerequisites())["git"].install_hint == expected

    def test_hint_as_root_has_no_sudo(self, toolbox, monkeypatch, tmp_path):
        """The row's hint is the command remo would run for that tool, and as root
        that has no `sudo` (minimal images often have none; spec 043 FR-005)."""
        _full(toolbox)
        (toolbox / "git").unlink()
        release = tmp_path / "os-release"
        release.write_text("ID=fedora\n")
        monkeypatch.setattr(local.platform, "system", lambda: "Linux")
        monkeypatch.setattr(local, "OS_RELEASE_PATH", release)
        monkeypatch.setattr(local.packages, "is_root", lambda: True)
        assert _by_name(local.check_prerequisites())["git"].install_hint == "dnf install git"

    def test_tmux_hint_on_debian_names_the_package(self, toolbox, monkeypatch, tmp_path):
        _full(toolbox)
        (toolbox / "tmux").unlink()
        release = tmp_path / "os-release"
        release.write_text("ID=debian\n")
        monkeypatch.setattr(local.platform, "system", lambda: "Linux")
        monkeypatch.setattr(local, "OS_RELEASE_PATH", release)
        assert _by_name(local.check_prerequisites())["tmux >= 3.4"].install_hint == "sudo apt install tmux"

    def test_table_renders_every_row(self, toolbox):
        _full(toolbox, docker_ok=False)
        (toolbox / "tmux").unlink()
        table = local.render_prerequisites(local.check_prerequisites())
        assert "TOOL" in table and "brew install tmux" in table
        assert "not running" in table and "gh (optional)" in table


@pytest.fixture
def home(tmp_path, monkeypatch, tmp_config_dir):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    return tmp_path / "home"


@pytest.fixture
def ready(mocker, home):
    """Prerequisites satisfied; the playbook is a recorded no-op."""
    ok = [
        local.Prerequisite("bash >= 4", True, "present", "/b/bash (5.2)", ""),
    ]
    mocker.patch.object(local, "check_prerequisites", return_value=ok)
    mocker.patch.object(local, "find_bash", return_value=("/b/bash", "5.2"))
    mocker.patch.object(local, "detect_devcontainer_runtime", return_value=("deacon", "/b/deacon"))
    mocker.patch.object(local, "detect_tmux", return_value=("/b/tmux", "3.8"))
    mocker.patch.object(local, "detect_caddy", return_value=("/b/caddy", "2.11"))
    return mocker.patch.object(local, "run_playbook", return_value=0)


def _play_vars(extra: list[str]) -> dict:
    """The one JSON ``-e`` document local setup passes to the play."""
    assert extra[0] == "-e" and len(extra) == 2
    return json.loads(extra[1])




class TestTooOldThroughHomebrew:
    """Spec 043 T022: `brew install` leaves an installed-but-outdated formula
    alone, so an outdated tmux or Caddy that Homebrew installed is offered as
    `brew upgrade NAME`. A fake `brew` answers `list --versions`."""

    @staticmethod
    def _brew(toolbox: Path, installed: dict[str, str]) -> Path:
        log = toolbox.parent / "brew.log"
        cases = "\n".join(
            f'  "list --versions {name}") echo "{name} {version}"; exit 0 ;;'
            for name, version in installed.items()
        )
        _shim(
            toolbox,
            "brew",
            f'echo "$*" >> "{log}"\ncase "$*" in\n{cases}\n  *) exit 1 ;;\nesac',
        )
        return log

    @pytest.mark.parametrize(
        ("tool", "old", "name"),
        [("tmux", 'echo "tmux 3.3a"', "tmux >= 3.4"), ("caddy", 'echo "v2.10.0 h1:x"', "caddy >= 2.11")],
    )
    def test_an_outdated_formula_homebrew_installed_is_offered_as_an_upgrade(
        self, toolbox, tool, old, name
    ):
        _full(toolbox)
        _shim(toolbox, tool, old)
        log = self._brew(toolbox, {tool: "1.0"})
        row = _by_name(local.check_prerequisites())[name]
        assert row.status == "missing" and row.upgrade and row.package == tool
        assert row.install_hint == f"brew upgrade {tool}"
        assert f"list --versions {tool}" in log.read_text()

    def test_an_outdated_tool_homebrew_did_not_install_keeps_brew_install(self, toolbox):
        _full(toolbox)
        _shim(toolbox, "tmux", 'echo "tmux 3.3a"')
        self._brew(toolbox, {})
        row = _by_name(local.check_prerequisites())["tmux >= 3.4"]
        assert row.status == "missing" and not row.upgrade
        assert row.install_hint == "brew install tmux"

    def test_a_missing_tool_is_installed_and_brew_is_not_asked_about_it(self, toolbox):
        _full(toolbox)
        (toolbox / "tmux").unlink()
        log = self._brew(toolbox, {"tmux": "3.5a"})
        row = _by_name(local.check_prerequisites())["tmux >= 3.4"]
        assert not row.upgrade and row.install_hint == "brew install tmux"
        assert not log.exists() or "tmux" not in log.read_text()

    def test_apt_keeps_install_for_an_outdated_package(self, toolbox, monkeypatch, tmp_path):
        _full(toolbox)
        _shim(toolbox, "tmux", 'echo "tmux 3.3a"')
        _shim(toolbox, "apt", "exit 0")
        release = tmp_path / "os-release"
        release.write_text("ID=ubuntu\nVERSION_ID=24.04\n")
        monkeypatch.setattr(local.platform, "system", lambda: "Linux")
        monkeypatch.setattr(local, "OS_RELEASE_PATH", release)
        row = _by_name(local.check_prerequisites())["tmux >= 3.4"]
        assert not row.upgrade and row.install_hint == "sudo apt install tmux"


class TestSetup:
    def test_registers_the_single_local_entry_and_passes_the_vars(self, ready):
        result = local.setup()
        assert result.changed and result.name == "local"
        entries = [h for h in get_known_hosts() if h.type == "local"]
        assert len(entries) == 1 and entries[0].host == "localhost"
        assert entries[0].access_mode == "direct"
        args = ready.call_args.args
        assert args[0] == "local_setup.yml"
        extra = _play_vars(args[1])
        assert extra["ansible_python_interpreter"] == os.sys.executable
        assert extra["remo_bash_path"] == "/b/bash"
        assert extra["devcontainer_runtime"] == "deacon"
        assert extra["remo_local_tmux"] == "/b/tmux"  # recorded as REMO_TMUX by the play
        assert extra["remo_local_caddy"] == "/b/caddy"  # recorded as REMO_CADDY by the play

    def test_without_caddy_the_play_gets_no_caddy_var(self, ready, mocker):
        mocker.patch.object(local, "detect_caddy", return_value=None)
        local.setup()
        assert "remo_local_caddy" not in _play_vars(ready.call_args.args[1])

    def test_a_projects_dir_with_spaces_reaches_the_play_whole(self, ready, tmp_path):
        # key=value extra vars split at the first space; the JSON form does not.
        folder = tmp_path / "My Projects"
        folder.mkdir()
        local.setup(projects_dir=str(folder))
        assert _play_vars(ready.call_args.args[1])["remo_local_projects_dir"] == str(folder)

    def test_runs_without_privilege_escalation(self, ready):
        seen = {}
        ready.side_effect = lambda *a, **k: seen.setdefault("become", os.environ.get("ANSIBLE_BECOME")) and 0
        local.setup()
        assert seen["become"] == "False"
        assert os.environ.get("ANSIBLE_BECOME") != "False"  # restored afterwards

    def test_second_run_is_a_noop(self, ready, capsys):
        local.setup()
        capsys.readouterr()
        result = local.setup()
        assert result.changed is False
        assert "Already up to date" in capsys.readouterr().out
        assert len([h for h in get_known_hosts() if h.type == "local"]) == 1

    def test_rewriting_only_a_container_tool_is_a_change(self, ready, home, capsys):
        # #421: the play re-rendered tmux.conf after a hand edit, and setup
        # still said "Already up to date".
        conf = home / ".local/share/remo/container-tools/3.8-r1/tmux.conf"
        conf.parent.mkdir(parents=True)
        conf.write_text("set -g mouse on\n# hand edit\n")
        local.setup()
        capsys.readouterr()

        def play_restores_the_file(*args, **kwargs):  # noqa: ANN002, ANN003
            conf.write_text("set -g mouse on\n")
            return 0

        ready.side_effect = play_restores_the_file
        result = local.setup()
        assert result.changed is True
        out = capsys.readouterr().out
        assert "is set up" in out and "Already up to date" not in out

    def test_name_renames_instead_of_adding_a_second(self, ready):
        local.setup()
        local.setup(name="work")
        entries = [h for h in get_known_hosts() if h.type == "local"]
        assert [h.name for h in entries] == ["work"]

    def test_projects_dir_set_keep_and_clear(self, ready, tmp_path):
        folder = tmp_path / "proj"
        folder.mkdir()
        local.setup(projects_dir=str(folder))
        assert local.get_local_host().projects_dir == str(folder)
        local.setup()  # None keeps it
        assert local.get_local_host().projects_dir == str(folder)
        assert _play_vars(ready.call_args.args[1])["remo_local_projects_dir"] == str(folder)
        local.setup(projects_dir="")  # "" clears it
        assert local.get_local_host().projects_dir == ""

    def test_projects_dir_must_exist(self, ready, tmp_path):
        with pytest.raises(PreconditionError, match="not a directory"):
            local.setup(projects_dir=str(tmp_path / "nope"))
        ready.assert_not_called()

    def test_name_clash_with_a_non_local_entry(self, ready):
        save_known_host(KnownHost("ssh", "local", "h", "u", instance_id="22", access_mode="direct"))
        with pytest.raises(PreconditionError, match="already registered"):
            local.setup()
        ready.assert_not_called()

    def test_playbook_failure_registers_nothing(self, ready):
        ready.return_value = 2
        with pytest.raises(OperationFailedError, match="rc=2"):
            local.setup()
        assert local.get_local_host() is None

    def test_missing_ansible(self, ready):
        from remo_cli.core.errors import MissingDependencyError

        ready.side_effect = FileNotFoundError("ansible-playbook")
        with pytest.raises(MissingDependencyError):
            local.setup()

    def test_missing_required_tool_fails_before_the_playbook(self, mocker, home, capsys):
        missing = [local.Prerequisite("tmux >= 3.4", True, "missing", "not found", "brew install tmux")]
        mocker.patch.object(local, "check_prerequisites", return_value=missing)
        play = mocker.patch.object(local, "run_playbook")
        with pytest.raises(PreconditionError, match="tmux"):
            local.setup()
        play.assert_not_called()
        assert local.get_local_host() is None
        assert "brew install tmux" in capsys.readouterr().out

    @pytest.mark.parametrize("system", ["Darwin", "Linux"])
    @pytest.mark.parametrize("shim", [None, "tmux 3.3a"])
    def test_setup_refuses_when_tmux_is_missing_or_too_old(self, toolbox, home, monkeypatch, mocker, system, shim):
        """On macOS and Linux alike (spec 033, FR-062): setup stops before any play."""
        _full(toolbox)
        monkeypatch.setattr(local.platform, "system", lambda: system)
        if shim is None:
            (toolbox / "tmux").unlink()
        else:
            _shim(toolbox, "tmux", f'echo "{shim}"')
        play = mocker.patch.object(local, "run_playbook")
        with pytest.raises(PreconditionError, match=r"tmux >= 3\.4"):
            local.setup()
        play.assert_not_called()
        assert local.get_local_host() is None

    def test_warnings_for_engine_and_optional_tools(self, ready, mocker, capsys):
        mocker.patch.object(
            local, "check_prerequisites",
            return_value=[
                local.Prerequisite("container engine", True, "not_running", "stopped", ""),
                local.Prerequisite("gh", False, "missing", "no", "brew install gh"),
                local.Prerequisite(
                    "caddy >= 2.11", False, "missing", "not found on PATH", "brew install caddy"
                ),
            ],
        )
        local.setup()
        err = capsys.readouterr().err  # warnings are diagnostics (stderr, #220)
        assert "container engine: stopped" in err and "gh not found" in err
        assert "caddy >= 2.11" in err and "`remo ide` is unavailable" in err


class TestProjectVerbs:
    @pytest.fixture
    def host_ready(self, tmp_path, home, tmp_config_dir):
        state = home / ".local" / "state" / "remo"
        state.mkdir(parents=True)
        (state / "local.env").write_text("REMO_BASH=/b/bash\n")
        (home / ".local" / "bin").mkdir(parents=True)
        (home / ".local" / "bin" / "project-menu").write_text("")
        seed_registry(tmp_config_dir, [LOCAL])

    def test_add_sends_the_local_prefix_and_an_absolute_path(self, host_ready, mocker, tmp_path):
        run = mocker.patch.object(
            projects_mod, "run_remo_host_json",
            return_value={"name": "a", "path": "/x/a", "status": "ok"},
        )
        local.add_project("rel/a", "a")
        prefix, verb = run.call_args.args
        assert prefix == ["/b/bash", "-c", 'eval "$*"', "remo-local"]
        assert verb == "projects add"
        assert run.call_args.kwargs["path"] == os.path.abspath("rel/a")
        assert run.call_args.kwargs["name"] == "a"

    def test_remove_and_list(self, host_ready, mocker):
        run = mocker.patch.object(
            projects_mod, "run_remo_host_json",
            side_effect=[{"name": "a", "removed": True}, {"projects": [{"name": "a"}]}],
        )
        local.remove_project("a")
        assert run.call_args.args[1] == "projects remove"
        assert run.call_args.kwargs["project"] == "a"
        assert local.list_projects() == [{"name": "a"}]
        assert run.call_args.args[1] == "projects list"

    def test_exit_3_becomes_a_precondition_error_with_the_hosts_message(self, host_ready, mocker):
        mocker.patch.object(
            projects_mod, "run_remo_host_json",
            side_effect=RemoHostCommandError(
                3, "project 'a' already exists at /x/a — use --name to pick another\n",
                verb="projects add",
            ),
        )
        with pytest.raises(PreconditionError, match="use --name to pick another"):
            local.add_project("/x/a")

    def test_other_failures_are_operation_failures(self, host_ready, mocker):
        mocker.patch.object(projects_mod, "run_remo_host_json", side_effect=SshTransportError("boom"))
        with pytest.raises(OperationFailedError):
            local.list_projects()
        mocker.patch.object(
            projects_mod, "run_remo_host_json",
            side_effect=RemoHostCommandError(1, "bad", verb="projects list"),
        )
        with pytest.raises(OperationFailedError):
            local.list_projects()

    def test_setup_not_completed_is_refused(self, home, tmp_config_dir, mocker):
        run = mocker.patch.object(projects_mod, "run_remo_host_json")
        with pytest.raises(PreconditionError, match="remo local setup"):
            local.list_projects()
        run.assert_not_called()

    def test_scripts_missing_is_refused(self, home, tmp_config_dir, mocker):
        seed_registry(tmp_config_dir, [LOCAL])  # registered, scripts absent
        run = mocker.patch.object(projects_mod, "run_remo_host_json")
        with pytest.raises(PreconditionError, match="remo local setup"):
            local.add_project("/x/a")
        run.assert_not_called()


class TestRendering:
    def test_projects_table_marks_missing_with_the_fix(self):
        table = local.render_projects([
            {"name": "a", "path": "/x/a", "source": "index", "status": "ok"},
            {"name": "b", "path": "/y/b", "source": "index", "status": "missing"},
            {"name": "c", "path": "/p/c", "source": "dir", "status": "ok"},
        ])
        assert "added" in table and "folder" in table
        assert "missing — re-add: remo local add <new-path> --name b" in table

    def test_empty(self):
        assert "remo local add PATH" in local.render_projects([])

    def test_setup_state_line(self, home, tmp_config_dir):
        assert "not set up" in local.local_setup_state()
        seed_registry(tmp_config_dir, [LOCAL])
        (home / ".remo-version").write_text("5.0.0\n")
        (home / ".local/state/remo").mkdir(parents=True)
        (home / ".local/state/remo/local.env").write_text("REMO_BASH=/b\n")
        assert local.local_setup_state() == "Local host: local (setup complete, scripts 5.0.0)"


class TestIndexVerbQuoting:
    """The local prefix re-parses the words with `eval "$*"` (as ssh does): a
    typed name must reach remo-host as one word, never split or expanded."""

    @pytest.mark.parametrize(
        ("verb", "kwargs", "flag", "value"),
        [
            ("projects add", {"path": "/x/my app", "name": "my app"}, "--name", "my app"),
            ("projects add", {"path": "/x/a", "name": "a;touch pwned"}, "--name", "a;touch pwned"),
            ("projects remove", {"project": "$(touch pwned)"}, "--project", "$(touch pwned)"),
        ],
    )
    def test_values_survive_the_shell_rejoin(self, mocker, tmp_path, verb, kwargs, flag, value):
        import subprocess

        from remo_cli.core import remo_host_client

        seen = {}

        def fake_invoke(argv, *, timeout):
            # Re-join exactly like the local prefix does and let bash parse it.
            words = subprocess.run(
                ["bash", "-c", 'eval "printf \'%s\\n\' $*"', "x", *argv[1:]],
                capture_output=True, text=True, cwd=tmp_path,
            ).stdout.splitlines()
            seen["words"] = words
            return mocker.MagicMock(returncode=0, stdout=b'{"protocol_version":1}', stderr=b"")

        mocker.patch.object(remo_host_client, "_invoke", side_effect=fake_invoke)
        remo_host_client.run_remo_host_json(["prefix"], verb, **kwargs)
        words = seen["words"]
        assert words[words.index(flag) + 1] == value
        if "path" in kwargs:
            assert words[words.index("--path") + 1] == kwargs["path"]
        assert not (tmp_path / "pwned").exists()


class TestProjectsDirSurvivesRemoveLocal:
    """#281: `remo remove local` keeps the scripts and local.env; a later setup
    without --projects-dir must restore the folder, not silently drop it."""

    @pytest.fixture
    def play(self, ready):
        # Stand-in for ansible/local_setup.yml's local.env task (its real output
        # is pinned by tests/unit/test_local_setup_playbook.py).
        def _write_env(playbook, extra, **kwargs):
            play_vars = _play_vars(extra)
            env = Path(os.environ["HOME"]) / ".local" / "state" / "remo" / "local.env"
            env.parent.mkdir(parents=True, exist_ok=True)
            env.write_text(
                f"REMO_BASH={play_vars['remo_bash_path']}\n"
                f"REMO_PROJECTS_DIR={play_vars['remo_local_projects_dir']}\n"
            )
            return 0

        ready.side_effect = _write_env
        return ready

    def _remove_local(self):
        from remo_cli.core.known_hosts import remove_known_host

        remove_known_host("local", "local")
        assert local.get_local_host() is None

    def test_setup_after_remove_restores_the_folder(self, play, tmp_path, capsys):
        folder = tmp_path / "proj"
        folder.mkdir()
        local.setup(projects_dir=str(folder))
        self._remove_local()
        capsys.readouterr()
        result = local.setup()
        assert local.get_local_host().projects_dir == str(folder)
        assert _play_vars(play.call_args.args[1])["remo_local_projects_dir"] == str(folder)
        assert result.changed  # the entry was re-created
        assert "Restoring the projects folder" in capsys.readouterr().out
        # ...and a further run is a no-op.
        assert local.setup().changed is False

    def test_a_path_with_spaces_round_trips(self, play, tmp_path):
        folder = tmp_path / "My Projects  dir"
        folder.mkdir()
        local.setup(projects_dir=str(folder))
        assert local.persisted_projects_dir() == str(folder)
        self._remove_local()
        local.setup()
        assert local.get_local_host().projects_dir == str(folder)
        assert _play_vars(play.call_args.args[1])["remo_local_projects_dir"] == str(folder)

    def test_explicit_empty_clears_it_and_the_persisted_value(self, play, tmp_path):
        folder = tmp_path / "proj"
        folder.mkdir()
        local.setup(projects_dir=str(folder))
        self._remove_local()
        local.setup(projects_dir="")
        assert local.get_local_host().projects_dir == ""
        assert _play_vars(play.call_args.args[1])["remo_local_projects_dir"] == ""
        assert local.persisted_projects_dir() == ""
        # Cleared stays cleared across another remove + setup.
        self._remove_local()
        local.setup()
        assert local.get_local_host().projects_dir == ""

    def test_registered_value_wins_over_the_persisted_one(self, play, tmp_path):
        folder = tmp_path / "proj"
        folder.mkdir()
        local.setup()  # registered with no folder
        local.local_env_path().write_text(f"REMO_BASH=/b/bash\nREMO_PROJECTS_DIR={folder}\n")
        local.setup()
        assert local.get_local_host().projects_dir == ""

    def test_a_vanished_persisted_folder_is_dropped_with_a_warning(self, play, tmp_path, capsys):
        folder = tmp_path / "proj"
        folder.mkdir()
        local.setup(projects_dir=str(folder))
        self._remove_local()
        folder.rmdir()
        capsys.readouterr()
        local.setup()
        assert local.get_local_host().projects_dir == ""
        captured = capsys.readouterr()
        assert "no longer exists" in captured.out + captured.err

    def test_no_env_file_or_no_key_means_no_folder(self, ready, home):
        assert local.persisted_projects_dir() == ""
        env = local.local_env_path()
        env.parent.mkdir(parents=True)
        env.write_text("REMO_BASH=/b/bash\n")  # written by a setup that predates the key
        assert local.persisted_projects_dir() == ""
        local.setup()
        assert local.get_local_host().projects_dir == ""


def test_setup_preserves_a_hand_edited_second_local_entry(ready, tmp_config_dir):
    """The first local entry is the local host; any extra one is kept as-is."""
    first = KnownHost("local", "local", "localhost", "paul", access_mode="direct")
    extra = KnownHost("local", "zz-extra", "localhost", "paul", access_mode="direct")
    seed_registry(tmp_config_dir, [first, extra])
    local.setup(name="work")
    names = sorted(h.name for h in get_known_hosts() if h.type == "local")
    assert names == ["work", "zz-extra"]


# --- spec 030: tool PATH, old-session note, host-info signature -----------------------


def _only_these_tool_dirs(monkeypatch, *present: str) -> None:
    """Fake which of setup()'s fixed tool dirs exist, and nothing else.

    `local.os.path` is the process-wide os.path, so a blanket replacement also
    answers for pathlib: from Python 3.15 Path.is_dir() goes through
    os.path.isdir, and Path.mkdir(exist_ok=True) then raises FileExistsError
    for the REMO_HOME that already exists (#271).
    """
    real_isdir = os.path.isdir
    candidates = ("/opt/homebrew/bin", "/usr/local/bin")
    monkeypatch.setattr(
        local.os.path,
        "isdir",
        lambda d: d in present if d in candidates else real_isdir(d),
    )


class TestToolPath:
    def test_dirs_of_detected_tools_deduplicated_in_order(self, ready, monkeypatch):
        found = {
            "tmux": "/opt/homebrew/bin/tmux",
            "fzf": "/opt/homebrew/bin/fzf",
            "git": "/usr/bin/git",
            "docker": "/Applications/Docker/bin/docker",
        }
        monkeypatch.setattr(local.shutil, "which", lambda t, *a, **k: found.get(t))
        _only_these_tool_dirs(monkeypatch, "/usr/local/bin")
        local.setup()
        value = _play_vars(ready.call_args.args[1])["remo_local_path"]
        assert value == (
            "/opt/homebrew/bin:/usr/bin:/Applications/Docker/bin:/b:/usr/local/bin"
        )

    def test_nothing_detected_is_empty(self, ready, monkeypatch):
        monkeypatch.setattr(local.shutil, "which", lambda *a, **k: None)
        _only_these_tool_dirs(monkeypatch)
        local.setup()
        assert _play_vars(ready.call_args.args[1])["remo_local_path"] == "/b"


class TestSwitchNote:
    """After setup, one line says whether the machine runs tmux or still waits
    for live Zellij sessions to end (spec 033, FR-080); replaces the note about
    sessions started outside a pinned directory."""

    def _host_info(self, home, text):
        info = home / ".local" / "state" / "remo" / "host-info"
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_text(text)

    def test_switched_with_a_zellij_binary_says_it_is_left_alone(self, ready, home, monkeypatch, capsys):
        self._host_info(home, "host_kind=local\nmenu_command=1\ninstalled_by=1\nmultiplexer=tmux\n")
        monkeypatch.setattr(local.shutil, "which", lambda t, *a, **k: "/bin/zellij" if t == "zellij" else None)
        local.setup()
        out = capsys.readouterr().out
        assert "remo no longer uses Zellij here" in out and "untouched" in out

    def test_the_zellij_note_is_said_once(self, ready, home, monkeypatch, capsys):
        self._host_info(home, "multiplexer=tmux\n")
        monkeypatch.setattr(local.shutil, "which", lambda t, *a, **k: "/bin/zellij" if t == "zellij" else None)
        local.setup()
        assert "remo no longer uses Zellij here" in capsys.readouterr().out
        local.setup()
        captured = capsys.readouterr()
        assert "Zellij" not in captured.out + captured.err
        assert "Already up to date" in captured.out

    def test_switched_without_zellij_is_silent(self, ready, home, monkeypatch, capsys):
        self._host_info(home, "multiplexer=tmux\n")
        monkeypatch.setattr(local.shutil, "which", lambda *a, **k: None)
        local.setup()
        captured = capsys.readouterr()
        out = captured.out + captured.err
        assert "Zellij" not in out and "pending" not in out

    @pytest.mark.parametrize("text", [None, "host_kind=local\nmenu_command=1\n", "multiplexer=zellij\n"])
    def test_a_deferred_switch_is_said_to_be_pending(self, ready, home, capsys, text):
        if text is not None:
            self._host_info(home, text)
        local.setup()
        err = capsys.readouterr().err
        assert "switch to tmux is pending" in err and "zellij kill-session NAME" in err

    def test_the_old_pinned_directory_note_is_gone(self, ready, home, monkeypatch, capsys):
        monkeypatch.setattr(local.platform, "system", lambda: "Darwin")
        local.setup()
        captured = capsys.readouterr()
        assert "started before this upgrade" not in captured.out + captured.err
        assert not hasattr(local, "_note_sessions_outside_session_dir")


def test_a_changed_host_info_makes_setup_report_a_change(ready, home):
    local.setup()

    def rewrite_host_info(*a, **k):
        info = home / ".local" / "state" / "remo" / "host-info"
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_text("host_kind=local\nmenu_command=1\ninstalled_by=NEW\n")
        return 0

    ready.side_effect = rewrite_host_info
    assert local.setup().changed is True


class TestOfferedPackages:
    """Spec 043: which missing rows carry a package (offered) and which are advice."""

    def test_with_homebrew_missing_tools_are_offered(self, toolbox):
        _full(toolbox)
        _shim(toolbox, "brew", "exit 0")
        for tool in ("fzf", "caddy", "gh"):
            (toolbox / tool).unlink()
        rows = _by_name(local.check_prerequisites())
        assert rows["fzf"].package == "fzf" and rows["fzf"].install_hint == "brew install fzf"
        assert rows["caddy >= 2.11"].package == "caddy" and rows["gh"].package == "gh"
        assert local.current_manager() == "brew"

    def test_present_rows_carry_no_package(self, toolbox):
        _full(toolbox)
        _shim(toolbox, "brew", "exit 0")
        assert all(r.package is None for r in local.check_prerequisites())

    def test_with_homebrew_deacon_is_still_advice(self, toolbox):
        # No Homebrew formula for deacon yet: never put it in a batch.
        _full(toolbox)
        _shim(toolbox, "brew", "exit 0")
        (toolbox / "deacon").unlink()
        (toolbox / "fzf").unlink()
        rows = _by_name(local.check_prerequisites())
        row = rows["devcontainer runtime"]
        assert row.package is None and "npm install -g @devcontainers/cli" in row.install_hint
        assert rows["fzf"].package == "fzf"

    def test_macos_without_homebrew_keeps_the_hint_but_offers_nothing(self, toolbox):
        _full(toolbox)
        (toolbox / "fzf").unlink()
        row = _by_name(local.check_prerequisites())["fzf"]
        assert row.install_hint == "brew install fzf" and row.package is None
        assert local.current_manager() is None

    def test_too_old_tmux_is_offered_through_homebrew(self, toolbox):
        _full(toolbox)
        _shim(toolbox, "brew", "exit 0")
        _shim(toolbox, "tmux", 'echo "tmux 3.3a"')
        assert _by_name(local.check_prerequisites())["tmux >= 3.4"].package == "tmux"

    def test_missing_engine_is_advice_even_with_homebrew(self, toolbox):
        _full(toolbox)
        _shim(toolbox, "brew", "exit 0")
        (toolbox / "docker").unlink()
        row = _by_name(local.check_prerequisites())["container engine"]
        assert row.package is None and "OrbStack" in row.install_hint

    def _linux(self, toolbox, monkeypatch, tmp_path, os_release: str, manager: str) -> None:
        release = tmp_path / "os-release"
        release.write_text(os_release)
        monkeypatch.setattr(local.platform, "system", lambda: "Linux")
        monkeypatch.setattr(local, "OS_RELEASE_PATH", release)
        _shim(toolbox, manager, "exit 0")

    def test_debian_12_apt_tmux_is_advice_fzf_offered(self, toolbox, monkeypatch, tmp_path):
        _full(toolbox)
        self._linux(toolbox, monkeypatch, tmp_path, "ID=debian\nVERSION_ID=12\n", "apt")
        for tool in ("tmux", "fzf", "caddy"):
            (toolbox / tool).unlink()
        rows = _by_name(local.check_prerequisites())
        assert rows["tmux >= 3.4"].package is None and "newer tmux" in rows["tmux >= 3.4"].install_hint
        assert rows["fzf"].package == "fzf" and rows["fzf"].install_hint == "sudo apt install fzf"
        assert rows["caddy >= 2.11"].package is None
        assert "official Caddy packages" in rows["caddy >= 2.11"].install_hint

    def test_linux_without_homebrew_deacon_is_advice(self, toolbox, monkeypatch, tmp_path):
        _full(toolbox)
        self._linux(toolbox, monkeypatch, tmp_path, "ID=fedora\n", "dnf")
        (toolbox / "deacon").unlink()
        row = _by_name(local.check_prerequisites())["devcontainer runtime"]
        assert row.package is None and "npm install -g @devcontainers/cli" in row.install_hint

    def test_distribution_program_absent_offers_nothing(self, toolbox, monkeypatch, tmp_path):
        _full(toolbox)
        self._linux(toolbox, monkeypatch, tmp_path, "ID=arch\n", "not-pacman")
        (toolbox / "gh").unlink()
        row = _by_name(local.check_prerequisites())["gh"]
        assert row.package is None and row.install_hint == "sudo pacman -S github-cli"
