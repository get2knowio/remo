"""CLI-layer tests for `remo local` (spec 029, contracts/cli-local.md)."""

from __future__ import annotations

import json
import subprocess

import pytest
from click.testing import CliRunner

from remo_cli.cli.local import local
from remo_cli.core.errors import (
    OperationFailedError,
    PreconditionError,
    PrerequisiteInstallError,
    UserAbortedError,
)
from remo_cli.providers import local as provider


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def test_group_lists_the_five_commands(runner):
    result = runner.invoke(local, ["--help"])
    for command in ("setup", "check", "add", "remove", "list"):
        assert command in result.output


class TestSetupCommand:
    def test_forwards_every_option(self, runner, mocker):
        setup = mocker.patch.object(provider, "setup")
        result = runner.invoke(
            local, ["setup", "--name", "work", "--projects-dir", "/p", "--yes", "-v"]
        )
        assert result.exit_code == 0, result.output
        setup.assert_called_once_with(
            name="work",
            projects_dir="/p",
            assume_yes=True,
            verbose=True,
            ssh_resume=None,
            install_yes=True,
        )

    def test_defaults(self, runner, mocker):
        setup = mocker.patch.object(provider, "setup")
        runner.invoke(local, ["setup"])
        setup.assert_called_once_with(
            name=None,
            projects_dir=None,
            assume_yes=False,
            verbose=False,
            ssh_resume=None,
            install_yes=False,
        )

    @pytest.mark.parametrize(
        "flag,expected", [("--allow-ssh-resume", True), ("--no-allow-ssh-resume", False)]
    )
    def test_ssh_resume_flag_is_tri_state(self, runner, mocker, flag, expected):
        setup = mocker.patch.object(provider, "setup")
        result = runner.invoke(local, ["setup", flag])
        assert result.exit_code == 0, result.output
        assert setup.call_args.kwargs["ssh_resume"] is expected

    def test_empty_projects_dir_clears(self, runner, mocker):
        setup = mocker.patch.object(provider, "setup")
        runner.invoke(local, ["setup", "--projects-dir", ""])
        assert setup.call_args.kwargs["projects_dir"] == ""

    def test_invalid_name_is_rejected_before_the_provider(self, runner, mocker):
        setup = mocker.patch.object(provider, "setup")
        result = runner.invoke(local, ["setup", "--name", "-bad"])
        assert result.exit_code != 0
        setup.assert_not_called()

    @pytest.mark.parametrize(
        "error,code",
        [(PreconditionError("tools missing"), 1), (OperationFailedError("rc=2"), 1)],
    )
    def test_typed_errors_become_exit_codes(self, runner, mocker, error, code):
        mocker.patch.object(provider, "setup", side_effect=error)
        result = runner.invoke(local, ["setup"])
        assert result.exit_code == code
        assert str(error) in result.output

    def test_missing_prerequisite_end_to_end_registers_nothing(
        self, runner, mocker, tmp_config_dir
    ):
        mocker.patch.object(
            provider, "check_prerequisites",
            return_value=[provider.Prerequisite("fzf", True, "missing", "no", "brew install fzf")],
        )
        play = mocker.patch.object(provider, "run_playbook")
        result = runner.invoke(local, ["setup"])
        assert result.exit_code == 1
        assert "brew install fzf" in result.output
        play.assert_not_called()
        assert provider.get_local_host() is None


