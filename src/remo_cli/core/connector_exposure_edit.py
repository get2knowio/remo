"""Add or remove ONE host/project pair in a connector's ``exposure.json``
(issue #210: ``remo connector expose`` / ``remo connector unexpose``).

This file is a script that runs ON the connector, not a module the CLI
imports. ``providers/connector.py`` reads its text and pipes it over SSH to
``sudo -n python3 -I - OP STATE_DIR HOST PROJECT`` (``OP`` is ``expose`` or
``unexpose``). It is therefore standalone: standard library only, Python 3.9
or newer (the connector's system ``python3``, which enrollment's automation
already needs), and no ``remo_cli`` import. Tests run it locally against a
temporary state directory.

What it guarantees (spec 025 data-model E2, issue #210):

- It edits only an enrolled connector: ``connector.json`` must be a JSON
  object naming the run-as user, and that user must exist.
- It never overwrites a file it does not fully understand. A missing,
  unreadable or invalid ``exposure.json`` is refused and left as it is; only
  enrollment (``remo connector enroll ... --expose``) rewrites it from
  scratch.
- ``expose`` refuses a host that is not in the connector's own
  ``registry.json``: exposing a new host also needs the connector authorized on
  it and its host key pinned, which only enrollment does.
- The write is atomic and matches the enrollment role byte for byte: same
  directory temp file, mode 0600, owned by the run-as user, then
  ``os.replace``; the document is what the role's ``to_nice_json`` renders
  (hosts and projects sorted, a host left with no projects dropped).
- Exposing a pair that is already exposed, or removing one that is not, writes
  nothing.
- Concurrent edits are serialized by an exclusive ``flock`` on the state
  directory itself, so no lock file is added to it.

Output: exactly one JSON object on stdout. Exit 0 with
``{"outcome", "changed", "exposures"}`` when the edit is done (or there was
nothing to do), exit 3 with ``{"refused": {"code", "message"}}`` when it is
refused, exit 1 with the same shape when the write itself failed, exit 2 on a
usage error.
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import pwd
import stat
import sys
import tempfile

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_REFUSED = 3

OPS = ("expose", "unexpose")


class Refusal(Exception):
    def __init__(self, code: str, message: str, exit_code: int = EXIT_REFUSED) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code


def _read_json(path: str, *, missing: str, unreadable: str, invalid: str, what: str) -> object:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise Refusal(missing, f"{path} does not exist") from None
    except OSError as exc:
        raise Refusal(unreadable, f"could not read {path}: {exc.strerror}") from None
    if not stat.S_ISREG(info.st_mode):
        raise Refusal(invalid, f"{path} is not a regular file")
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise Refusal(unreadable, f"could not read {path}: {exc}") from None
    try:
        return json.loads(text)
    except ValueError as exc:
        raise Refusal(invalid, f"{what} at {path} is not valid JSON: {exc}") from None


def _run_as_ids(state_dir: str) -> tuple[int, int]:
    path = os.path.join(state_dir, "connector.json")
    doc = _read_json(
        path,
        missing="not-enrolled",
        unreadable="not-enrolled",
        invalid="not-enrolled",
        what="the connector state record",
    )
    user = doc.get("run_as_user") if isinstance(doc, dict) else None
    if not isinstance(user, str) or not user:
        raise Refusal("not-enrolled", f"{path} does not name the connector's run-as user")
    try:
        entry = pwd.getpwnam(user)
    except KeyError:
        raise Refusal(
            "not-enrolled", f"the connector's run-as user '{user}' does not exist"
        ) from None
    return entry.pw_uid, entry.pw_gid


def _load_exposures(path: str) -> dict[str, list[str]]:
    doc = _read_json(
        path,
        missing="exposure-missing",
        unreadable="exposure-unreadable",
        invalid="exposure-invalid",
        what="the exposure file",
    )

    def invalid(why: str) -> Refusal:
        return Refusal("exposure-invalid", f"{path} {why}; it was left unchanged")

    if not isinstance(doc, dict):
        raise invalid("is not a JSON object")
    if doc.get("version") != 1:
        raise invalid("does not declare version 1")
    entries = doc.get("exposures", [])
    if not isinstance(entries, list):
        raise invalid("has an 'exposures' value that is not a list")
    exposures: dict[str, list[str]] = {}
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise invalid(f"has exposure #{index + 1} that is not an object")
        host = entry.get("host")
        projects = entry.get("projects")
        if not isinstance(host, str) or not host:
            raise invalid(f"has exposure #{index + 1} without a host name")
        if not isinstance(projects, list) or not all(isinstance(p, str) and p for p in projects):
            raise invalid(f"has exposure '{host}' whose projects are not a list of names")
        if host in exposures:
            raise invalid(f"names host '{host}' more than once")
        exposures[host] = list(projects)
    return exposures


def _registry_names(state_dir: str) -> set[str]:
    path = os.path.join(state_dir, "registry.json")
    doc = _read_json(
        path,
        missing="registry-unreadable",
        unreadable="registry-unreadable",
        invalid="registry-unreadable",
        what="the connector registry",
    )
    hosts = doc.get("hosts") if isinstance(doc, dict) else None
    if not isinstance(hosts, list):
        raise Refusal("registry-unreadable", f"{path} has no 'hosts' list")
    return {h["name"] for h in hosts if isinstance(h, dict) and isinstance(h.get("name"), str)}


def render(exposures: dict[str, list[str]]) -> list[dict[str, object]]:
    """The ``exposures`` list exactly as enrollment writes it: hosts sorted,
    projects sorted and de-duplicated, empty hosts dropped."""
    return [
        {"host": host, "projects": sorted(set(projects))}
        for host, projects in sorted(exposures.items())
        if projects
    ]


def document_text(exposures: dict[str, list[str]]) -> str:
    """The file content the enrollment role's ``to_nice_json`` produces."""
    return json.dumps(
        {"version": 1, "exposures": render(exposures)},
        indent=4,
        sort_keys=True,
        separators=(",", ": "),
    )


