#!/usr/bin/env python3
"""Pack remo's editor extension into a .vsix for an offline install (FR-047).

    pack_vsix.py SOURCE_DIR OUTPUT.vsix

A .vsix is a zip: ``extension.vsixmanifest``, ``[Content_Types].xml`` and the
extension's files under ``extension/``. Only the files the extension runs are
packed (``package.json``, ``extension.js``, ``sync.js``,
``viewer.sh``); tests are not.
Entries are written in a fixed order with a fixed timestamp, so the same
source always gives the same bytes. Standard library only: it runs on the
host that installs the editor (python3 is there for Ansible).
"""

from __future__ import annotations

import json
import os
import sys
import zipfile
from xml.sax.saxutils import escape

FILES = ("package.json", "extension.js", "sync.js", "viewer.sh")
EPOCH = (1980, 1, 1, 0, 0, 0)

CONTENT_TYPES = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension=".json" ContentType="application/json"/>
<Default Extension=".js" ContentType="application/javascript"/>
<Default Extension=".sh" ContentType="text/plain"/>
<Default Extension=".vsixmanifest" ContentType="text/xml"/>
</Types>
"""


def manifest(pkg: dict) -> str:
    def attr(key: str) -> str:
        value = pkg.get(key)
        if not isinstance(value, str) or not value:
            raise SystemExit(f"pack_vsix: package.json has no {key}")
        return escape(value, {'"': "&quot;"})

    engine = escape(str(pkg.get("engines", {}).get("vscode", "*")), {'"': "&quot;"})
    return f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
<Metadata>
<Identity Language="en-US" Id="{attr("name")}" Version="{attr("version")}" Publisher="{attr("publisher")}"/>
<DisplayName>{attr("displayName")}</DisplayName>
<Description xml:space="preserve">{attr("description")}</Description>
<Properties>
<Property Id="Microsoft.VisualStudio.Code.Engine" Value="{engine}"/>
</Properties>
</Metadata>
<Installation>
<InstallationTarget Id="Microsoft.VisualStudio.Code"/>
</Installation>
<Dependencies/>
<Assets>
<Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/>
</Assets>
</PackageManifest>
"""


def _entry(zf: zipfile.ZipFile, name: str, data: bytes) -> None:
    info = zipfile.ZipInfo(name, date_time=EPOCH)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    zf.writestr(info, data)


def pack(source: str, output: str) -> None:
    with open(os.path.join(source, "package.json"), "rb") as fh:
        pkg = json.loads(fh.read().decode("utf-8"))
    head = manifest(pkg).encode("utf-8")
    tmp = output + ".part"
    try:
        with zipfile.ZipFile(tmp, "w") as zf:
            _entry(zf, "extension.vsixmanifest", head)
            _entry(zf, "[Content_Types].xml", CONTENT_TYPES.encode("utf-8"))
            for name in FILES:
                with open(os.path.join(source, name), "rb") as fh:
                    _entry(zf, "extension/" + name, fh.read())
        os.chmod(tmp, 0o644)
        os.replace(tmp, output)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: pack_vsix.py SOURCE_DIR OUTPUT.vsix", file=sys.stderr)
        return 2
    pack(argv[1], argv[2])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
