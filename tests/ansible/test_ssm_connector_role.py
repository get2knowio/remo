"""Structural tests for the `ssm_connector` role and its two playbooks
(specs/025-ssm-connector, contracts/ansible-role.md). Same style as
`tests/ansible/test_remo_host_idempotency.py`: PyYAML parsing plus an
optional, gated live syntax-check — no live host is contacted here.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
ANSIBLE_DIR = REPO_ROOT / "ansible"
ROLE_DIR = ANSIBLE_DIR / "roles" / "ssm_connector"
TASKS_FILE = ROLE_DIR / "tasks" / "main.yml"
DEFAULTS_FILE = ROLE_DIR / "defaults" / "main.yml"
HANDLERS_FILE = ROLE_DIR / "handlers" / "main.yml"
ENROLL_PLAYBOOK = ANSIBLE_DIR / "ssm_connector_enroll.yml"
UNENROLL_PLAYBOOK = ANSIBLE_DIR / "ssm_connector_unenroll.yml"


def _load_tasks(path: Path) -> list[dict[str, Any]]:
    data = yaml.safe_load(path.read_text())
    assert isinstance(data, list)
    return data


def _load_playbook(path: Path) -> list[dict[str, Any]]:
    data = yaml.safe_load(path.read_text())
    assert isinstance(data, list)
    return data


def _module_key(task: dict[str, Any]) -> str | None:
    reserved = {
        "name", "when", "register", "vars", "tags", "become", "loop",
        "loop_control", "with_items", "notify", "failed_when", "changed_when",
        "no_log", "environment", "args",
    }
    module_keys = [k for k in task if k not in reserved]
    if len(module_keys) != 1:
        return None
    return module_keys[0]


# ---------------------------------------------------------------------------
# Role tasks: structural gates
# ---------------------------------------------------------------------------


def test_role_tasks_file_is_flat_list() -> None:
    tasks = _load_tasks(TASKS_FILE)
    assert len(tasks) > 10


def test_every_task_referencing_activation_code_has_no_log() -> None:
    tasks = _load_tasks(TASKS_FILE)
    for task in tasks:
        text = yaml.dump(task)
        if "ssm_activation_code" in text:
            assert task.get("no_log") is True, (
                f"task {task.get('name')!r} references ssm_activation_code without "
                "no_log: true"
            )


def test_register_task_uses_command_with_creates_and_guarded_when() -> None:
    tasks = _load_tasks(TASKS_FILE)
    register_tasks = [
        t for t in tasks if isinstance(t.get("name"), str) and t["name"].startswith("Register the connector")
    ]
    assert len(register_tasks) == 1
    task = register_tasks[0]
    assert _module_key(task) == "ansible.builtin.command"
    assert "creates" in task["ansible.builtin.command"]
    assert "when" in task
    assert "default(false)" in task["when"]
    assert task.get("no_log") is True


def test_ssm_agent_install_uses_apt_deb() -> None:
    tasks = _load_tasks(TASKS_FILE)
    install_tasks = [
        t for t in tasks if isinstance(t.get("name"), str) and "Install SSM Agent" in t["name"]
    ]
    assert len(install_tasks) == 1
    task = install_tasks[0]
    assert _module_key(task) == "ansible.builtin.apt"
    assert "deb" in task["ansible.builtin.apt"]


def test_run_as_user_task_has_no_sudoers_side_effect() -> None:
    tasks = _load_tasks(TASKS_FILE)
    user_tasks = [
        t for t in tasks if isinstance(t.get("name"), str) and "run-as user" in t["name"]
    ]
    assert len(user_tasks) == 1
    task = user_tasks[0]
    assert _module_key(task) == "ansible.builtin.user"
    full_text = yaml.dump(task)
    assert "sudoers" not in full_text
    assert "NOPASSWD" not in full_text


def test_identity_uses_openssh_keypair_module() -> None:
    tasks = _load_tasks(TASKS_FILE)
    keypair_tasks = [t for t in tasks if _module_key(t) == "community.crypto.openssh_keypair"]
    assert len(keypair_tasks) == 1
    assert keypair_tasks[0]["community.crypto.openssh_keypair"]["type"] == "ed25519"


def test_registry_and_exposure_writes_use_copy_content() -> None:
    tasks = _load_tasks(TASKS_FILE)
    write_tasks = [
        t
        for t in tasks
        if isinstance(t.get("name"), str)
        and t["name"] in {"Write the connector's private registry.json", "Write the connector's exposure.json"}
    ]
    assert len(write_tasks) == 2
    for task in write_tasks:
        assert _module_key(task) == "ansible.builtin.copy"
        assert "content" in task["ansible.builtin.copy"]
        assert task["ansible.builtin.copy"].get("mode") == "0600"


def test_state_dir_and_ssh_dir_are_0700() -> None:
    tasks = _load_tasks(TASKS_FILE)
    dir_tasks = [
        t
        for t in tasks
        if _module_key(t) == "ansible.builtin.file"
        and t.get("ansible.builtin.file", {}).get("state") == "directory"
        and "connector_state_dir" in str(t.get("ansible.builtin.file", {}).get("path", ""))
    ]
    assert len(dir_tasks) >= 2
    for task in dir_tasks:
        assert task["ansible.builtin.file"].get("mode") == "0700"


def test_no_registered_variable_used_without_default_filter() -> None:
    """Every `.rc`/`.stdout`/`.stat.exists` access on a registered var in a
    `when:`/`that:`/Jinja template MUST go through `| default(`."""
    tasks = _load_tasks(TASKS_FILE)
    registered_names = {t["register"] for t in tasks if "register" in t}
    unsafe_pattern = re.compile(
        r"\b(" + "|".join(re.escape(n) for n in registered_names) + r")\.(rc|stdout|stat\.exists)\b(?!\s*\|\s*default)"
    )
    text = TASKS_FILE.read_text()
    for match in unsafe_pattern.finditer(text):
        # Find the containing line to give a useful assertion message.
        line_start = text.rfind("\n", 0, match.start()) + 1
        line_end = text.find("\n", match.end())
        line = text[line_start:line_end]
        assert "default(" in line, f"unsafe registered-variable access: {line.strip()!r}"


def test_apt_install_task_does_not_use_shell_or_command() -> None:
    tasks = _load_tasks(TASKS_FILE)
    base_packages_task = next(
        t for t in tasks if isinstance(t.get("name"), str) and "Install base packages" in t["name"]
    )
    assert _module_key(base_packages_task) == "ansible.builtin.apt"


# ---------------------------------------------------------------------------
# defaults/main.yml and handlers/main.yml
# ---------------------------------------------------------------------------


def test_defaults_declare_the_contract_variables() -> None:
    defaults = yaml.safe_load(DEFAULTS_FILE.read_text())
    for key in (
        "connector_run_as_user",
        "connector_state_dir",
        "connector_install_dir",
        "remo_version",
        "remo_source",
        "ssm_region",
        "ssm_agent_deb_url",
        "connector_exposures",
        "connector_registry_json",
        "connector_exposed_hosts",
    ):
        assert key in defaults, f"defaults/main.yml is missing {key!r}"
    assert defaults["connector_run_as_user"] == "remo-connector"
    assert defaults["connector_state_dir"] == "/var/lib/remo-connector"
    assert defaults["connector_install_dir"] == "/opt/remo-connector"


def test_handler_restarts_amazon_ssm_agent() -> None:
    handlers = yaml.safe_load(HANDLERS_FILE.read_text())
    assert len(handlers) == 1
    assert handlers[0]["name"] == "Restart amazon-ssm-agent"
    assert _module_key(handlers[0]) == "ansible.builtin.systemd"


def test_agent_install_task_notifies_the_restart_handler() -> None:
    tasks = _load_tasks(TASKS_FILE)
    install_task = next(
        t for t in tasks if isinstance(t.get("name"), str) and "Install SSM Agent" in t["name"]
    )
    assert install_task.get("notify") == "Restart amazon-ssm-agent"


# ---------------------------------------------------------------------------
# Playbooks
# ---------------------------------------------------------------------------


def test_enroll_reads_host_keys_before_connector_provisioning() -> None:
    plays = _load_playbook(ENROLL_PLAYBOOK)
    assert len(plays) == 4
    assert plays[1]["hosts"] == "remo_exposed_hosts_group"
    assert plays[1]["become"] is False
    assert plays[1]["any_errors_fatal"] is True
    assert plays[1]["tasks"][0]["register"] == "remo_connector_verified_host_key"
    assert plays[2]["hosts"] == "remo_connector_group"
    assert plays[2]["any_errors_fatal"] is True


def test_enroll_playbook_authorizes_without_become() -> None:
    plays = _load_playbook(ENROLL_PLAYBOOK)
    assert plays[-1].get("become") is False


def test_enroll_playbook_activation_code_assert_has_no_log() -> None:
    plays = _load_playbook(ENROLL_PLAYBOOK)
    play1_tasks = plays[0]["tasks"]
    code_asserts = [
        t
        for t in play1_tasks
        if _module_key(t) == "ansible.builtin.assert"
        and "ssm_activation_code" in yaml.dump(t)
    ]
    assert len(code_asserts) == 1
    assert code_asserts[0].get("no_log") is True


def test_enroll_playbook_does_not_require_a_code_up_front() -> None:
    """Spec 037 FR-025: a registered connector re-runs without a code, so
    play 1 must not assert one; the role decides once it can see the host."""
    plays = _load_playbook(ENROLL_PLAYBOOK)
    for task in plays[0]["tasks"]:
        if _module_key(task) == "ansible.builtin.assert":
            that = yaml.dump(task["ansible.builtin.assert"].get("that", []))
            assert "ssm_activation_code" not in that


def _named(tasks: list[dict[str, Any]], prefix: str) -> int:
    matches = [
        i for i, t in enumerate(tasks) if isinstance(t.get("name"), str) and t["name"].startswith(prefix)
    ]
    assert len(matches) == 1, f"expected one task named {prefix!r}"
    return matches[0]


def test_role_requires_the_code_only_when_unregistered() -> None:
    tasks = _load_tasks(TASKS_FILE)
    first_assert = tasks[0]
    assert "ssm_activation_code" not in yaml.dump(first_assert["ansible.builtin.assert"]["that"])

    probe = _named(tasks, "Probe for an existing SSM registration")
    require = _named(tasks, "Require an activation code")
    register = _named(tasks, "Register the connector")
    install = _named(tasks, "Install base packages")
    assert probe < require < install < register, "fail fast, before installing anything"

    task = tasks[require]
    assert _module_key(task) == "ansible.builtin.fail"
    assert task.get("no_log") is True
    when = yaml.dump(task["when"])
    assert "ssm_registration_probe.stat.exists | default(false)" in when
    assert "ssm_activation_code | default('')" in when
    assert "single-use" in task["ansible.builtin.fail"]["msg"]


def test_candidate_without_the_policy_gets_an_actionable_failure() -> None:
    tasks = _load_tasks(ROLE_DIR / "tasks" / "install_remo.yml")
    block = next(t for t in tasks if "block" in t)["block"]
    check = _named(block, "Check the candidate policy")
    refuse = _named(block, "Refuse a candidate that does not implement")
    install = _named(block, "Install the validated CLI")
    assert check < refuse < install
    assert block[check]["failed_when"] is False
    task = block[refuse]
    assert _module_key(task) == "ansible.builtin.fail"
    msg = task["ansible.builtin.fail"]["msg"]
    assert "host-key policy" in msg and "--remo-source" in msg and "--remo-version" in msg
    assert "ssm_candidate_policy.rc | default(1)" in task["when"]


def test_unenroll_removes_the_registration_file() -> None:
    """Spec 037 FR-027: after unenroll the next enroll must see an
    unregistered node and ask for a fresh activation code."""
    plays = _load_playbook(UNENROLL_PLAYBOOK)
    connector_play = next(p for p in plays if "remo_connector_group" in str(p.get("hosts", "")))
    tasks = connector_play["tasks"]
    clear = next(i for i, t in enumerate(tasks) if "-register -clear" in yaml.dump(t))
    removals = [
        i
        for i, t in enumerate(tasks)
        if _module_key(t) == "ansible.builtin.file"
        and t["ansible.builtin.file"].get("path") == "/var/lib/amazon/ssm/registration"
        and t["ansible.builtin.file"].get("state") == "absent"
    ]
    assert len(removals) == 1 and removals[0] > clear


def test_enroll_playbook_uses_authorized_key() -> None:
    plays = _load_playbook(ENROLL_PLAYBOOK)
    modules = {_module_key(t) for t in plays[-1]["tasks"]}
    assert "ansible.posix.authorized_key" in modules


def test_unenroll_playbook_guards_register_clear_on_registration_stat() -> None:
    plays = _load_playbook(UNENROLL_PLAYBOOK)
    connector_play = next(p for p in plays if "remo_connector_group" in str(p.get("hosts", "")))
    tasks = connector_play["tasks"]
    clear_tasks = [
        t for t in tasks if "amazon-ssm-agent -register -clear" in yaml.dump(t)
    ]
    assert len(clear_tasks) == 1
    task = clear_tasks[0]
    assert "when" in task
    assert "default(false)" in task["when"]


def test_unenroll_playbook_purge_is_guarded() -> None:
    plays = _load_playbook(UNENROLL_PLAYBOOK)
    connector_play = next(p for p in plays if "remo_connector_group" in str(p.get("hosts", "")))
    purge_tasks = [
        t
        for t in connector_play["tasks"]
        if "when" in t and "connector_purge" in str(t["when"])
    ]
    assert len(purge_tasks) >= 3
    for task in purge_tasks:
        assert "default(false)" in task["when"]


# ---------------------------------------------------------------------------
# Optional live syntax-check, gated on ansible-playbook being installed.
# ---------------------------------------------------------------------------

ANSIBLE_PLAYBOOK = shutil.which("ansible-playbook")
ANSIBLE_GALAXY = shutil.which("ansible-galaxy")

#: Collections the enroll playbook resolves at syntax-check time (the role's
#: ``community.crypto.openssh_keypair`` and play 3's
#: ``ansible.posix.authorized_key``). ``--syntax-check`` resolves every module
#: name, so without them it fails with "couldn't resolve module/action" rather
#: than proving anything about the YAML. CI does not install Galaxy
#: collections (``core/ansible_runner._ensure_collections`` does that lazily on
#: a workstation), so the check is skipped — not failed — when they are absent,
#: exactly like the ``user_setup`` syntax check in test_remo_host_idempotency.
REQUIRED_COLLECTIONS = ("community.crypto", "ansible.posix")


def _missing_collections() -> list[str]:
    if ANSIBLE_GALAXY is None:
        return list(REQUIRED_COLLECTIONS)
    result = subprocess.run(
        [ANSIBLE_GALAXY, "collection", "list"],
        capture_output=True,
        text=True,
    )
    installed = result.stdout if result.returncode == 0 else ""
    return [c for c in REQUIRED_COLLECTIONS if c not in installed]


@pytest.mark.skipif(ANSIBLE_PLAYBOOK is None, reason="ansible-playbook not available in this sandbox")
def test_enroll_playbook_syntax_check() -> None:
    missing = _missing_collections()
    if missing:
        pytest.skip(
            "Galaxy collections not installed in this environment: "
            + ", ".join(missing)
            + " (run: ansible-galaxy collection install -r ansible/requirements.yml)"
        )
    result = subprocess.run(
        [
            ANSIBLE_PLAYBOOK,
            "--syntax-check",
            "ssm_connector_enroll.yml",
            "-e", "connector_name=x",
            "-e", "ssm_activation_id=x",
            "-e", "ssm_region=eu-central-1",
            "-e", "ssm_activation_code=x",
            "-e", "remo_ssh_host=h",
            "-e", "remo_ssh_user=u",
            "-e", "remo_ssh_port=22",
        ],
        capture_output=True,
        text=True,
        cwd=ANSIBLE_DIR,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(ANSIBLE_PLAYBOOK is None, reason="ansible-playbook not available in this sandbox")
def test_unenroll_playbook_syntax_check() -> None:
    result = subprocess.run(
        [
            ANSIBLE_PLAYBOOK,
            "--syntax-check",
            "ssm_connector_unenroll.yml",
            "-e", "remo_ssh_host=h",
            "-e", "remo_ssh_user=u",
            "-e", "remo_ssh_port=22",
        ],
        capture_output=True,
        text=True,
        cwd=ANSIBLE_DIR,
    )
    assert result.returncode == 0, result.stderr


# ---------------------------------------------------------------------------
# Regression gates from the 025 review pass
# ---------------------------------------------------------------------------

SCAN_TASKS_FILE = ROLE_DIR / "tasks" / "scan_and_trust_host_key.yml"


@pytest.mark.parametrize("path", [ENROLL_PLAYBOOK, UNENROLL_PLAYBOOK])
def test_no_play_var_templates_itself(path: Path) -> None:
    """`x: "{{ x | default(..) }}"` as a play var is an Ansible recursive-loop
    error whenever `x` is not passed as an extra-var."""
    for play in _load_playbook(path):
        for key, value in (play.get("vars") or {}).items():
            assert not re.search(r"\{\{\s*" + re.escape(key) + r"\b", str(value)), (
                f"play var {key!r} in {path.name} references itself: {value!r}"
            )


def test_host_key_lookup_uses_bracketed_port_form() -> None:
    text = SCAN_TASKS_FILE.read_text()
    tasks = _load_tasks(SCAN_TASKS_FILE)
    lookup = next(t for t in tasks if "ssh-keygen" in yaml.dump(t))
    argv = lookup["ansible.builtin.command"]["argv"]
    assert argv[:3] == ["ssh-keygen", "-F", "{{ ssm_known_hosts_key }}"]
    assert "'[' ~ exposed_host.address ~ ']:'" in text
    assert "== 22" in text


def test_connector_checks_the_authenticated_key_before_recording() -> None:
    tasks = _load_tasks(SCAN_TASKS_FILE)
    verified = next(t for t in tasks if _module_key(t) == "ansible.builtin.assert")
    assert "ssm_verified_key_line in ssm_scanned_key_lines" in verified["ansible.builtin.assert"]["that"]
    write = next(t for t in tasks if _module_key(t) == "ansible.builtin.blockinfile")
    assert tasks.index(verified) < tasks.index(write)
    assert "ssm_verified_key" in write["ansible.builtin.blockinfile"]["block"]
    assert "ssm_scanned_key_lines" not in write["ansible.builtin.blockinfile"]["block"]
    assert "ssh-ed25519" in write["when"]


def test_host_key_change_check_is_per_line_not_substring() -> None:
    """`ssh-keygen -F` interleaves '# Host … found' headers, so a multi-line
    keyscan block is never a substring of its output — the check must
    compare individual key lines (else every re-enrollment 'changes')."""
    tasks = _load_tasks(SCAN_TASKS_FILE)
    change = next(t for t in tasks if "has changed" in str(t.get("name", "")))
    assert "not in (ssm_known_hosts_lookup.stdout" not in str(change["when"])
    assert "ssm_verified_key.split()[1]" in str(change["when"])


def test_scan_tasks_registered_access_uses_default() -> None:
    tasks = _load_tasks(SCAN_TASKS_FILE)
    registered = {t["register"] for t in tasks if "register" in t}
    pattern = re.compile(
        r"\b(" + "|".join(re.escape(n) for n in registered) + r")\.(rc|stdout|stdout_lines)\b"
    )
    for line in SCAN_TASKS_FILE.read_text().splitlines():
        if pattern.search(line) and not line.lstrip().startswith("#"):
            assert "default(" in line, f"unsafe registered-variable access: {line.strip()!r}"


def test_connector_state_write_preserves_enrolled_at() -> None:
    tasks = _load_tasks(TASKS_FILE)
    write = next(t for t in tasks if t.get("name") == "Write the connector's state record (connector.json)")
    content = write["ansible.builtin.copy"]["content"]
    assert "ansible_date_time" not in content, "a fresh timestamp makes every re-run 'changed'"
    assert "ssm_enrolled_at" in content
