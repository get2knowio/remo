"""remo's Ansible stays off two things later ansible-core releases take away.

1. ``ansible.builtin.apt_repository`` is removed in ansible-core 2.25. The
   roles that add an apt repository use ``ansible.builtin.deb822_repository``
   and delete the one-line ``.list`` file the old module wrote, so a host that
   was configured before the move never reads the repository twice.
2. Top-level fact variables (``ansible_distribution``, ``ansible_os_family``,
   ...; ``INJECT_FACTS_AS_VARS``) stop being injected by default in
   ansible-core 2.24. Every fact is read as ``ansible_facts['...']``, and
   remo's ``ansible.cfg`` turns the injection off so a bare read fails today.

Both are plain text checks over every playbook, role, task file, vars file and
template remo ships (core and provider plugins), plus the Python that builds
extra-vars. A playbook that still used either would parse and syntax-check
cleanly on today's core and break only on a later one.
"""

from __future__ import annotations

import configparser
import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
ANSIBLE_DIR = REPO_ROOT / "ansible"
ANSIBLE_ROOTS = [ANSIBLE_DIR, *sorted(REPO_ROOT.glob("plugins/*/src/*/ansible"))]
PYTHON_ROOTS = [REPO_ROOT / "src" / "remo_cli", *sorted(REPO_ROOT.glob("plugins/*/src"))]

#: Facts Ansible's setup module gathers, by their injected top-level name
#: (without the ``ansible_`` prefix). Magic and connection variables that are
#: NOT facts -- ansible_host, ansible_user, ansible_port, ansible_connection,
#: ansible_python_interpreter, ansible_become*, ansible_check_mode, ... -- are
#: deliberately absent: they are unaffected by INJECT_FACTS_AS_VARS.
FACT_NAMES = (
    "all_ipv4_addresses",
    "all_ipv6_addresses",
    "apparmor",
    "architecture",
    "bios_vendor",
    "cmdline",
    "date_time",
    "default_ipv4",
    "default_ipv6",
    "devices",
    "distribution",
    "distribution_file_variety",
    "distribution_major_version",
    "distribution_release",
    "distribution_version",
    "dns",
    "domain",
    "effective_group_id",
    "effective_user_id",
    "env",
    "fips",
    "fqdn",
    "hostname",
    "hostnqn",
    "interfaces",
    "is_chroot",
    "kernel",
    "kernel_version",
    "lsb",
    "machine",
    "machine_id",
    "memfree_mb",
    "memory_mb",
    "memtotal_mb",
    "mounts",
    "nodename",
    "os_family",
    "pkg_mgr",
    "proc_cmdline",
    "processor",
    "processor_cores",
    "processor_count",
    "processor_nproc",
    "processor_threads_per_core",
    "processor_vcpus",
    "product_name",
    "python",
    "python_version",
    "real_group_id",
    "real_user_id",
    "selinux",
    "service_mgr",
    "swapfree_mb",
    "swaptotal_mb",
    "system",
    "system_vendor",
    "uptime_seconds",
    "user_dir",
    "user_gecos",
    "user_gid",
    "user_id",
    "user_shell",
    "user_uid",
    "userspace_architecture",
    "userspace_bits",
    "virtualization_role",
    "virtualization_type",
)
BARE_FACT = re.compile(r"\bansible_(?:" + "|".join(FACT_NAMES) + r")\b")
# A module key (`ansible.builtin.apt_repository:` / `apt_repository:`) or an
# `action:`/`local_action:` naming the module, on a line that is not a comment.
APT_REPOSITORY = re.compile(r"\b(?:ansible\.builtin\.)?apt_repository\b")
DEB822 = "ansible.builtin.deb822_repository"

