"""providers/local_packages.py — the catalog, the package manager and the command (spec 043)."""

from __future__ import annotations

import subprocess

import pytest

from remo_cli.providers import local_packages as packages

UBUNTU_24 = {"ID": "ubuntu", "ID_LIKE": "debian", "VERSION_ID": "24.04"}
UBUNTU_22 = {"ID": "ubuntu", "ID_LIKE": "debian", "VERSION_ID": "22.04"}
DEBIAN_12 = {"ID": "debian", "VERSION_ID": "12", "VERSION_CODENAME": "bookworm"}
DEBIAN_13 = {"ID": "debian", "VERSION_ID": "13", "VERSION_CODENAME": "trixie"}
MINT_JAMMY = {"ID": "linuxmint", "ID_LIKE": "ubuntu debian", "VERSION_ID": "21.3",
              "UBUNTU_CODENAME": "jammy"}
FEDORA = {"ID": "fedora", "VERSION_ID": "41"}
ARCH = {"ID": "arch"}
ENDEAVOUR = {"ID": "endeavouros", "ID_LIKE": "arch"}


def _which(*present: str):
    return lambda name: f"/usr/bin/{name}" if name in present else None


class TestDetectManager:
    @pytest.mark.parametrize(
        ("system", "os_release", "on_path", "expected"),
        [
            ("Darwin", {}, ("brew",), "brew"),
            ("Darwin", {}, (), None),  # Homebrew itself is never installed by remo
            ("Linux", UBUNTU_24, ("brew", "apt"), "brew"),  # Homebrew wins when present
            ("Linux", UBUNTU_24, ("apt",), "apt"),
            ("Linux", UBUNTU_24, (), None),  # apt not on PATH (a minimal container)
            ("Linux", FEDORA, ("dnf",), "dnf"),
            ("Linux", ENDEAVOUR, ("pacman",), "pacman"),
            ("Linux", {"ID": "nixos"}, ("nix",), None),
            ("Linux", {}, ("apt",), None),  # unknown distribution
            ("Windows", {}, ("brew",), None),  # native Windows: advice only
        ],
    )
    def test_one_manager_per_machine(self, system, os_release, on_path, expected):
        assert packages.detect_manager(system, os_release, which=_which(*on_path)) == expected

    def test_hint_manager_falls_back_to_the_platforms_own(self):
        assert packages.hint_manager("Darwin", {}, None) == "brew"
        assert packages.hint_manager("Linux", DEBIAN_12, None) == "apt"
        assert packages.hint_manager("Linux", {}, None) is None
        assert packages.hint_manager("Linux", DEBIAN_12, "brew") == "brew"

    def test_parse_os_release(self):
        text = 'NAME="Ubuntu"\nID=ubuntu\nID_LIKE=debian\nVERSION_ID="22.04"\n# comment\n'
        assert packages.parse_os_release(text)["VERSION_ID"] == "22.04"
        assert packages.linux_family(packages.parse_os_release(text)) == "apt"


class TestInstallArgv:
    @pytest.mark.parametrize(
        ("manager", "assume_yes", "root", "expected"),
        [
            ("brew", False, False, ["brew", "install", "caddy", "fzf"]),
            ("brew", True, False, ["brew", "install", "caddy", "fzf"]),
            ("apt", False, False, ["sudo", "apt", "install", "caddy", "fzf"]),
            ("apt", True, False, ["sudo", "apt", "install", "-y", "caddy", "fzf"]),
            ("apt", True, True, ["apt", "install", "-y", "caddy", "fzf"]),
            ("dnf", False, False, ["sudo", "dnf", "install", "caddy", "fzf"]),
            ("dnf", True, False, ["sudo", "dnf", "install", "-y", "caddy", "fzf"]),
            ("pacman", False, False, ["sudo", "pacman", "-S", "caddy", "fzf"]),
            ("pacman", True, False, ["sudo", "pacman", "-S", "--noconfirm", "caddy", "fzf"]),
            ("pacman", False, True, ["pacman", "-S", "caddy", "fzf"]),
        ],
    )
    def test_documented_command(self, manager, assume_yes, root, expected):
        argv = packages.install_argv(manager, ["caddy", "fzf"], assume_yes=assume_yes, root=root)
        assert argv == expected

    def test_duplicates_are_dropped_in_order(self):
        assert packages.install_argv("brew", ["fzf", "git", "fzf"]) == ["brew", "install", "fzf", "git"]

    @pytest.mark.parametrize("bad", ["-y", "--option", "fzf; rm -rf ~", "a b", "$(x)", "", "FZF"])
    def test_anything_but_a_plain_package_name_is_refused(self, bad):
        with pytest.raises(ValueError):
            packages.install_argv("apt", [bad])

    def test_every_catalog_package_is_a_plain_name(self):
        for item in packages.CATALOG:
            for manager, package in item.packages.items():
                assert manager in packages.MANAGERS
                assert packages.PACKAGE_NAME.match(package), (item.key, package)

    def test_display_quotes_like_a_shell(self):
        assert packages.display(["brew", "install", "fzf"]) == "brew install fzf"


