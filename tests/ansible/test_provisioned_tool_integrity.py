"""Check the release pins and their fail-closed placement in provisioning roles."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROLES = Path(__file__).resolve().parents[2] / "ansible/roles"


def _role(name: str) -> tuple[dict, list[dict]]:
    root = ROLES / name
    return (
        yaml.safe_load((root / "defaults/main.yml").read_text()),
        yaml.safe_load((root / "tasks/main.yml").read_text()),
    )


def test_deacon_requires_a_pinned_version_and_architecture() -> None:
    defaults, tasks = _role("deacon")
    assert defaults["deacon_version"] == "0.5.0"
    hashes = defaults["deacon_sha256"][defaults["deacon_version"]]
    assert set(hashes) == {"x86_64", "aarch64"}
    assert all(re.fullmatch(r"[0-9a-f]{64}", value) for value in hashes.values())

    binary = next(task for task in tasks if task["name"] == "Install deacon from binary release")
    block = binary["block"]
    assertion = next(i for i, task in enumerate(block) if "ansible.builtin.assert" in task)
    download = next(i for i, task in enumerate(block) if "ansible.builtin.get_url" in task)
    extract = next(i for i, task in enumerate(block) if "ansible.builtin.unarchive" in task)
    copy = next(i for i, task in enumerate(block) if "ansible.builtin.copy" in task)
    assert assertion < download < extract < copy
    assert "deacon_arch in" in " ".join(block[assertion]["ansible.builtin.assert"]["that"])
    assert block[download]["ansible.builtin.get_url"]["checksum"] == (
        "sha256:{{ deacon_release_checksums[deacon_arch] }}"
    )
    assert any(task["ansible.builtin.file"]["state"] == "absent" for task in binary["always"])


def test_reference_cli_downloads_one_verified_package_and_installs_it_offline() -> None:
    defaults, tasks = _role("devcontainers")
    version = defaults["devcontainers_cli_version"]
    assert version == "0.92.0"
    assert re.fullmatch(r"[0-9a-f]{128}", defaults["devcontainers_cli_sha512"][version])
    update = next(task for task in tasks if task["name"] == "Install pinned Dev Containers CLI")
    block = update["block"]
    download = next(i for i, task in enumerate(block) if "ansible.builtin.get_url" in task)
    node_check = next(i for i, task in enumerate(block) if task["name"] == "Check that Node.js can run the pinned Dev Containers CLI")
    install = next(i for i, task in enumerate(block) if task["name"] == "Install the verified Dev Containers CLI package offline")
    assert defaults["devcontainers_cli_min_node_version"] == "22.12.0"
    assert node_check < download < install
    assert block[download]["ansible.builtin.get_url"]["checksum"] == (
        "sha512:{{ devcontainers_cli_sha512[devcontainers_cli_version] }}"
    )
    argv = block[install]["ansible.builtin.command"]["argv"]
    assert argv[:2] == ["npm", "install"]
    assert set(argv[2:-1]) == {"--global", "--ignore-scripts", "--offline"}
    assert argv[-1].endswith("/devcontainers-cli.tgz")
    assert any(task["ansible.builtin.file"]["state"] == "absent" for task in update["always"])


def test_tasks_that_run_on_a_local_machine_never_use_unarchive() -> None:
    """ansible.builtin.unarchive needs GNU tar; a Mac has only BSD tar.

    The tmux and ide roles run on the user's own machine during
    `remo local setup`, so they unpack with a plain `tar` command instead.
    (The deacon role runs only on remote Linux hosts.)
    """

    def modules(tasks: list[dict]) -> set[str]:
        found: set[str] = set()
        for task in tasks or []:
            found |= {key for key in task if key.startswith(("ansible.", "unarchive"))}
            for nested in ("block", "rescue", "always"):
                found |= modules(task.get(nested, []))
        return found

    for role in ("tmux", "ide"):
        for path in sorted((ROLES / role / "tasks").glob("*.yml")):
            used = modules(yaml.safe_load(path.read_text()))
            assert not used & {"ansible.builtin.unarchive", "unarchive"}, path