class TestCheckCommand:
    def _results(self, *, missing: bool):
        rows = [provider.Prerequisite("git", True, "present", "/usr/bin/git", "")]
        if missing:
            rows.append(provider.Prerequisite("tmux >= 3.4", True, "missing", "no", "brew install tmux"))
        else:
            rows.append(
                provider.Prerequisite("container engine", True, "not_running", "stopped", "")
            )
        return rows

    def test_exit_0_when_every_required_tool_is_present_warnings_allowed(self, runner, mocker):
        mocker.patch.object(provider, "check_prerequisites", return_value=self._results(missing=False))
        result = runner.invoke(local, ["check"])
        assert result.exit_code == 0
        assert "not running" in result.output and "Local host:" in result.output

    def test_exit_1_when_a_required_tool_is_missing(self, runner, mocker):
        mocker.patch.object(provider, "check_prerequisites", return_value=self._results(missing=True))
        result = runner.invoke(local, ["check"])
        assert result.exit_code == 1
        assert "brew install tmux" in result.output

    def test_never_writes(self, runner, mocker, tmp_config_dir):
        mocker.patch.object(provider, "check_prerequisites", return_value=self._results(missing=False))
        play = mocker.patch.object(provider, "run_playbook")
        runner.invoke(local, ["check"])
        play.assert_not_called()
        assert not (tmp_config_dir / "registry.json").exists()


class TestProjectCommands:
    def test_add(self, runner, mocker):
        add = mocker.patch.object(provider, "add_project")
        result = runner.invoke(local, ["add", "/x/a", "--name", "alpha"])
        assert result.exit_code == 0, result.output
        add.assert_called_once_with("/x/a", "alpha")

    def test_remove(self, runner, mocker):
        rm = mocker.patch.object(provider, "remove_project")
        assert runner.invoke(local, ["remove", "a"]).exit_code == 0
        rm.assert_called_once_with("a")

    def test_list_renders_the_table(self, runner, mocker):
        mocker.patch.object(
            provider, "list_projects",
            return_value=[{"name": "a", "path": "/x/a", "source": "index", "status": "ok"}],
        )
        result = runner.invoke(local, ["list"])
        assert result.exit_code == 0
        assert "/x/a" in result.output and "added" in result.output

    def test_remo_host_refusal_is_one_actionable_line(self, runner, mocker):
        mocker.patch.object(
            provider, "add_project",
            side_effect=PreconditionError("no such directory: /nope"),
        )
        result = runner.invoke(local, ["add", "/nope"])
        assert result.exit_code == 1
        assert "no such directory: /nope" in result.output
        assert "Traceback" not in result.output

    def test_setup_not_completed(self, runner, tmp_config_dir):
        result = runner.invoke(local, ["list"])
        assert result.exit_code == 1
        assert "remo local setup" in result.output


# ---------------------------------------------------------------------------
# spec 043: --yes and --json on check and setup, the install offer end to end
# ---------------------------------------------------------------------------

P = provider.Prerequisite
MISSING = [
    P("git", True, "present", "/usr/bin/git", ""),
    P("fzf", True, "missing", "not found on PATH", "brew install fzf", package="fzf"),
    P("gh", False, "missing", "not found on PATH", "brew install gh", package="gh"),
]
FIXED = [
    P("git", True, "present", "/usr/bin/git", ""),
    P("fzf", True, "present", "/b/fzf", ""),
    P("gh", False, "present", "/b/gh", ""),
]


class Recorder:
    def __init__(self, status: int = 0) -> None:
        self.calls: list[tuple[list[str], bool]] = []
        self.status = status

    def __call__(self, argv, stdout_to_stderr):  # noqa: ANN001
        self.calls.append((list(argv), stdout_to_stderr))
        return self.status


@pytest.fixture
def offer(mocker, monkeypatch, tmp_config_dir):
    """A brew machine missing fzf and gh; the default runner is replaced by a recorder."""
    monkeypatch.setattr(provider, "current_manager", lambda: "brew")
    monkeypatch.setattr(provider.packages, "is_root", lambda: False)
    recorder = Recorder()
    monkeypatch.setattr(provider, "_install_runner", recorder)
    detect = mocker.patch.object(provider, "check_prerequisites", side_effect=[MISSING, FIXED])
    return recorder, detect


def _one_document(stdout: str) -> dict:
    doc = json.loads(stdout)  # raises if stdout holds anything but one document
    assert doc["schema"] == 1
    return doc


