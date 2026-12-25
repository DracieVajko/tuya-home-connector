#!/usr/bin/env python3
"""Pack a Cindy plugin folder into an unsigned .cindy file.

    python tools/package_plugin.py <plugin folder> [--out dist] [--tag v1.2.3]

A .cindy file is a ZIP with ghost.json at its root. The script checks what can be
checked outside Cindy (files the manifest names, icon size, version against the
release tag) and prints the SHA-256. It does not sign, install or publish anything.
"""

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

SKIP_DIRS = {"tests", "__pycache__", "node_modules", ".git"}
SKIP_SUFFIXES = {".pyc", ".cindy", ".log", ".env", ".sha256"}
# Cindy refuses larger icons at packaging and in its marketplace.
MAX_ICON_BYTES = 180 * 1024
# A fixed timestamp keeps the archive identical for identical input.
FIXED_TIME = (2020, 1, 1, 0, 0, 0)


def collect(plugin):
    files = {}
    for path in sorted(plugin.rglob("*")):
        relative = path.relative_to(plugin)
        if not path.is_file() or path.is_symlink() or SKIP_DIRS & set(relative.parts):
            continue
        if path.suffix in SKIP_SUFFIXES or path.name.startswith(".env"):
            continue
        files[relative.as_posix()] = path
    return files


def named_files(manifest):
    """Every package file the manifest points at."""
    node = manifest.get("node") or {}
    panel = manifest.get("panel") or {}
    yield "ghost.json"
    yield from (manifest.get(key) for key in ("entry", "settingsHtml", "icon"))
    yield node.get("entry")
    yield from (item.get("entry") for item in node.get("entries") or [] if isinstance(item, dict))
    yield panel.get("html")
    yield from (manifest.get("readme") or {}).values()
    yield from (manifest.get("locales") or {}).values()
    for item in (manifest.get("skill") or {}).get("items") or []:
        yield item.get("dir", "").strip("/") + "/SKILL.md"


def main():
    parser = argparse.ArgumentParser(description="Pack a Cindy plugin folder into a .cindy file.")
    parser.add_argument("plugin", type=Path)
    parser.add_argument("--out", type=Path, default=Path("dist"))
    parser.add_argument("--tag", help="release tag that must match the manifest version")
    args = parser.parse_args()

    manifest = json.loads((args.plugin / "ghost.json").read_text(encoding="utf-8"))
    files = collect(args.plugin)
    problems = [f"missing file: {name}" for name in named_files(manifest) if name and name not in files]
    icon = files.get(manifest.get("icon") or "")
    if icon and icon.stat().st_size > MAX_ICON_BYTES:
        problems.append(f"icon is larger than {MAX_ICON_BYTES // 1024} KiB")
    if args.tag and args.tag.rsplit("/", 1)[-1].lstrip("v") != manifest["version"]:
        problems.append(f"tag {args.tag} does not match version {manifest['version']}")
    if problems:
        print("Not packed:", *problems, sep="\n  - ", file=sys.stderr)
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    target = args.out / f"{manifest['id']}-{manifest['version']}.cindy"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, path in files.items():
            info = zipfile.ZipInfo(name, FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, path.read_bytes())
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_name(target.name + ".sha256").write_text(f"{digest}  {target.name}\n", encoding="utf-8", newline="\n")
    print(f"{target}  {len(files)} files  sha256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
