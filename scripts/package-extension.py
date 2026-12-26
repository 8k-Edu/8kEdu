#!/usr/bin/env python3
"""Package the browser extension into the deterministic zip a release publishes.

    scripts/package-extension.py --tag v0.1.0 --out-dir dist
    scripts/package-extension.py --tag v0.1.0 --validate-only

Stdout is key=value lines (version, zip, sha256, files, bytes) so a workflow can pipe it
straight into $GITHUB_OUTPUT.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Any, NoReturn

ROOT = Path(__file__).resolve().parent.parent
EXTENSION = ROOT / "extension"

SHIPPED = ("manifest.json", "icons", "src")
NOT_SHIPPED = (".d.ts", ".md", ".map")
REQUIRED = ("manifest_version", "name", "version", "description", "icons", "action", "background", "content_scripts")
VERSION_RE = re.compile(r"^(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){0,3}$")
TAG_RE = re.compile(r"^v(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){0,3}$")

# 1980-01-01 is the earliest timestamp a zip can hold, so it is the only one every unzip
# implementation round-trips identically.
FIXED_TIME = (1980, 1, 1, 0, 0, 0)


def die(message: str) -> NoReturn:
    raise SystemExit(f"package-extension: {message}")


def manifest_paths(manifest: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    for icon in manifest.get("icons", {}).values():
        paths.append(icon)

    action = manifest.get("action", {})
    if action.get("default_popup"):
        paths.append(action["default_popup"])
    default_icon = action.get("default_icon", {})
    paths.extend(default_icon.values() if isinstance(default_icon, dict) else [default_icon])

    service_worker = manifest.get("background", {}).get("service_worker")
    if service_worker:
        paths.append(service_worker)

    for script in manifest.get("content_scripts", []):
        paths.extend(script.get("js", []))
        paths.extend(script.get("css", []))

    return paths


def load_manifest() -> dict[str, Any]:
    path = EXTENSION / "manifest.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        die(f"{path.relative_to(ROOT)} is missing")
    except json.JSONDecodeError as error:
        die(f"{path.relative_to(ROOT)} is not valid JSON: {error}")


def validate_manifest(manifest: dict[str, Any]) -> str:
    missing = [key for key in REQUIRED if key not in manifest]
    if missing:
        die(f"manifest.json is missing {', '.join(missing)}")
    if manifest["manifest_version"] != 3:
        die(f"manifest_version is {manifest['manifest_version']}, expected 3")

    version = str(manifest["version"])
    if not VERSION_RE.match(version):
        die(f"manifest version {version!r} is not a Chrome extension version (1-4 dot-separated integers)")

    for reference in manifest_paths(manifest):
        if not (EXTENSION / reference).is_file():
            die(f"manifest.json references {reference}, which does not exist in extension/")

    package_json = EXTENSION / "package.json"
    if package_json.is_file():
        declared = str(json.loads(package_json.read_text(encoding="utf-8")).get("version"))
        if declared != version:
            die(f"extension/package.json says {declared} but manifest.json says {version}; bump both")

    return version


def ships(path: Path) -> bool:
    if path.name.startswith("."):
        return False
    return not any(path.name.endswith(suffix) for suffix in NOT_SHIPPED)


def shipped_files() -> list[Path]:
    files: list[Path] = []
    for entry in SHIPPED:
        path = EXTENSION / entry
        if path.is_file():
            files.append(path)
        elif path.is_dir():
            files.extend(child for child in path.rglob("*") if child.is_file() and ships(child))
        else:
            die(f"extension/{entry} is missing")
    return sorted(files, key=lambda path: path.relative_to(EXTENSION).as_posix())


def write_zip(files: list[Path], destination: Path) -> str:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w") as archive:
        for path in files:
            info = zipfile.ZipInfo(path.relative_to(EXTENSION).as_posix(), date_time=FIXED_TIME)
            info.create_system = 3
            info.external_attr = 0o644 << 16
            # Stored rather than deflated: deflate bytes depend on the local zlib build, so a
            # deflated zip cannot be reproduced by whoever verifies the release.
            info.compress_type = zipfile.ZIP_STORED
            archive.writestr(info, path.read_bytes())
    return hashlib.sha256(destination.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tag", help="release tag the build must match, e.g. v0.1.0")
    parser.add_argument("--out-dir", default="dist", help="directory for the zip and its checksum (default: dist)")
    parser.add_argument("--validate-only", action="store_true", help="check the manifest and tag, write nothing")
    args = parser.parse_args()

    version = validate_manifest(load_manifest())
    if args.tag is not None:
        if not TAG_RE.match(args.tag):
            die(f"{args.tag!r} is not a release tag; expected v<version>")
        if args.tag != f"v{version}":
            die(f"tag {args.tag} does not match extension/manifest.json version v{version}")

    if args.validate_only:
        print(f"version={version}")
        return

    files = shipped_files()
    shipped = {path.relative_to(EXTENSION).as_posix() for path in files}
    unreferenced = sorted(set(manifest_paths(load_manifest())) - shipped)
    if unreferenced:
        die(f"manifest.json references files the package would leave out: {', '.join(unreferenced)}")

    out_dir = Path(args.out_dir).resolve()
    archive = out_dir / f"8kedu-extension-{version}.zip"
    digest = write_zip(files, archive)
    checksum = archive.with_name(f"{archive.name}.sha256")
    checksum.write_text(f"{digest}  {archive.name}\n", encoding="utf-8")

    def shown(path: Path) -> Path | str:
        try:
            return path.relative_to(Path.cwd())
        except ValueError:
            return path

    print(f"version={version}")
    print(f"zip={shown(archive)}")
    print(f"sha256={digest}")
    print(f"files={len(files)}")
    print(f"bytes={archive.stat().st_size}")
    print(f"checksum={shown(checksum)}")


if __name__ == "__main__":
    sys.exit(main())
