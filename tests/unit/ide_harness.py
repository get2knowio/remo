"""A ``file://`` release of code-server for plays that include the ``ide`` role
(spec 032), so they run offline with digest verification ON.

The role's shipped pins are real digests of the real releases; a play that runs
in a test must not download them, so the fixture builds a tiny asset of the
same shape (``code-server-<v>-linux-<arch>/bin/code-server``, ``lib/node``) and
hands the role its real digest. A local machine installs no Caddy
(``remo_local_install``), so only code-server is built here; ``caddy=True``
builds both for a remote-shaped play.
"""

from __future__ import annotations

import hashlib
import io
import json
import platform
import tarfile
from pathlib import Path

CODE_SERVER_VERSION = "4.150.0"
CADDY_VERSION = "2.11.9"


def _arch() -> tuple[str, str]:
    arch = "aarch64" if platform.machine().lower() in {"aarch64", "arm64"} else "x86_64"
    return arch, {"x86_64": "amd64", "aarch64": "arm64"}[arch]


def _write_tar(path: Path, members: dict[str, tuple[bytes, int]]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, (data, mode) in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            info.mtime = 0
            tar.addfile(info, io.BytesIO(data))
    path.write_bytes(buffer.getvalue())
    return hashlib.sha256(buffer.getvalue()).hexdigest()


def ide_release_fixture(root: Path, *, caddy: bool = False) -> list[str]:
    """``-e`` arguments pointing the ide role at local releases with real digests."""
    arch, asset = _arch()
    top = f"code-server-{CODE_SERVER_VERSION}-linux-{asset}"
    base = root / "ide-dl"
    cs = _write_tar(
        base / "cs" / f"v{CODE_SERVER_VERSION}" / f"{top}.tar.gz",
        {
            f"{top}/bin/code-server": (b"#!/bin/sh\necho code-server\n", 0o755),
            f"{top}/lib/node": (b"node\n", 0o755),
            f"{top}/package.json": (b'{"version": "4.150.0"}\n', 0o644),
        },
    )
    pins: dict[str, object] = {"code-server": {CODE_SERVER_VERSION: {"x86_64": cs, "aarch64": cs}}}
    variables: dict[str, object] = {"ide_code_server_download_base": f"file://{base / 'cs'}"}
    if caddy:
        digest = _write_tar(
            base / "caddy" / f"v{CADDY_VERSION}" / f"caddy_{CADDY_VERSION}_linux_{asset}.tar.gz",
            {"caddy": (b"#!/bin/sh\necho caddy\n", 0o755), "LICENSE": (b"Apache-2.0\n", 0o644)},
        )
        pins["caddy"] = {CADDY_VERSION: {"x86_64": digest, "aarch64": digest}}
        variables["ide_caddy_download_base"] = f"file://{base / 'caddy'}"
    variables["ide_sha256"] = pins
    return ["-e", json.dumps(variables)]
