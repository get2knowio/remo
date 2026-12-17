#!/usr/bin/env python3
"""Release-integrity gates for the GitHub release pipeline (specs/038-release-supply-chain).

Stdlib only, like scripts/release_manifest.py beside it: the workflows run it
before anything is installed. Each subcommand is a gate that either passes
(exit 0), refuses (exit 1: the release must not proceed) or reports a usage
or input error (exit 2). None of them changes a release: uploads are done by
the workflow with `gh release upload`, never with `--clobber`.

    required-checks   the deterministic gates passed on the exact commit (FR-006)
    immutability      no published first-party wheel name changes bytes (FR-005)
    plan-uploads      which assets to upload; refuse a changed one (FR-004)
    sbom              CycloneDX inventory from uv.lock + the wheels (FR-007)
    check-metadata    tag, lockfile and wheel metadata agree (FR-009)
    verify-release    the uploaded release is complete and attested (FR-002)

`gh` is run as a subprocess; the GH environment variable overrides the binary
(tests point it at a fake). Every `gh` call gets three attempts; a persisting
failure is a refusal, never a pass (contracts/release-integrity-cli.md).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import tomllib
import uuid
import zipfile
from collections.abc import Callable, Iterable
from pathlib import Path

ATTEMPTS = 3
BACKOFF_S = (1.0, 2.0)
SBOM_NAME = "sbom.cdx.json"
MANIFEST_NAME = "manifest.json"
CLI_DIST = "remo-cli"
PLUGIN_PREFIX = "remo-provider-"
PLUGIN_GROUP = "remo.providers"
PRODUCT_TAG_RE = re.compile(r"^(v|rc-)")
# Only check runs created by GitHub Actions count: any GitHub App with
# `checks: write` on the repository can create a check run under any name, so
# a name alone does not prove the job in .github/workflows ran and passed.
ACTIONS_APP_SLUG = "github-actions"
SHA_RE = re.compile(r"^[0-9a-f]{64}$")

# Injectable for tests so retries and polling never really sleep.
sleep: Callable[[float], None] = time.sleep


class IntegrityError(Exception):
    """A gate refused (exit 1)."""


class UsageError(Exception):
    """Bad input (exit 2)."""


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _gh_bin() -> str:
    return os.environ.get("GH", "gh")


def gh(args: list[str]) -> str:
    """Run gh with up to ATTEMPTS attempts; raise IntegrityError if all fail."""
    last = ""
    for attempt in range(ATTEMPTS):
        try:
            proc = subprocess.run([_gh_bin(), *args], capture_output=True, text=True, check=False)
        except OSError as exc:
            last = str(exc)
        else:
            if proc.returncode == 0:
                return proc.stdout
            last = (proc.stderr or proc.stdout).strip() or f"exit {proc.returncode}"
        if attempt < ATTEMPTS - 1:
            sleep(BACKOFF_S[min(attempt, len(BACKOFF_S) - 1)])
    raise IntegrityError(f"`gh {' '.join(args)}` failed after {ATTEMPTS} attempts: {last}")


def gh_json_pages(args: list[str]) -> list:
    """`gh api --paginate` output as one flat list.

    `--paginate` concatenates one JSON document per page; each page is either
    a list (releases) or an object holding the list (check-runs).
    """
    text = gh(["api", "--paginate", *args])
    out: list = []
    dec = json.JSONDecoder()
    i = 0
    while i < len(text):
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            break
        try:
            doc, i = dec.raw_decode(text, i)
        except json.JSONDecodeError as exc:
            raise IntegrityError(f"unparseable GitHub API response: {exc}") from exc
        if isinstance(doc, list):
            out.extend(doc)
        elif isinstance(doc, dict) and isinstance(doc.get("check_runs"), list):
            out.extend(doc["check_runs"])
        else:
            raise IntegrityError("unexpected GitHub API response shape")
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _wheels(directory: Path) -> list[Path]:
    if not directory.is_dir():
        raise UsageError(f"{directory}: not a directory")
    return sorted(directory.glob("*.whl"))


def _load_manifest_module():
    path = Path(__file__).with_name("release_manifest.py")
    spec = importlib.util.spec_from_file_location("_release_manifest", path)
    if spec is None or spec.loader is None:
        raise UsageError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _wheel_dist_info(path: Path) -> dict[str, str]:
    """Return METADATA headers (first occurrence) plus entry_points.txt text."""
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            meta = [n for n in names if n.endswith(".dist-info/METADATA") and n.count("/") == 1]
            if not meta:
                raise IntegrityError(f"{path.name}: no *.dist-info/METADATA")
            text = zf.read(meta[0]).decode("utf-8", "replace")
            ep = [
                n for n in names if n.endswith(".dist-info/entry_points.txt") and n.count("/") == 1
            ]
            ep_text = zf.read(ep[0]).decode("utf-8", "replace") if ep else ""
    except zipfile.BadZipFile as exc:
        raise IntegrityError(f"{path.name}: not a valid wheel ({exc})") from exc
    info: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            break
        if ":" in line and not line[0].isspace():
            key, value = line.split(":", 1)
            info.setdefault(key.strip(), value.strip())
    info["__entry_points__"] = ep_text
    return info


def _tag_version(tag: str) -> str:
    for prefix in ("rc-", "v"):
        if tag.startswith(prefix):
            return tag[len(prefix) :]
    raise UsageError(f"tag '{tag}' is not a product release tag (v<ver> or rc-<ver>)")


# ---------------------------------------------------------------------------
# required-checks (FR-006)
# ---------------------------------------------------------------------------


def load_contract(path: Path, which: str) -> list[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise UsageError(f"cannot read {path}: {exc}") from exc
    if data.get("format") != 1:
        raise UsageError(f"{path}: unsupported format {data.get('format')!r}")
    names = data.get(which)
    if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
        raise UsageError(f"{path}: '{which}' must be a non-empty list of check names")
    return names


def evaluate_checks(required: Iterable[str], runs: list[dict]) -> dict[str, str]:
    """Outcome per required name: success | pending | failed(<c>) | missing.

    The most recently started run of a name decides (ties: highest id), so a
    re-run that passed after a failure counts, and a failing re-run after a
    pass does not. Runs not created by GitHub Actions are ignored: another
    app's check run of the same name must neither satisfy nor mask a gate.
    """
    latest: dict[str, dict] = {}
    for run in runs:
        name = run.get("name")
        if not isinstance(name, str):
            continue
        app = run.get("app")
        if not isinstance(app, dict) or app.get("slug") != ACTIONS_APP_SLUG:
            continue
        key = (str(run.get("started_at") or ""), int(run.get("id") or 0))
        prev = latest.get(name)
        if prev is None or key > (str(prev.get("started_at") or ""), int(prev.get("id") or 0)):
            latest[name] = run
    out: dict[str, str] = {}
    for name in required:
        run = latest.get(name)
        if run is None:
            out[name] = "missing"
        elif run.get("status") != "completed":
            out[name] = "pending"
        elif run.get("conclusion") == "success":
            out[name] = "success"
        else:
            out[name] = f"failed({run.get('conclusion')})"
    return out


def _report(outcomes: dict[str, str]) -> list[str]:
    return [f"{name}: {state}" for name, state in outcomes.items() if state != "success"]


def cmd_required_checks(args: argparse.Namespace) -> None:
    required = load_contract(Path(args.contract), args.list)
    if args.check_runs:
        try:
            raw = json.loads(Path(args.check_runs).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise UsageError(f"cannot read {args.check_runs}: {exc}") from exc
        runs = raw.get("check_runs", []) if isinstance(raw, dict) else raw
        bad = _report(evaluate_checks(required, runs))
        if bad:
            raise IntegrityError("required checks not green on the commit:\n  " + "\n  ".join(bad))
        print(f"all {len(required)} required checks passed")
        return
    deadline = time.monotonic() + args.timeout
    while True:
        runs = gh_json_pages([f"repos/{args.repo}/commits/{args.sha}/check-runs?per_page=100"])
        outcomes = evaluate_checks(required, runs)
        bad = _report(outcomes)
        if not bad:
            print(f"all {len(required)} required checks passed on {args.sha}")
            return
        hard = [b for b in bad if not b.endswith(": pending") and not b.endswith(": missing")]
        if hard or time.monotonic() >= deadline:
            raise IntegrityError(f"required checks not green on {args.sha}:\n  " + "\n  ".join(bad))
        print(f"waiting for {len(bad)} check(s): " + "; ".join(bad), file=sys.stderr)
        sleep(args.interval)


# ---------------------------------------------------------------------------
# immutability (FR-005)
# ---------------------------------------------------------------------------


def _asset_digest(asset: dict) -> str | None:
    digest = asset.get("digest")
    if isinstance(digest, str) and digest.startswith("sha256:"):
        value = digest.split(":", 1)[1].lower()
        if SHA_RE.match(value):
            return value
    return None


def find_immutability_violations(
    built: dict[str, str],
    releases: list[dict],
    fetch: Callable[[str, str], str],
    exclude_tag: str | None = None,
) -> list[str]:
    """Return one message per built wheel whose name was published with other bytes."""
    problems: list[str] = []
    for rel in releases:
        tag = str(rel.get("tag_name") or "")
        if rel.get("draft") or not PRODUCT_TAG_RE.match(tag) or tag == exclude_tag:
            continue
        for asset in rel.get("assets") or []:
            name = asset.get("name")
            if name not in built:
                continue
            prior = _asset_digest(asset)
            if prior is None:
                prior = fetch(tag, name)
            if prior != built[name]:
                problems.append(
                    f"{name}: published on {tag} with sha256 {prior}, rebuilt as {built[name]} "
                    "(an exact version must keep its bytes; bump the version)"
                )
    return problems


def _fetch_and_hash(repo: str) -> Callable[[str, str], str]:
    def fetch(tag: str, name: str) -> str:
        import tempfile  # noqa: PLC0415

        with tempfile.TemporaryDirectory() as tmp:
            gh(["release", "download", tag, "--repo", repo, "-p", name, "-D", tmp])
            path = Path(tmp) / name
            if not path.is_file():
                raise IntegrityError(f"could not download {name} from {tag}")
            return sha256_file(path)

    return fetch


def cmd_immutability(args: argparse.Namespace) -> None:
    dist = Path(args.dist)
    built = {w.name: sha256_file(w) for w in _wheels(dist)}
    if not built:
        raise UsageError(f"{dist}: no wheels")
    if args.releases:
        try:
            releases = json.loads(Path(args.releases).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise UsageError(f"cannot read {args.releases}: {exc}") from exc
    else:
        releases = gh_json_pages([f"repos/{args.repo}/releases?per_page=100"])
    problems = find_immutability_violations(
        built, releases, _fetch_and_hash(args.repo), args.exclude_tag
    )
    if problems:
        raise IntegrityError("\n".join(problems))
    print(f"{len(built)} wheel(s): no published name changes bytes")


# ---------------------------------------------------------------------------
# plan-uploads (FR-004)
# ---------------------------------------------------------------------------


def plan_uploads(local: list[Path], existing_dir: Path) -> list[str]:
    to_upload: list[str] = []
    conflicts: list[str] = []
    for path in local:
        prior = existing_dir / path.name
        if not prior.is_file():
            to_upload.append(path.name)
            continue
        a, b = sha256_file(prior), sha256_file(path)
        if a != b:
            conflicts.append(
                f"{path.name}: already on the release with sha256 {a}, local build is {b}"
            )
    if conflicts:
        raise IntegrityError("refusing to change a published asset:\n  " + "\n  ".join(conflicts))
    return to_upload


def cmd_plan_uploads(args: argparse.Namespace) -> None:
    dist, existing = Path(args.dist), Path(args.existing)
    if not dist.is_dir():
        raise UsageError(f"{dist}: not a directory")
    if not existing.is_dir():
        raise UsageError(f"{existing}: not a directory")
    if args.only:
        local = [dist / n for n in args.only]
        missing = [p.name for p in local if not p.is_file()]
        if missing:
            raise UsageError(f"not in {dist}: {', '.join(missing)}")
    else:
        local = sorted(dist.glob("*.whl"))
        if (dist / SBOM_NAME).is_file():
            local.append(dist / SBOM_NAME)
    for name in plan_uploads(local, existing):
        print(name)


# ---------------------------------------------------------------------------
# sbom (FR-007)
# ---------------------------------------------------------------------------


def _runtime_closure(packages: list[dict]) -> list[dict]:
    """Every locked package remo-cli needs at run time, extras included, dev excluded."""
    by_name: dict[str, list[dict]] = {}
    for p in packages:
        if not isinstance(p.get("name"), str) or not isinstance(p.get("version"), str):
            raise IntegrityError(f"uv.lock entry without name/version: {p.get('name')!r}")
        by_name.setdefault(_norm(p["name"]), []).append(p)
    if CLI_DIST not in by_name:
        raise IntegrityError("uv.lock has no remo-cli package")
    stack: list[dict] = []
    for root in by_name[CLI_DIST]:
        stack += list(root.get("dependencies", []))
        for extra, deps in (root.get("optional-dependencies") or {}).items():
            if extra != "dev":
                stack += list(deps)
    seen: set[str] = {CLI_DIST}
    seen_extras: set[tuple[str, str]] = set()
    while stack:
        dep = stack.pop()
        name = _norm(str(dep.get("name")))
        if name not in by_name:
            raise IntegrityError(f"uv.lock: dependency {name} has no package entry")
        if name not in seen:
            seen.add(name)
            for p in by_name[name]:
                stack += list(p.get("dependencies", []))
        for extra in dep.get("extra") or []:
            if (name, extra) in seen_extras:
                continue
            seen_extras.add((name, extra))
            for p in by_name[name]:
                stack += list((p.get("optional-dependencies") or {}).get(extra, []))
    return [p for n in sorted(seen - {CLI_DIST}) for p in by_name[n]]


def _lock_component(p: dict) -> dict:
    source = p.get("source") or {}
    name, version = p["name"], p["version"]
    comp: dict = {"type": "library", "name": name, "version": version}
    if "registry" in source:
        comp["purl"] = f"pkg:pypi/{_norm(name)}@{version}"
        hashes = []
        files = []
        if isinstance(p.get("sdist"), dict):
            files.append(p["sdist"])
        files += [w for w in p.get("wheels") or [] if isinstance(w, dict)]
        for f in files:
            h = str(f.get("hash") or "")
            if h.startswith("sha256:"):
                hashes.append(h.split(":", 1)[1])
        if not hashes:
            raise IntegrityError(f"uv.lock: {name} {version} has no sha256 hashes")
        comp["hashes"] = [{"alg": "SHA-256", "content": h} for h in sorted(set(hashes))]
        comp["externalReferences"] = [{"type": "distribution", "url": str(source["registry"])}]
    elif "editable" in source or "workspace" in source or "virtual" in source:
        comp["properties"] = [{"name": "remo:source", "value": "workspace"}]
    else:
        raise IntegrityError(f"uv.lock: {name} {version} has an unsupported source {source!r}")
    return comp


def build_sbom(lock_path: Path, dist: Path, tag: str) -> str:
    try:
        raw = lock_path.read_bytes()
        lock = tomllib.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise UsageError(f"cannot read {lock_path}: {exc}") from exc
    packages = lock.get("package")
    if not isinstance(packages, list) or not packages:
        raise IntegrityError(f"{lock_path}: no packages")
    release = _tag_version(tag)
    components = [_lock_component(p) for p in _runtime_closure(packages)]
    for whl in _wheels(dist):
        info = _wheel_dist_info(whl)
        components.append(
            {
                "type": "library",
                "name": info.get("Name", whl.name),
                "version": info.get("Version", ""),
                "purl": f"pkg:pypi/{_norm(info.get('Name', whl.name))}@{info.get('Version', '')}",
                "hashes": [{"alg": "SHA-256", "content": sha256_file(whl)}],
                "properties": [{"name": "remo:file", "value": whl.name}],
            }
        )
    components.sort(key=lambda c: (c["name"].lower(), c["version"], json.dumps(c, sort_keys=True)))
    seed = hashlib.sha256(raw + b"\0" + tag.encode()).digest()[:16]
    doc = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid.UUID(bytes=seed, version=4)}",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "name": CLI_DIST,
                "version": release,
                "purl": f"pkg:pypi/{CLI_DIST}@{release}",
            },
            "properties": [
                {"name": "remo:inventory", "value": "build-resolved runtime closure of uv.lock"},
                {"name": "remo:tag", "value": tag},
            ],
        },
        "components": components,
    }
    return json.dumps(doc, sort_keys=True, indent=2) + "\n"


def cmd_sbom(args: argparse.Namespace) -> None:
    text = build_sbom(Path(args.lock), Path(args.dist), args.tag)
    Path(args.out).write_text(text, encoding="utf-8")
    print(f"wrote {args.out}")


# ---------------------------------------------------------------------------
# check-metadata (FR-009)
# ---------------------------------------------------------------------------


def check_metadata(dist: Path, tag: str, lock_path: Path, pyproject: Path) -> list[str]:
    release = _tag_version(tag)
    problems: list[str] = []
    try:
        root = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise UsageError(f"cannot read project metadata: {exc}") from exc
    floor = str(root.get("project", {}).get("requires-python", ""))
    locked = [
        p.get("version") for p in lock.get("package", []) if _norm(str(p.get("name"))) == CLI_DIST
    ]
    if locked != [release]:
        problems.append(f"uv.lock records remo-cli {locked or 'nothing'}, tag says {release}")
    # First-party plugins are versioned in lockstep with remo-cli (#345).
    for pkg in lock.get("package", []):
        name = _norm(str(pkg.get("name")))
        if name.startswith(PLUGIN_PREFIX) and pkg.get("version") != release:
            problems.append(f"uv.lock records {name} {pkg.get('version')}, tag says {release}")
    clis = 0
    for whl in _wheels(dist):
        info = _wheel_dist_info(whl)
        dist_name = _norm(info.get("Name", ""))
        if dist_name == CLI_DIST:
            clis += 1
            if info.get("Version") != release:
                problems.append(f"{whl.name}: version {info.get('Version')} ≠ tag {release}")
        elif dist_name.startswith(PLUGIN_PREFIX):
            if f"[{PLUGIN_GROUP}]" not in info["__entry_points__"]:
                problems.append(f"{whl.name}: no [{PLUGIN_GROUP}] entry point")
            if info.get("Version") != release:
                problems.append(
                    f"{whl.name}: version {info.get('Version')} ≠ tag {release} "
                    "(plugins move in lockstep with remo-cli)"
                )
        else:
            problems.append(f"{whl.name}: not a first-party distribution")
        if info.get("Requires-Python", "") != floor:
            problems.append(
                f"{whl.name}: Requires-Python {info.get('Requires-Python')!r} ≠ project {floor!r}"
            )
    if clis != 1:
        problems.append(f"expected exactly one remo-cli wheel, found {clis}")
    return problems


def cmd_check_metadata(args: argparse.Namespace) -> None:
    problems = check_metadata(Path(args.dist), args.tag, Path(args.lock), Path(args.pyproject))
    if problems:
        raise IntegrityError("\n".join(problems))
    print("release metadata consistent")


# ---------------------------------------------------------------------------
# verify-release (FR-002)
# ---------------------------------------------------------------------------


def _attested_digests(path: Path, repo: str) -> set[str]:
    out = gh(["attestation", "verify", str(path), "--repo", repo, "--format", "json"])
    try:
        data = json.loads(out)
    except json.JSONDecodeError as exc:
        raise IntegrityError(f"{path.name}: unparseable attestation output ({exc})") from exc
    digests: set[str] = set()
    for item in data if isinstance(data, list) else [data]:
        statement = (item.get("verificationResult") or {}).get("statement") or {}
        for subject in statement.get("subject") or []:
            value = (subject.get("digest") or {}).get("sha256")
            if isinstance(value, str):
                digests.add(value.lower())
    return digests


def verify_release(assets: Path, manifest_path: Path, repo: str) -> list[str]:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise UsageError(f"cannot read {manifest_path}: {exc}") from exc
    mod = _load_manifest_module()
    try:
        if mod.render_manifest(manifest) != manifest_path.read_text(encoding="utf-8"):
            raise UsageError(f"{manifest_path}: not the normative manifest layout")
    except (KeyError, TypeError) as exc:
        raise UsageError(f"{manifest_path}: malformed manifest ({exc})") from exc
    problems: list[str] = []
    listed: set[str] = set()
    for comp in manifest["components"]:
        name, want = comp["file"], comp["sha256"]
        listed.add(name)
        path = assets / name
        if not path.is_file():
            problems.append(f"{name}: listed in the manifest but not on the release")
            continue
        got = sha256_file(path)
        if got != want:
            problems.append(f"{name}: release copy sha256 {got} ≠ manifest {want}")
            continue
        try:
            if want not in _attested_digests(path, repo):
                problems.append(f"{name}: no provenance attestation for sha256 {want}")
        except IntegrityError as exc:
            problems.append(f"{name}: attestation not verified ({exc})")
    for whl in _wheels(assets):
        if whl.name not in listed:
            problems.append(f"{whl.name}: on the release but not in the manifest")
    sbom = assets / SBOM_NAME
    if not sbom.is_file():
        problems.append(f"{SBOM_NAME}: missing from the release")
    else:
        digest = sha256_file(sbom)
        try:
            if digest not in _attested_digests(sbom, repo):
                problems.append(f"{SBOM_NAME}: no provenance attestation for sha256 {digest}")
        except IntegrityError as exc:
            problems.append(f"{SBOM_NAME}: attestation not verified ({exc})")
    return problems


def cmd_verify_release(args: argparse.Namespace) -> None:
    problems = verify_release(Path(args.assets), Path(args.manifest), args.repo)
    if problems:
        raise IntegrityError("release verification failed:\n  " + "\n  ".join(problems))
    print("release complete, digests match the manifest, attestations verified")


# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    rc = sub.add_parser("required-checks")
    rc.add_argument("--repo", default="")
    rc.add_argument("--sha", default="")
    rc.add_argument("--contract", required=True)
    rc.add_argument("--list", default="release", choices=("release", "pull_request"))
    rc.add_argument("--timeout", type=float, default=3600.0)
    rc.add_argument("--interval", type=float, default=30.0)
    rc.add_argument("--check-runs")
    rc.set_defaults(func=cmd_required_checks)

    im = sub.add_parser("immutability")
    im.add_argument("--repo", required=True)
    im.add_argument("--dist", required=True)
    im.add_argument("--releases")
    im.add_argument("--exclude-tag")
    im.set_defaults(func=cmd_immutability)

    pu = sub.add_parser("plan-uploads")
    pu.add_argument("--dist", required=True)
    pu.add_argument("--existing", required=True)
    pu.add_argument("--only", nargs="+")
    pu.set_defaults(func=cmd_plan_uploads)

    sb = sub.add_parser("sbom")
    sb.add_argument("--lock", required=True)
    sb.add_argument("--dist", required=True)
    sb.add_argument("--tag", required=True)
    sb.add_argument("--out", required=True)
    sb.set_defaults(func=cmd_sbom)

    cm = sub.add_parser("check-metadata")
    cm.add_argument("--dist", required=True)
    cm.add_argument("--tag", required=True)
    cm.add_argument("--lock", default="uv.lock")
    cm.add_argument("--pyproject", default="pyproject.toml")
    cm.set_defaults(func=cmd_check_metadata)

    vr = sub.add_parser("verify-release")
    vr.add_argument("--repo", required=True)
    vr.add_argument("--assets", required=True)
    vr.add_argument("--manifest", required=True)
    vr.set_defaults(func=cmd_verify_release)

    args = p.parse_args(argv)
    if args.cmd == "required-checks" and not args.check_runs and not (args.repo and args.sha):
        print(
            "release_integrity: required-checks needs --repo and --sha (or --check-runs)",
            file=sys.stderr,
        )
        return 2
    try:
        args.func(args)
    except IntegrityError as exc:
        print(f"release_integrity: {exc}", file=sys.stderr)
        return 1
    except UsageError as exc:
        print(f"release_integrity: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