class TestCheckOffer:
    def test_no_terminal_prints_the_command_installs_nothing_exit_1(self, runner, offer):
        recorder, _ = offer
        result = runner.invoke(local, ["check"])  # CliRunner stdin is not a terminal
        assert result.exit_code == 1
        assert "brew install fzf gh" in result.output
        assert recorder.calls == []

    def test_yes_installs_detects_again_and_exits_0(self, runner, offer):
        recorder, detect = offer
        result = runner.invoke(local, ["check", "--yes"])
        assert result.exit_code == 0, result.output
        assert recorder.calls == [(["brew", "install", "fzf", "gh"], False)]
        assert detect.call_count == 2
        assert result.output.count("DETAIL / INSTALL") == 2 and "Checking again" in result.output

    def test_terminal_yes_installs(self, runner, offer, monkeypatch):
        recorder, _ = offer
        monkeypatch.setattr(provider, "_is_interactive", lambda: True)
        result = runner.invoke(local, ["check"], input="y\n")
        assert result.exit_code == 0, result.output
        assert "Install these now? [y/N]" in result.output
        assert len(recorder.calls) == 1

    def test_terminal_no_changes_nothing(self, runner, offer, monkeypatch):
        recorder, _ = offer
        monkeypatch.setattr(provider, "_is_interactive", lambda: True)
        result = runner.invoke(local, ["check"], input="n\n")
        assert result.exit_code == 1  # fzf is required and still missing
        assert recorder.calls == [] and "Nothing was installed." in result.output

    def test_terminal_end_of_input_declines(self, runner, offer, monkeypatch):
        recorder, _ = offer
        monkeypatch.setattr(provider, "_is_interactive", lambda: True)
        result = runner.invoke(local, ["check"], input="")
        assert result.exit_code == 1 and recorder.calls == []

    def test_failed_install_exits_1_naming_command_and_status(self, runner, offer):
        recorder, _ = offer
        recorder.status = 100
        result = runner.invoke(local, ["check", "--yes"])
        assert result.exit_code == 1
        assert "exit status 100" in result.output and "brew install fzf gh" in result.output

    def test_json_without_yes_never_asks_and_reports_offered(self, runner, offer, monkeypatch):
        recorder, _ = offer
        monkeypatch.setattr(provider, "_is_interactive", lambda: True)
        result = runner.invoke(local, ["check", "--json"], input="y\n")
        assert recorder.calls == []
        doc = _one_document(result.stdout)
        assert result.exit_code == 1
        assert doc["install"]["outcome"] == "not_asked" and doc["install"]["asked"] is False
        assert doc["install"]["command"] == ["brew", "install", "fzf", "gh"]
        assert {r["name"]: r["action"] for r in doc["prerequisites"]} == {
            "git": "none", "fzf": "offered", "gh": "offered"
        }
        assert doc["local_host"]["set_up"] is False
        assert "Install these now?" not in result.output

    def test_json_yes_installs_and_stdout_is_one_document(self, runner, offer):
        recorder, _ = offer
        result = runner.invoke(local, ["check", "--json", "--yes"])
        assert result.exit_code == 0, result.output
        doc = _one_document(result.stdout)
        assert doc["install"]["outcome"] == "installed" and doc["install"]["exit_status"] == 0
        assert recorder.calls == [(["brew", "install", "fzf", "gh"], True)]  # its stdout → stderr
        assert "DETAIL / INSTALL" in result.stderr

    def test_json_failure_keeps_the_report(self, runner, offer):
        recorder, _ = offer
        recorder.status = 2
        result = runner.invoke(local, ["check", "--json", "--yes"])
        assert result.exit_code == 1
        doc = _one_document(result.stdout)
        assert doc["error"]["kind"] == "PrerequisiteInstallError"
        assert doc["install"]["outcome"] == "failed" and doc["install"]["exit_status"] == 2

    def test_nothing_missing_output_is_unchanged(self, runner, mocker, monkeypatch, tmp_config_dir):
        monkeypatch.setattr(provider, "current_manager", lambda: "brew")
        mocker.patch.object(provider, "check_prerequisites", return_value=FIXED)
        result = runner.invoke(local, ["check"])
        assert result.exit_code == 0
        assert "Install" not in result.output.replace("DETAIL / INSTALL", "")


