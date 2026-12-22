"""providers/local.py — the consent-gated install offer (spec 043).

No package manager ever runs here: every install goes through a fake runner
that records its argument list, and detection is a scripted sequence.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from remo_cli.core.errors import PreconditionError, PrerequisiteInstallError, UserAbortedError
from remo_cli.providers import local
from remo_cli.providers import local_packages as packages

P = local.Prerequisite


def _present(name: str, required: bool = True) -> local.Prerequisite:
    return P(name, required, "present", f"/b/{name}", "")


def _offered(name: str, package: str, required: bool = True) -> local.Prerequisite:
    return P(name, required, "missing", "not found on PATH", f"brew install {package}", package=package)


MISSING_FZF_CADDY = [
    _present("bash >= 4"),
    _present("git"),
    _offered("fzf", "fzf"),
    _present("container engine"),
    _offered("caddy >= 2.11", "caddy", required=False),
]
ALL_PRESENT = [
    _present("bash >= 4"),
    _present("git"),
    _present("fzf"),
    _present("container engine"),
    _present("caddy >= 2.11", required=False),
]


class FakeRunner:
    def __init__(self, status: int = 0, exc: BaseException | None = None) -> None:
        self.calls: list[tuple[list[str], bool]] = []
        self.status = status
        self.exc = exc

    def __call__(self, argv: list[str], stdout_to_stderr: bool) -> int:
        self.calls.append((list(argv), stdout_to_stderr))
        if self.exc is not None:
            raise self.exc
        return self.status


@pytest.fixture
def brew(monkeypatch):
    monkeypatch.setattr(local, "current_manager", lambda: "brew")
    monkeypatch.setattr(packages, "is_root", lambda: False)


def _answer(monkeypatch, reply: str | None) -> list[str]:
    prompts: list[str] = []

    def fake_input(prompt: str = "") -> str:
        prompts.append(prompt)
        if reply is None:
            raise EOFError
        return reply

    monkeypatch.setattr("builtins.input", fake_input)
    return prompts


def _detect(mocker, *sequence):
    return mocker.patch.object(local, "check_prerequisites", side_effect=list(sequence))


def _never_prompted(monkeypatch) -> None:
    def boom(prompt: str = "") -> str:
        raise AssertionError(f"prompted: {prompt}")

    monkeypatch.setattr("builtins.input", boom)


# ---------------------------------------------------------------------------
# offer_install: the gate itself
# ---------------------------------------------------------------------------


class TestOfferGate:
    def test_yes_runs_one_command_for_the_batch_and_detects_again(self, brew, monkeypatch, capsys):
        prompts = _answer(monkeypatch, "y")
        runner = FakeRunner()
        report = local.offer_install(
            MISSING_FZF_CADDY,
            verb="setup",
            interactive=True,
            runner=runner,
            recheck=lambda: ALL_PRESENT,
        )
        assert runner.calls == [(["brew", "install", "fzf", "caddy"], False)]
        assert prompts == ["Install these now? [y/N] "]
        assert report.outcome == "installed" and report.asked and report.exit_status == 0
        assert report.actions["fzf"] == "installed" and report.actions["caddy >= 2.11"] == "installed"
        assert report.actions["git"] == "none"
        out = capsys.readouterr().out
        assert "brew install fzf caddy" in out and "Checking again" in out

    @pytest.mark.parametrize("reply", ["n", "", "nope", None])
    def test_anything_but_yes_installs_nothing(self, brew, monkeypatch, capsys, reply):
        _answer(monkeypatch, reply)
        runner = FakeRunner()
        report = local.offer_install(
            MISSING_FZF_CADDY, verb="setup", interactive=True, runner=runner
        )
        assert runner.calls == []
        assert report.outcome == "declined" and report.asked
        assert report.actions["fzf"] == "declined"
        captured = capsys.readouterr()
        # contracts/cli-local.md: the decline line is on stderr.
        assert "Nothing was installed." in captured.err
        assert "Nothing was installed." not in captured.out
        if reply is None:  # end of input names the flag (spec 039)
            assert "--yes" in captured.err

    def test_install_yes_runs_without_asking_with_the_assume_yes_form(self, monkeypatch):
        monkeypatch.setattr(local, "current_manager", lambda: "apt")
        monkeypatch.setattr(packages, "is_root", lambda: False)
        _never_prompted(monkeypatch)
        runner = FakeRunner()
        report = local.offer_install(
            MISSING_FZF_CADDY[:3],
            verb="setup",
            install_yes=True,
            interactive=False,
            runner=runner,
            recheck=lambda: ALL_PRESENT[:3],
        )
        assert runner.calls == [(["sudo", "apt", "install", "-y", "fzf"], False)]
        assert report.outcome == "installed" and not report.asked

    def test_no_terminal_prints_the_command_and_changes_nothing(self, brew, monkeypatch, capsys):
        _never_prompted(monkeypatch)
        runner = FakeRunner()
        report = local.offer_install(
            MISSING_FZF_CADDY, verb="setup", interactive=False, runner=runner
        )
        assert runner.calls == []
        assert report.outcome == "not_asked" and report.actions["fzf"] == "offered"
        captured = capsys.readouterr()
        assert "brew install fzf caddy" in captured.out
        assert "No terminal to ask on" in captured.err and "--yes" in captured.err

    def test_interactive_defaults_to_whether_stdin_is_a_terminal(self, brew, monkeypatch):
        _never_prompted(monkeypatch)
        monkeypatch.setattr(local, "_is_interactive", lambda: False)
        runner = FakeRunner()
        report = local.offer_install(MISSING_FZF_CADDY, verb="check", runner=runner)
        assert report.outcome == "not_asked" and runner.calls == []

    def test_json_without_yes_never_asks_even_on_a_terminal(self, brew, monkeypatch, capsys):
        _never_prompted(monkeypatch)
        runner = FakeRunner()
        report = local.offer_install(
            MISSING_FZF_CADDY, verb="check", interactive=True, json_output=True, runner=runner
        )
        assert runner.calls == [] and report.outcome == "not_asked"
        assert "--json never asks" in capsys.readouterr().err

    def test_json_with_yes_sends_the_package_managers_stdout_to_stderr(self, brew, monkeypatch):
        _never_prompted(monkeypatch)
        runner = FakeRunner()
        local.offer_install(
            MISSING_FZF_CADDY,
            verb="check",
            install_yes=True,
            json_output=True,
            runner=runner,
            recheck=lambda: ALL_PRESENT,
        )
        assert runner.calls[0][1] is True

    def test_nothing_offered_asks_nothing_and_prints_nothing(self, brew, monkeypatch, capsys):
        _never_prompted(monkeypatch)
        rows = [_present("git"), P("container engine", True, "missing", "no docker", "install Docker")]
        runner = FakeRunner()
        report = local.offer_install(rows, verb="setup", interactive=True, runner=runner)
        assert report.outcome == "none" and report.command is None and runner.calls == []
        assert report.actions == {"git": "none", "container engine": "advice"}
        assert report.manager == "brew"  # reported even when there is nothing to offer
        rows = {r["name"]: r for r in report.to_dict()["prerequisites"]}
        assert rows["container engine"]["advice"] == "install Docker"
        assert rows["container engine"]["install_command"] is None
        assert capsys.readouterr().out == ""

    def test_no_package_manager_offers_nothing_even_with_yes(self, monkeypatch):
        monkeypatch.setattr(local, "current_manager", lambda: None)
        _never_prompted(monkeypatch)
        runner = FakeRunner()
        report = local.offer_install(
            MISSING_FZF_CADDY, verb="setup", install_yes=True, runner=runner
        )
        assert report.outcome == "none" and runner.calls == []

    def test_macos_without_homebrew_says_where_to_get_it(self, monkeypatch, capsys):
        monkeypatch.setattr(local, "current_manager", lambda: None)
        monkeypatch.setattr(local.platform, "system", lambda: "Darwin")
        local.offer_install(MISSING_FZF_CADDY, verb="check", runner=FakeRunner())
        assert packages.HOMEBREW_URL in capsys.readouterr().err

    def test_advice_rows_are_listed_and_never_in_the_batch(self, brew, monkeypatch, capsys):
        _answer(monkeypatch, "y")
        rows = [
            _offered("fzf", "fzf"),
            P("container engine", True, "missing", "no docker", "install Docker Desktop"),
        ]
        runner = FakeRunner()
        report = local.offer_install(
            rows, verb="setup", interactive=True, runner=runner, recheck=lambda: rows
        )
        assert runner.calls[0][0] == ["brew", "install", "fzf"]
        assert report.actions["container engine"] == "advice"
        assert "Install by hand: container engine — install Docker Desktop" in capsys.readouterr().out

    def test_an_engine_that_is_not_running_is_not_install_by_hand(
        self, brew, monkeypatch, capsys
    ):
        """It is installed; only a missing advice row gets an "Install by hand" line."""
        _answer(monkeypatch, "n")
        rows = [
            _offered("fzf", "fzf"),
            P("container engine", True, "not_running", "installed (docker) but not running", ""),
        ]
        local.offer_install(rows, verb="check", interactive=True, runner=FakeRunner())
        assert "Install by hand" not in capsys.readouterr().out

    def test_failure_is_reported_not_raised(self, brew, monkeypatch):
        _answer(monkeypatch, "y")
        report = local.offer_install(
            MISSING_FZF_CADDY, verb="setup", interactive=True, runner=FakeRunner(status=1)
        )
        assert report.outcome == "failed" and report.exit_status == 1
        assert report.actions["fzf"] == "failed"

    def test_still_missing_after_a_successful_install(self, brew, monkeypatch):
        _answer(monkeypatch, "y")
        report = local.offer_install(
            MISSING_FZF_CADDY,
            verb="setup",
            interactive=True,
            runner=FakeRunner(),
            recheck=lambda: MISSING_FZF_CADDY,
        )
        assert report.outcome == "installed"
        assert report.actions["fzf"] == "still_missing"

    def test_interrupt_is_an_abort(self, brew, monkeypatch):
        _answer(monkeypatch, "y")
        with pytest.raises(UserAbortedError, match="interrupted"):
            local.offer_install(
                MISSING_FZF_CADDY,
                verb="setup",
                interactive=True,
                runner=FakeRunner(exc=KeyboardInterrupt()),
            )

    def test_as_root_the_command_has_no_sudo(self, monkeypatch, capsys):
        monkeypatch.setattr(local, "current_manager", lambda: "dnf")
        monkeypatch.setattr(packages, "is_root", lambda: True)
        runner = FakeRunner()
        local.offer_install(
            MISSING_FZF_CADDY,
            verb="setup",
            install_yes=True,
            runner=runner,
            recheck=lambda: ALL_PRESENT,
        )
        assert runner.calls[0][0] == ["dnf", "install", "-y", "fzf", "caddy"]
        assert "    dnf install -y fzf caddy" in capsys.readouterr().out


class TestHomebrewUpgrade:
    """Spec 043 T022: an outdated formula Homebrew installed is offered as
    `brew upgrade NAME` (its `install` would leave it as it is)."""

    OLD_TMUX = P(
        "tmux >= 3.4",
        True,
        "missing",
        "/opt/homebrew/bin/tmux is tmux 3.3; 3.4 or later is needed",
        "brew upgrade tmux",
        package="tmux",
        upgrade=True,
    )
    NEW_TMUX = P("tmux >= 3.4", True, "present", "/opt/homebrew/bin/tmux (3.5)", "")

    def test_an_outdated_formula_is_upgraded_and_present_after_a_yes(
        self, brew, monkeypatch, capsys
    ):
        _answer(monkeypatch, "y")
        runner = FakeRunner()
        report = local.offer_install(
            [_present("git"), self.OLD_TMUX],
            verb="setup",
            interactive=True,
            runner=runner,
            recheck=lambda: [_present("git"), self.NEW_TMUX],
        )
        assert runner.calls == [(["brew", "upgrade", "tmux"], False)]
        assert report.outcome == "installed" and report.actions["tmux >= 3.4"] == "installed"
        assert report.command == ["brew", "upgrade", "tmux"]
        out = capsys.readouterr().out
        assert "remo can upgrade tmux >= 3.4 with Homebrew" in out
        assert "brew install" not in out

    def test_installs_and_upgrades_run_in_turn_after_one_yes(self, brew, monkeypatch, capsys):
        prompts = _answer(monkeypatch, "y")
        runner = FakeRunner()
        report = local.offer_install(
            [*MISSING_FZF_CADDY, self.OLD_TMUX],
            verb="check",
            interactive=True,
            runner=runner,
            recheck=lambda: [*ALL_PRESENT, self.NEW_TMUX],
        )
        assert [argv for argv, _ in runner.calls] == [
            ["brew", "install", "fzf", "caddy"],
            ["brew", "upgrade", "tmux"],
        ]
        assert len(prompts) == 1
        assert report.commands == [c for c, _ in runner.calls]
        doc = report.to_dict()
        assert doc["install"]["command"] == ["brew", "install", "fzf", "caddy"]
        rows = {r["name"]: r for r in doc["prerequisites"]}
        assert rows["tmux >= 3.4"]["install_command"] == "brew upgrade tmux"
        assert rows["fzf"]["install_command"] == "brew install fzf"

    def test_a_failed_upgrade_is_the_command_reported(self, brew, monkeypatch):
        _answer(monkeypatch, "y")

        class SecondFails(FakeRunner):
            def __call__(self, argv, stdout_to_stderr):
                super().__call__(argv, stdout_to_stderr)
                return 0 if len(self.calls) == 1 else 5

        runner = SecondFails()
        report = local.offer_install(
            [*MISSING_FZF_CADDY, self.OLD_TMUX], verb="setup", interactive=True, runner=runner
        )
        assert report.outcome == "failed" and report.exit_status == 5
        assert report.command == ["brew", "upgrade", "tmux"]
        with pytest.raises(PrerequisiteInstallError) as info:
            local.require_prerequisites(report, "setup")
        assert info.value.command == ["brew", "upgrade", "tmux"] and info.value.exit_status == 5
        assert "brew upgrade tmux" in str(info.value)

    def test_a_failed_install_does_not_go_on_to_the_upgrade(self, brew, monkeypatch):
        _answer(monkeypatch, "y")
        runner = FakeRunner(status=1)
        report = local.offer_install(
            [*MISSING_FZF_CADDY, self.OLD_TMUX], verb="setup", interactive=True, runner=runner
        )
        assert [argv for argv, _ in runner.calls] == [["brew", "install", "fzf", "caddy"]]
        assert report.outcome == "failed" and report.command == ["brew", "install", "fzf", "caddy"]

    def test_upgrade_is_homebrew_only(self):
        assert packages.upgrade_argv("brew", ["tmux", "caddy"]) == ["brew", "upgrade", "tmux", "caddy"]
        for manager in ("apt", "dnf", "pacman"):
            with pytest.raises(ValueError):
                packages.upgrade_argv(manager, ["tmux"])
        with pytest.raises(ValueError):
            packages.upgrade_argv("brew", ["--force"])

    def test_brew_installed_reads_brew_list_versions(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            out = "tmux 3.3a\n" if argv[-1] == "tmux" else ""
            return subprocess.CompletedProcess(argv, 0 if out else 1, out, "")

        which = lambda name: "/opt/homebrew/bin/brew"  # noqa: E731
        assert packages.brew_installed("tmux", which=which, run=run)
        assert not packages.brew_installed("caddy", which=which, run=run)
        assert calls == [
            ["/opt/homebrew/bin/brew", "list", "--versions", "tmux"],
            ["/opt/homebrew/bin/brew", "list", "--versions", "caddy"],
        ]
        assert not packages.brew_installed("tmux", which=lambda name: None, run=run)
        assert not packages.brew_installed("-x", which=which, run=run)

        def boom(argv, **kwargs):
            raise subprocess.TimeoutExpired(argv, 1)

        assert not packages.brew_installed("tmux", which=which, run=boom)


class TestRequire:
    def _report(self, outcome, results, status=None):
        return local.InstallReport(
            "brew", ["brew", "install", "fzf"], outcome == "declined", outcome, status,
            results, results, {},
        )

    def test_failed_install_names_the_command_and_status(self):
        with pytest.raises(PrerequisiteInstallError) as info:
            local.require_prerequisites(self._report("failed", MISSING_FZF_CADDY, 7), "check")
        assert info.value.exit_status == 7 and info.value.command == ["brew", "install", "fzf"]
        assert "exit status 7" in str(info.value) and "brew install fzf" in str(info.value)
        assert "remo local check" in str(info.value)

    def test_only_setup_says_nothing_was_registered(self):
        with pytest.raises(PrerequisiteInstallError, match="Nothing was registered"):
            local.require_prerequisites(self._report("failed", MISSING_FZF_CADDY, 1), "setup")
        with pytest.raises(PrerequisiteInstallError) as info:
            local.require_prerequisites(self._report("failed", MISSING_FZF_CADDY, 1), "check")
        assert "registered" not in str(info.value)

    def test_check_never_raises_for_missing_tools(self):
        local.require_prerequisites(self._report("declined", MISSING_FZF_CADDY), "check")

    def test_declined_with_a_required_tool_missing_is_exit_3(self):
        with pytest.raises(UserAbortedError, match="fzf") as info:
            local.require_prerequisites(self._report("declined", MISSING_FZF_CADDY), "setup")
        assert info.value.exit_code == 3

    @pytest.mark.parametrize("outcome", ["not_asked", "none", "installed"])
    def test_otherwise_todays_precondition_error(self, outcome):
        with pytest.raises(PreconditionError, match="required tools are missing: fzf") as info:
            local.require_prerequisites(self._report(outcome, MISSING_FZF_CADDY), "setup")
        assert info.value.exit_code == 1

    def test_optional_only_missing_is_fine(self):
        rows = [*ALL_PRESENT[:4], _offered("caddy >= 2.11", "caddy", required=False)]
        local.require_prerequisites(self._report("declined", rows), "setup")


# ---------------------------------------------------------------------------
# setup() end to end (detection scripted, playbook recorded)
# ---------------------------------------------------------------------------


@pytest.fixture
def home(tmp_path, monkeypatch, tmp_config_dir):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    return tmp_path / "home"


@pytest.fixture
def play(mocker, home, brew):
    mocker.patch.object(local, "find_bash", return_value=("/b/bash", "5.2"))
    mocker.patch.object(local, "detect_devcontainer_runtime", return_value=("deacon", "/b/deacon"))
    mocker.patch.object(local, "detect_tmux", return_value=("/b/tmux", "3.8"))
    mocker.patch.object(local, "detect_caddy", return_value=None)
    return mocker.patch.object(local, "run_playbook", return_value=0)


class TestSetupFlow:
    def test_missing_caddy_and_fzf_one_command_one_question_then_setup(
        self, play, mocker, monkeypatch, capsys
    ):
        """The spec's "done when": one command, asked once, installed, re-detected, finished."""
        prompts = _answer(monkeypatch, "y")
        _detect(mocker, MISSING_FZF_CADDY, ALL_PRESENT)
        # The just-installed Caddy is found when the play's variables are computed.
        mocker.patch.object(local, "detect_caddy", return_value=("/b/caddy", "2.11"))
        runner = FakeRunner()
        result = local.setup(interactive=True, runner=runner)
        assert runner.calls == [(["brew", "install", "fzf", "caddy"], False)]
        assert len(prompts) == 1
        assert result.changed and local.get_local_host() is not None
        play.assert_called_once()
        assert json.loads(play.call_args.args[1][1])["remo_local_caddy"] == "/b/caddy"

    def test_declined_required_tool_registers_nothing_and_exits_3(self, play, mocker, monkeypatch):
        _answer(monkeypatch, "n")
        _detect(mocker, MISSING_FZF_CADDY)
        runner = FakeRunner()
        with pytest.raises(UserAbortedError, match="fzf"):
            local.setup(interactive=True, runner=runner)
        assert runner.calls == []
        play.assert_not_called()
        assert local.get_local_host() is None

    def test_end_of_input_declines(self, play, mocker, monkeypatch):
        _answer(monkeypatch, None)
        _detect(mocker, MISSING_FZF_CADDY)
        with pytest.raises(UserAbortedError):
            local.setup(interactive=True, runner=FakeRunner())
        play.assert_not_called()

    def test_declining_only_optional_tools_is_not_an_error(self, play, mocker, monkeypatch, capsys):
        _answer(monkeypatch, "n")
        rows = [*ALL_PRESENT[:4], _offered("caddy >= 2.11", "caddy", required=False)]
        _detect(mocker, rows)
        runner = FakeRunner()
        result = local.setup(interactive=True, runner=runner)
        assert runner.calls == [] and result.changed
        assert "caddy >= 2.11" in capsys.readouterr().err

    def test_failed_install_stops_before_registering(self, play, mocker, monkeypatch):
        _answer(monkeypatch, "y")
        _detect(mocker, MISSING_FZF_CADDY)
        with pytest.raises(PrerequisiteInstallError, match=r"exit status 100"):
            local.setup(interactive=True, runner=FakeRunner(status=100))
        play.assert_not_called()
        assert local.get_local_host() is None

    def test_interrupted_install_registers_nothing(self, play, mocker, monkeypatch):
        _answer(monkeypatch, "y")
        _detect(mocker, MISSING_FZF_CADDY)
        with pytest.raises(UserAbortedError):
            local.setup(interactive=True, runner=FakeRunner(exc=KeyboardInterrupt()))
        play.assert_not_called()
        assert local.get_local_host() is None

    def test_still_missing_after_install_stops_as_today(self, play, mocker, monkeypatch, capsys):
        _answer(monkeypatch, "y")
        _detect(mocker, MISSING_FZF_CADDY, MISSING_FZF_CADDY)
        with pytest.raises(PreconditionError, match="required tools are missing: fzf"):
            local.setup(interactive=True, runner=FakeRunner())
        play.assert_not_called()
        # The fresh table is shown so the person sees what is still missing.
        assert capsys.readouterr().out.count("DETAIL / INSTALL") == 2

    def test_no_terminal_without_yes_installs_nothing_and_fails_as_today(
        self, play, mocker, monkeypatch, capsys
    ):
        _never_prompted(monkeypatch)
        _detect(mocker, MISSING_FZF_CADDY)
        runner = FakeRunner()
        with pytest.raises(PreconditionError, match="required tools are missing: fzf"):
            local.setup(interactive=False, runner=runner)
        assert runner.calls == []
        assert "brew install fzf caddy" in capsys.readouterr().out
        play.assert_not_called()

    def test_install_yes_without_a_terminal_installs(self, play, mocker, monkeypatch):
        _never_prompted(monkeypatch)
        _detect(mocker, MISSING_FZF_CADDY, ALL_PRESENT)
        runner = FakeRunner()
        local.setup(install_yes=True, interactive=False, runner=runner)
        assert runner.calls == [(["brew", "install", "fzf", "caddy"], False)]
        play.assert_called_once()

    def test_assume_yes_alone_is_not_consent_to_install(self, play, mocker, monkeypatch):
        """``remo shell``'s automatic upgrade calls setup(assume_yes=True): that yes was
        for the upgrade, so the install still needs its own (spec 043 FR-010)."""
        _never_prompted(monkeypatch)
        _detect(mocker, MISSING_FZF_CADDY)
        runner = FakeRunner()
        with pytest.raises(PreconditionError):
            local.setup(assume_yes=True, interactive=False, runner=runner)
        assert runner.calls == []

    def test_name_clash_is_refused_before_anything_is_offered(self, play, mocker, monkeypatch):
        from remo_cli.core.known_hosts import save_known_host
        from remo_cli.models.host import KnownHost

        save_known_host(KnownHost("ssh", "local", "box", "me"))
        detect = _detect(mocker, MISSING_FZF_CADDY)
        runner = FakeRunner()
        with pytest.raises(PreconditionError, match="already registered"):
            local.setup(install_yes=True, runner=runner)
        detect.assert_not_called()
        assert runner.calls == []

    def test_report_reaches_on_report_even_when_setup_stops(self, play, mocker, monkeypatch):
        _detect(mocker, MISSING_FZF_CADDY)
        seen: list[local.InstallReport] = []
        with pytest.raises(PreconditionError):
            local.setup(interactive=False, runner=FakeRunner(), on_report=seen.append)
        assert seen and seen[0].outcome == "not_asked"

    def test_json_output_never_asks(self, play, mocker, monkeypatch):
        _never_prompted(monkeypatch)
        _detect(mocker, MISSING_FZF_CADDY)
        runner = FakeRunner()
        with pytest.raises(PreconditionError):
            local.setup(interactive=True, json_output=True, runner=runner)
        assert runner.calls == []


class TestReportDocument:
    def test_to_dict_shape(self, brew, monkeypatch):
        _answer(monkeypatch, "y")
        stopped = P("container engine", True, "not_running", "stopped", "")

        def swap(rows):
            return [stopped if r.name == "container engine" else r for r in rows]

        report = local.offer_install(
            swap(MISSING_FZF_CADDY),
            verb="check",
            interactive=True,
            runner=FakeRunner(),
            recheck=lambda: swap(ALL_PRESENT),
        )
        doc = report.to_dict()
        assert doc["package_manager"] == "brew"
        assert doc["install"] == {
            "command": ["brew", "install", "fzf", "caddy"],
            "asked": True,
            "outcome": "installed",
            "exit_status": 0,
        }
        rows = {r["name"]: r for r in doc["prerequisites"]}
        assert rows["fzf"] == {
            "name": "fzf",
            "required": True,
            "status": "present",
            "detail": "/b/fzf",
            "action": "installed",
            "install_command": "brew install fzf",
            "advice": None,
        }
        assert rows["git"]["action"] == "none" and rows["git"]["install_command"] is None
        engine = rows["container engine"]
        assert engine["action"] == "advice" and engine["advice"] == "stopped"
        json.dumps(doc)  # serializable