class TestPackageFor:
    def test_the_container_engine_is_never_offered(self):
        for manager in packages.MANAGERS:
            assert packages.package_for("engine", manager, UBUNTU_24) is None

    def test_devcontainer_runtime_is_never_offered(self):
        # deacon has no Homebrew formula yet (unpublished tap), so offering
        # `brew install deacon` would fail the whole batch.
        assert packages.package_for("devcontainer", "brew", {}) is None
        for manager in ("apt", "dnf", "pacman"):
            assert packages.package_for("devcontainer", manager, FEDORA) is None

    def test_caddy_is_advice_through_apt(self):
        assert packages.package_for("caddy", "apt", UBUNTU_24) is None
        assert packages.package_for("caddy", "brew", {}) == "caddy"
        assert packages.package_for("caddy", "dnf", FEDORA) == "caddy"
        assert packages.package_for("caddy", "pacman", ARCH) == "caddy"

    @pytest.mark.parametrize(
        ("os_release", "offered"),
        [(DEBIAN_12, False), (UBUNTU_22, False), (MINT_JAMMY, False), (DEBIAN_13, True),
         (UBUNTU_24, True), ({"ID": "debian"}, True),
         # A derivative of Ubuntu 23.10 (tmux 3.3a) and of Debian 11.
         ({"ID": "pop", "ID_LIKE": "ubuntu debian", "UBUNTU_CODENAME": "mantic"}, False),
         ({"ID": "raspbian", "ID_LIKE": "debian", "VERSION_CODENAME": "bullseye"}, False)],
    )
    def test_tmux_through_apt_only_where_the_package_is_new_enough(self, os_release, offered):
        assert (packages.package_for("tmux", "apt", os_release) == "tmux") is offered
        assert packages.apt_tmux_too_old(os_release) is not offered

    def test_tmux_old_release_rule_does_not_touch_homebrew(self):
        assert packages.package_for("tmux", "brew", UBUNTU_22) == "tmux"

    def test_gh_is_github_cli_on_arch(self):
        assert packages.package_for("gh", "pacman", ARCH) == "github-cli"

    def test_no_manager_no_package(self):
        assert packages.package_for("fzf", None, {}) is None


class TestHintFor:
    def test_offered_package_is_the_single_command(self):
        assert packages.hint_for("fzf", "Darwin", {}, "brew") == "brew install fzf"
        assert packages.hint_for("gh", "Linux", ARCH, "pacman") == "sudo pacman -S github-cli"

    def test_advice_where_not_offered(self):
        assert "official Caddy packages" in packages.hint_for("caddy", "Linux", UBUNTU_24, "apt")
        assert packages.TMUX_URL in packages.hint_for("tmux", "Linux", DEBIAN_12, "apt")
        assert "npm install -g @devcontainers/cli" in packages.hint_for(
            "devcontainer", "Linux", FEDORA, "dnf"
        )

    def test_no_manager_is_the_url(self):
        assert packages.hint_for("git", "Linux", {"ID": "nixos"}, None) == "https://git-scm.com/downloads"

    def test_engine_advice_follows_the_os(self):
        assert "OrbStack" in packages.hint_for("engine", "Darwin", {}, "brew")
        assert "Docker Engine" in packages.hint_for("engine", "Linux", UBUNTU_24, "brew")


class TestRunInstall:
    def test_argument_list_no_shell_foreground(self, mocker):
        run = mocker.patch.object(
            packages.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)
        )
        assert packages.run_install(["brew", "install", "fzf"]) == 0
        args, kwargs = run.call_args
        assert args == (["brew", "install", "fzf"],)
        assert kwargs.get("shell") in (None, False)
        assert kwargs["stdout"] is None
        # Nothing is captured or fed: the terminal (and any sudo prompt) is the person's.
        for key in ("input", "stdin", "stderr", "env", "capture_output"):
            assert key not in kwargs

    def test_stdout_to_stderr_for_json(self, mocker):
        run = mocker.patch.object(
            packages.subprocess, "run", return_value=subprocess.CompletedProcess([], 3)
        )
        assert packages.run_install(["brew", "install", "fzf"], stdout_to_stderr=True) == 3
        assert run.call_args.kwargs["stdout"] == 2

    @pytest.mark.parametrize(("exc", "status"), [(FileNotFoundError, 127), (PermissionError, 126)])
    def test_program_problems_become_statuses(self, mocker, exc, status):
        mocker.patch.object(packages.subprocess, "run", side_effect=exc("brew"))
        assert packages.run_install(["brew", "install", "fzf"]) == status


def test_is_root_without_geteuid(monkeypatch):
    monkeypatch.delattr(packages.os, "geteuid", raising=False)
    assert packages.is_root() is False


class TestInterrupt:
    def test_ctrl_c_waits_for_the_package_manager_then_raises(self, mocker):
        import signal

        before = signal.getsignal(signal.SIGINT)
        seen: dict[str, object] = {}

        def fake_run(argv, **kwargs):  # noqa: ANN001
            handler = signal.getsignal(signal.SIGINT)
            # Not SIG_IGN: an ignored SIGINT would be inherited by the child.
            seen["ignored"] = handler is signal.SIG_IGN
            handler(signal.SIGINT, None)  # the person pressed Ctrl-C
            return subprocess.CompletedProcess(argv, -signal.SIGINT)

        mocker.patch.object(packages.subprocess, "run", side_effect=fake_run)
        with pytest.raises(KeyboardInterrupt):
            packages.run_install(["sudo", "apt", "install", "fzf"])
        assert seen["ignored"] is False
        assert signal.getsignal(signal.SIGINT) is before  # restored

    def test_handler_restored_after_a_normal_run(self, mocker):
        import signal

        before = signal.getsignal(signal.SIGINT)
        mocker.patch.object(
            packages.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)
        )
        assert packages.run_install(["brew", "install", "fzf"]) == 0
        assert signal.getsignal(signal.SIGINT) is before