#: Every role that adds an apt repository, with what its source must say. The
#: values are the old one-line sources, field for field.
REPOSITORIES = {
    "docker": {
        "name": "docker",
        # Docker's repository for the host's own distribution (#363).
        "uris": "https://download.docker.com/linux/{{ docker_distro }}",
        "suites": ["{{ docker_codename }}"],
        "components": ["stable"],
        "architectures": ["{{ docker_dpkg_arch.stdout }}"],
        "signed_by": "/etc/apt/keyrings/docker.asc",
    },
    "github_cli": {
        "name": "github-cli",
        "uris": "https://cli.github.com/packages",
        "suites": ["stable"],
        "components": ["main"],
        "architectures": ["{{ github_cli_dpkg_arch.stdout }}"],
        "signed_by": "/etc/apt/keyrings/githubcli-archive-keyring.gpg",
    },
    "nodejs": {
        "name": "nodesource",
        "uris": "https://deb.nodesource.com/node_{{ nodejs_version }}.x",
        "suites": ["nodistro"],
        "components": ["main"],
        "signed_by": "/etc/apt/keyrings/nodesource.asc",
    },
    "incus_bootstrap": {
        "name": "zabbly-incus-stable",
        "uris": "https://pkgs.zabbly.com/incus/stable",
        "suites": ["{{ ansible_facts['distribution_release'] }}"],
        "components": ["main"],
        "signed_by": "/etc/apt/keyrings/zabbly.asc",
    },
}


def _ansible_files() -> list[Path]:
    files: list[Path] = []
    for root in ANSIBLE_ROOTS:
        for pattern in ("*.yml", "*.yaml", "*.j2", "*.cfg"):
            files += [p for p in root.rglob(pattern) if "tests" not in p.parts]
    return sorted(set(files))


def _python_files() -> list[Path]:
    files: list[Path] = []
    for root in PYTHON_ROOTS:
        files += [p for p in root.rglob("*.py") if "tests" not in p.parts]
    return sorted(files)


def _bare_facts(text: str) -> list[str]:
    return [
        f"line {n}: {line.strip()}"
        for n, line in enumerate(text.splitlines(), 1)
        if BARE_FACT.search(line)
    ]


def _apt_repository_uses(text: str) -> list[str]:
    return [
        f"line {n}: {line.strip()}"
        for n, line in enumerate(text.splitlines(), 1)
        if not line.lstrip().startswith("#") and APT_REPOSITORY.search(line)
    ]


def _rel(path: Path) -> str:
    return str(path.relative_to(REPO_ROOT))


def _tasks(role: str) -> list[dict]:
    return yaml.safe_load((ANSIBLE_DIR / "roles" / role / "tasks" / "main.yml").read_text())


def _index(tasks: list[dict], predicate) -> list[int]:
    return [i for i, task in enumerate(tasks) if predicate(task)]


# ---------------------------------------------------------------------------
# The detectors themselves
# ---------------------------------------------------------------------------


def test_scan_covers_core_and_plugin_ansible_and_templates() -> None:
    files = [_rel(p) for p in _ansible_files()]
    assert any(f.startswith("plugins/hetzner/") for f in files), files
    assert any(f.startswith("plugins/ec2/") for f in files), files
    assert any(f.endswith(".j2") for f in files), files
    assert "ansible/ansible.cfg" in files
    assert any(_rel(p).startswith("src/remo_cli/") for p in _python_files())


@pytest.mark.parametrize(
    "line",
    [
        "when: ansible_os_family == 'Debian'",
        "msg: {{ ansible_distribution }} {{ ansible_distribution_version }}",
        "x: \"{{ '-orbstack-' in (ansible_kernel | default('')) }}\"",
        "arch: {{ hostvars[h].ansible_architecture }}",
        "- ansible_user_uid == 0",
        "since: {{ ansible_date_time.iso8601 }}",
    ],
)
def test_detector_flags_a_bare_fact(line: str) -> None:
    assert _bare_facts(line)


@pytest.mark.parametrize(
    "line",
    [
        "when: ansible_facts['os_family'] == 'Debian'",
        "arch: {{ ansible_facts.architecture }}",
        "ansible_host: 10.0.0.1",
        "ansible_user: remo",
        "ansible_port: 22",
        "ansible_python_interpreter: /usr/bin/python3",
        "ansible_ssh_private_key_file: ~/.ssh/id",
        "become: {{ ansible_become | default(false) }}",
        "when: not ansible_check_mode",
        "{{ ansible_playbook_python }}",
    ],
)
def test_detector_leaves_facts_dict_reads_and_magic_variables_alone(line: str) -> None:
    assert not _bare_facts(line)


def test_apt_repository_detector_flags_module_use_but_not_comments() -> None:
    assert _apt_repository_uses("  ansible.builtin.apt_repository:\n")
    assert _apt_repository_uses("- apt_repository:\n    repo: x\n")
    assert _apt_repository_uses("  action: apt_repository repo=x\n")
    assert not _apt_repository_uses("# apt_repository only added lines\n")
    assert not _apt_repository_uses("  ansible.builtin.deb822_repository:\n")