def _write(path: str, text: str, uid: int, gid: int) -> None:
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".exposure.json.", dir=directory)
    try:
        try:
            os.fchmod(fd, 0o600)
            os.fchown(fd, uid, gid)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fd = -1
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
        finally:
            if fd != -1:
                os.close(fd)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dir_fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def edit(op: str, state_dir: str, host: str, project: str) -> dict[str, object]:
    """Apply one expose/unexpose to *state_dir*; raise :class:`Refusal` on refusal."""
    if op not in OPS:
        raise Refusal("usage", f"unknown operation '{op}'", EXIT_USAGE)
    try:
        dir_fd = os.open(state_dir, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ENOTDIR):
            raise Refusal("not-enrolled", f"{state_dir} does not exist") from None
        raise Refusal("not-enrolled", f"could not open {state_dir}: {exc.strerror}") from None
    try:
        fcntl.flock(dir_fd, fcntl.LOCK_EX)
        uid, gid = _run_as_ids(state_dir)
        path = os.path.join(state_dir, "exposure.json")
        exposures = _load_exposures(path)
        projects = exposures.get(host, [])
        if op == "expose":
            if project in projects:
                return {
                    "outcome": "already-exposed",
                    "changed": False,
                    "exposures": render(exposures),
                }
            if host not in _registry_names(state_dir):
                raise Refusal(
                    "host-not-in-registry",
                    f"host '{host}' is not in the connector's registry",
                )
            exposures[host] = [*projects, project]
            outcome = "exposed"
        else:
            if project not in projects:
                return {"outcome": "not-exposed", "changed": False, "exposures": render(exposures)}
            exposures[host] = [p for p in projects if p != project]
            outcome = "unexposed"
        try:
            _write(path, document_text(exposures), uid, gid)
        except OSError as exc:
            raise Refusal(
                "write-failed", f"could not write {path}: {exc}; it was left unchanged", EXIT_FAILED
            ) from None
        return {"outcome": outcome, "changed": True, "exposures": render(exposures)}
    finally:
        os.close(dir_fd)


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        result: dict[str, object] = {
            "refused": {"code": "usage", "message": "usage: OP STATE_DIR HOST PROJECT"}
        }
        code = EXIT_USAGE
    else:
        try:
            result = edit(*argv)
            code = EXIT_OK
        except Refusal as exc:
            result = {"refused": {"code": exc.code, "message": exc.message}}
            code = exc.exit_code
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