@pytest.fixture
def played(mocker, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    mocker.patch.object(provider, "find_bash", return_value=("/b/bash", "5.2"))
    mocker.patch.object(provider, "detect_devcontainer_runtime", return_value=("deacon", "/b/d"))
    mocker.patch.object(provider, "detect_tmux", return_value=None)
    mocker.patch.object(provider, "detect_caddy", return_value=None)
    return mocker.patch.object(provider, "run_playbook", return_value=0)


class TestSetupOffer:
    def test_yes_installs_then_sets_up(self, runner, offer, played):
        recorder, _ = offer
        result = runner.invoke(local, ["setup", "--yes"])
        assert result.exit_code == 0, result.output
        assert recorder.calls == [(["brew", "install", "fzf", "gh"], False)]
        played.assert_called_once()
        assert provider.get_local_host() is not None

    def test_no_terminal_without_yes_is_todays_failure(self, runner, offer, played):
        recorder, _ = offer
        result = runner.invoke(local, ["setup"])
        assert result.exit_code == 1
        assert "required tools are missing: fzf" in result.output
        assert recorder.calls == [] and played.call_count == 0

    def test_declined_on_a_terminal_is_exit_3(self, runner, offer, played, monkeypatch):
        recorder, _ = offer
        monkeypatch.setattr(provider, "_is_interactive", lambda: True)
        result = runner.invoke(local, ["setup"], input="n\n")
        assert result.exit_code == UserAbortedError("x").exit_code == 3
        assert recorder.calls == [] and played.call_count == 0

    def test_failed_install_registers_nothing(self, runner, offer, played):
        recorder, _ = offer
        recorder.status = 1
        result = runner.invoke(local, ["setup", "--yes"])
        assert result.exit_code == PrerequisiteInstallError("x", [], 1).exit_code == 1
        assert played.call_count == 0 and provider.get_local_host() is None

    def test_json_success_document(self, runner, offer, played):
        result = runner.invoke(local, ["setup", "--json", "--yes"])
        assert result.exit_code == 0, result.output
        doc = _one_document(result.stdout)
        assert doc["setup"] == {"name": "local", "changed": True}
        assert doc["install"]["outcome"] == "installed"
        assert "is set up" in result.stderr  # human progress moved off stdout

    def test_json_failure_document_keeps_the_report(self, runner, offer, played):
        result = runner.invoke(local, ["setup", "--json"])
        assert result.exit_code == 1
        doc = _one_document(result.stdout)
        assert doc["error"]["kind"] == "PreconditionError"
        assert doc["install"]["outcome"] == "not_asked"
        assert [r["action"] for r in doc["prerequisites"]] == ["none", "offered", "offered"]
        assert played.call_count == 0

    def test_json_with_verbose_is_a_usage_error(self, runner, offer, played):
        result = runner.invoke(local, ["setup", "--json", "-v"])
        assert result.exit_code == 2
        _one_document(result.stdout)
        assert played.call_count == 0


@pytest.fixture
def galaxy_down(mocker, monkeypatch, tmp_path, tmp_config_dir):
    """Everything present; the real run_playbook runs, and ansible-galaxy fails."""
    from remo_cli.core import ansible_runner

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(provider, "current_manager", lambda: "brew")
    mocker.patch.object(provider, "check_prerequisites", return_value=FIXED)
    mocker.patch.object(provider, "find_bash", return_value=("/b/bash", "5.2"))
    mocker.patch.object(provider, "detect_devcontainer_runtime", return_value=("deacon", "/b/d"))
    mocker.patch.object(provider, "detect_tmux", return_value=None)
    mocker.patch.object(provider, "detect_caddy", return_value=None)
    mocker.patch.object(ansible_runner, "_find_co_installed", side_effect=lambda n: f"/bin/{n}")
    calls: list[list[str]] = []

    def fake_run(argv, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        calls.append(list(argv))
        assert argv[0] == "/bin/ansible-galaxy", f"ran past the failed install: {argv}"
        return subprocess.CompletedProcess(argv, 1, "", "ERROR! galaxy.example unreachable")

    mocker.patch.object(ansible_runner.subprocess, "run", side_effect=fake_run)
    # git is available, so the GitHub fallback is tried too (and fails the same way).
    mocker.patch.object(ansible_runner.shutil, "which", return_value="/usr/bin/git")
    return calls, tmp_config_dir


class TestCollectionsInstallFailure:
    """Spec 043 T023: a Galaxy failure is a typed error, not a bare exit, so
    `--json` callers get their error document (exit status unchanged: 1)."""

    def test_text_mode_prints_the_error_and_exits_1(self, runner, galaxy_down):
        calls, home = galaxy_down
        result = runner.invoke(local, ["setup"])
        assert result.exit_code == 1, result.output
        assert "Failed to install Ansible collections" in result.output
        assert "galaxy.example unreachable" in result.output
        # Galaxy, then the same collections from GitHub; both failing is one error.
        assert [c[0] for c in calls] == ["/bin/ansible-galaxy", "/bin/ansible-galaxy"]
        assert "requirements-github.yml" in calls[1][-1]
        assert provider.get_local_host() is None
        assert not (home / "collections.lock").exists()

    def test_json_mode_prints_one_error_document(self, runner, galaxy_down):
        result = runner.invoke(local, ["setup", "--json"])
        assert result.exit_code == 1, result.output
        doc = _one_document(result.stdout)
        assert doc["error"]["kind"] == "AnsibleCollectionsError"
        assert "galaxy.example unreachable" in doc["error"]["message"]
        assert doc["install"]["outcome"] == "none"
        assert "Failed to install Ansible collections" in result.stderr
        assert provider.get_local_host() is None


@pytest.fixture
def play_interrupted(mocker, monkeypatch, tmp_path, tmp_config_dir):
    """Everything present; the real run_playbook starts the play, and Ctrl-C arrives."""
    import signal

    from remo_cli.core import ansible_runner

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(provider, "current_manager", lambda: "brew")
    mocker.patch.object(provider, "check_prerequisites", return_value=FIXED)
    mocker.patch.object(provider, "find_bash", return_value=("/b/bash", "5.2"))
    mocker.patch.object(provider, "detect_devcontainer_runtime", return_value=("deacon", "/b/d"))
    mocker.patch.object(provider, "detect_tmux", return_value=None)
    mocker.patch.object(provider, "detect_caddy", return_value=None)
    mocker.patch.object(ansible_runner, "_find_co_installed", side_effect=lambda n: f"/bin/{n}")
    mocker.patch.object(ansible_runner, "_ensure_collections")
    mocker.patch.object(ansible_runner.time, "sleep")
    proc = mocker.MagicMock()
    proc.poll.side_effect = lambda: signal.getsignal(signal.SIGINT)(signal.SIGINT, None)
    mocker.patch.object(ansible_runner.subprocess, "Popen", return_value=proc)
    return proc


class TestInterruptedPlay:
    """Ctrl-C during the play is a typed error, not sys.exit(130), so `--json`
    callers get their error document; the exit status stays 130."""

    def test_json_mode_prints_one_error_document_and_exits_130(self, runner, play_interrupted):
        result = runner.invoke(local, ["setup", "--json"])
        assert result.exit_code == 130, result.output
        doc = _one_document(result.stdout)
        assert doc["error"]["kind"] == "OperationInterruptedError"
        assert "local_setup.yml" in doc["error"]["message"]
        play_interrupted.kill.assert_called()
        assert provider.get_local_host() is None

    def test_text_mode_says_so_and_exits_130(self, runner, play_interrupted):
        result = runner.invoke(local, ["setup"])
        assert result.exit_code == 130, result.output
        assert "Interrupted: the local_setup.yml play was stopped" in result.output
        assert provider.get_local_host() is None


# ---- --json keeps file descriptor 1 for the document (spec 043 FR-024) ----------

_CHILD_WRITES_TO_STDOUT = r"""
import json, subprocess, sys
from remo_cli.cli.local import local
from remo_cli.providers import local as provider

def child():
    # A child process inherits file descriptor 1, not Python's sys.stdout: an
    # Ansible play passed through by REMO_VERBOSE=1, sudo, a package manager.
    subprocess.run([sys.executable, "-c", "print('LEAKED-FROM-A-CHILD')"], check=True)

def setup(**kwargs):
    child()
    return provider.SetupResult("local", False)

def ensure_prerequisites(**kwargs):
    child()
    return provider.InstallReport("brew", None, False, "none", None, [], [], {})

provider.setup = setup
provider.ensure_prerequisites = ensure_prerequisites
provider.local_host_summary = lambda: {"name": None, "set_up": False}
try:
    local.main(sys.argv[1:], standalone_mode=False)
except SystemExit:
    pass
"""


@pytest.mark.parametrize("verb", ["setup", "check"])
def test_json_child_process_output_goes_to_stderr(verb: str, tmp_path) -> None:
    import subprocess
    import sys

    done = subprocess.run(
        [sys.executable, "-c", _CHILD_WRITES_TO_STDOUT, verb, "--json"],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=60,
        check=False,
    )
    assert "LEAKED-FROM-A-CHILD" in done.stderr, done.stderr
    assert "LEAKED-FROM-A-CHILD" not in done.stdout
    doc = json.loads(done.stdout)  # exactly one document, nothing else
    assert doc["schema"] == 1


class TestSetupRefreshesCompletion:
    """After an upgrade, setup regenerates completion scripts an older remo wrote."""

    @pytest.fixture
    def fish_script(self, tmp_path, monkeypatch, mocker, tmp_config_dir):
        home = tmp_path / "home"
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
        mocker.patch.object(provider, "setup")
        path = home / ".config/fish/completions/remo.fish"
        path.parent.mkdir(parents=True)
        return path

    def test_a_stale_script_is_rewritten_for_this_remo(self, runner, fish_script):
        import remo_cli

        fish_script.write_text("# remo shell completion for fish — generated by remo 5.0.0rc1.\n")
        result = runner.invoke(local, ["setup"])
        assert result.exit_code == 0, result.output
        assert f"generated by remo {remo_cli.__version__}." in fish_script.read_text()
        assert "Refreshed the fish completion script (it was from remo 5.0.0rc1)" in result.output

    def test_no_script_installs_nothing(self, runner, fish_script):
        result = runner.invoke(local, ["setup"])
        assert result.exit_code == 0, result.output
        assert not fish_script.exists()
        assert "completion" not in result.output

    def test_a_current_script_is_left_alone(self, runner, fish_script):
        import remo_cli

        text = f"# remo shell completion for fish — generated by remo {remo_cli.__version__}.\n"
        fish_script.write_text(text)
        result = runner.invoke(local, ["setup"])
        assert fish_script.read_text() == text
        assert "Refreshed" not in result.output

    def test_json_mode_keeps_stdout_one_document(self, runner, fish_script, mocker):
        fish_script.write_text("# remo shell completion for fish — generated by remo 5.0.0rc1.\n")
        provider.setup.return_value = provider.SetupResult("local", False)
        result = runner.invoke(local, ["setup", "--json"])
        assert result.exit_code == 0, result.output
        doc = _one_document(result.stdout)
        assert doc["setup"] == {"name": "local", "changed": False}
        assert "Refreshed the fish completion script" in result.stderr

    def test_a_bash_rc_file_is_not_touched(self, runner, fish_script):
        home = fish_script.parents[3]
        rc = home / ".bashrc"
        rc.write_text("# mine\n")
        from remo_cli.core.completion import layout_for

        bash = layout_for("bash", home=home).script_path
        bash.parent.mkdir(parents=True, exist_ok=True)
        bash.write_text("# remo shell completion for bash — generated by remo 5.0.0rc1.\n")
        result = runner.invoke(local, ["setup"])
        assert result.exit_code == 0, result.output
        assert rc.read_text() == "# mine\n"
        assert "Refreshed the bash completion script" in result.output