# ---------------------------------------------------------------------------
# The repository
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", _ansible_files(), ids=_rel)
def test_no_ansible_file_reads_an_injected_fact_variable(path: Path) -> None:
    found = _bare_facts(path.read_text())
    assert not found, (
        f"{_rel(path)} reads a top-level fact variable; ansible-core 2.24 stops "
        f"injecting those -- use ansible_facts['<name>'] instead: {found}"
    )


@pytest.mark.parametrize("path", _python_files(), ids=_rel)
def test_no_python_builds_or_reads_an_injected_fact_variable(path: Path) -> None:
    found = _bare_facts(path.read_text())
    assert not found, f"{_rel(path)} names a top-level fact variable: {found}"


@pytest.mark.parametrize("path", _ansible_files(), ids=_rel)
def test_no_ansible_file_uses_apt_repository(path: Path) -> None:
    found = _apt_repository_uses(path.read_text())
    assert not found, (
        f"{_rel(path)} uses apt_repository, removed in ansible-core 2.25 -- use {DEB822}: {found}"
    )


def test_ansible_cfg_turns_fact_injection_off() -> None:
    cfg = configparser.ConfigParser()
    cfg.read(ANSIBLE_DIR / "ansible.cfg")
    assert cfg.get("defaults", "inject_facts_as_vars", fallback="").strip().lower() == "false"


@pytest.mark.parametrize("role", sorted(REPOSITORIES))
def test_each_repository_is_a_deb822_source_with_the_same_fields(role: str) -> None:
    sources = [task[DEB822] for task in _tasks(role) if DEB822 in task]
    assert len(sources) == 1, f"{role}: expected exactly one deb822_repository task"
    source = sources[0]
    assert source.get("types") == ["deb"]
    assert source.get("state", "present") == "present"
    for key, expected in REPOSITORIES[role].items():
        assert source.get(key) == expected, f"{role}: {key} is {source.get(key)!r}"
    # A role that did not pin an architecture before must not start now.
    assert ("architectures" in source) == ("architectures" in REPOSITORIES[role])


@pytest.mark.parametrize("role", sorted(REPOSITORIES))
def test_each_role_removes_its_legacy_list_file_before_adding_the_source(role: str) -> None:
    tasks = _tasks(role)
    legacy = f"/etc/apt/sources.list.d/{REPOSITORIES[role]['name']}.list"
    removal = _index(
        tasks,
        lambda t: (
            (t.get("ansible.builtin.file") or {}).get("path") == legacy
            and (t.get("ansible.builtin.file") or {}).get("state") == "absent"
        ),
    )
    source = _index(tasks, lambda t: DEB822 in t)
    assert removal, f"{role}: no task deletes {legacy}, the file apt_repository wrote"
    assert source and removal[0] < source[0], (
        f"{role}: {legacy} must go before the deb822 source lands"
    )
    # Same guard as the source itself, so it runs exactly where the source does.
    assert tasks[removal[0]].get("when") == tasks[source[0]].get("when")


@pytest.mark.parametrize("role", sorted(REPOSITORIES))
def test_each_role_installs_python3_debian_before_deb822_repository(role: str) -> None:
    tasks = _tasks(role)
    installs = _index(
        tasks, lambda t: "python3-debian" in str((t.get("ansible.builtin.apt") or {}).get("name"))
    )
    source = _index(tasks, lambda t: DEB822 in t)
    assert installs and source and installs[0] < source[0], (
        f"{role}: deb822_repository needs python3-debian on the host, installed first"
    )


@pytest.mark.parametrize("role", sorted(REPOSITORIES))
def test_each_role_refreshes_the_apt_cache_after_adding_the_source(role: str) -> None:
    # apt_repository refreshed the cache itself whenever it changed a source;
    # deb822_repository never does, so a later apt task must.
    tasks = _tasks(role)
    source = _index(tasks, lambda t: DEB822 in t)
    assert source, f"{role}: no deb822_repository task"
    assert any(
        (t.get("ansible.builtin.apt") or {}).get("update_cache") is True
        for t in tasks[source[0] + 1 :]
    ), f"{role}: no apt task refreshes the cache after the new source is written"
