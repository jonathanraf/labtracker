#!/usr/bin/env python3
"""Build a LabTracker release zip and emit a manifest entry to paste
into releases.json.

Usage
-----
    python scripts/release.py 0.3.1 "Fix overdue filter edge case."

Outputs (in dist/):
    labtracker-<version>.zip
    manifest-entry.json      # the entry to prepend into releases.json

Publish flow (manual):
  1. Upload dist/labtracker-<version>.zip to the Drive release folder.
     Right-click the uploaded file -> Share -> change general access to
     "Anyone with the link, Viewer". Copy the file ID from its URL.
  2. Open releases.json in the release folder (or create it from the
     template below). Prepend the manifest-entry.json object to the
     appropriate channel array, pasting the Drive download URL for the
     zip as `url`:
         https://drive.google.com/uc?export=download&id=<ZIP_FILE_ID>
  3. Save releases.json back to the folder (replace, keep the same
     file so the shareable URL stays stable).

releases.json shape:
    {
      "channels": {
        "stable": [
          { "version": "0.3.1", "url": "...", "sha256": "...", ... },
          { ... older ... }
        ],
        "beta": []
      }
    }
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "labtracker"
DIST = ROOT / "dist"

EXCLUDE_DIR_NAMES = {"__pycache__", ".pytest_cache", ".mypy_cache"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".pyd", ".swp"}
EXCLUDE_FILE_NAMES = {".DS_Store", "Thumbs.db"}


def read_version_py() -> str:
    txt = (PKG / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*[\'"]([^\'"]+)[\'"]', txt)
    if not m:
        raise SystemExit("No __version__ in labtracker/__init__.py")
    return m.group(1)


def build_zip(version: str) -> Path:
    DIST.mkdir(exist_ok=True)
    out = DIST / f"labtracker-{version}.zip"
    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(PKG.rglob("*")):
            rel = p.relative_to(PKG)
            if any(part in EXCLUDE_DIR_NAMES for part in rel.parts):
                continue
            if p.name in EXCLUDE_FILE_NAMES:
                continue
            if p.suffix.lower() in EXCLUDE_SUFFIXES:
                continue
            if not p.is_file():
                continue
            arcname = Path("labtracker", *rel.parts).as_posix()
            zf.write(p, arcname)
    return out


def entry_for(zip_path: Path, version: str, notes: str, channel: str) -> dict:
    data = zip_path.read_bytes()
    return {
        "version": version,
        "url": "FILL_IN_AFTER_UPLOAD",  # replace with Drive download URL
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "released_at": (
            dt.datetime.now(dt.timezone.utc)
            .replace(microsecond=0, tzinfo=None)
            .isoformat()
            + "Z"
        ),
        "notes": notes,
        "channel": channel,
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("version", help='Semver string, e.g. "0.3.1"')
    ap.add_argument("notes", help="Short release notes (one line)")
    ap.add_argument(
        "--channel", default="stable", choices=("stable", "beta"),
        help="Which channel this release goes on. Default: stable.",
    )
    args = ap.parse_args()

    current = read_version_py()
    if current != args.version:
        print(
            f"ERROR: labtracker/__init__.py has __version__ = {current!r}, "
            f"but you asked to release {args.version!r}. Bump it first, "
            "commit, then re-run this script.",
            file=sys.stderr,
        )
        return 2

    zip_path = build_zip(args.version)
    entry = entry_for(zip_path, args.version, args.notes, args.channel)
    entry_path = DIST / "manifest-entry.json"
    entry_path.write_text(json.dumps(entry, indent=2), encoding="utf-8")

    print(f"Built  {zip_path}  ({zip_path.stat().st_size:,} bytes)")
    print(f"Wrote  {entry_path}")
    print()
    print(json.dumps(entry, indent=2))
    print()
    print("Next steps (manual publish):")
    print(f"  1. Upload {zip_path.name} to the Drive release folder.")
    print("     Make it 'Anyone with the link, Viewer'. Copy its file ID.")
    print("  2. Replace the 'url' placeholder above with:")
    print("       https://drive.google.com/uc?export=download&id=<ZIP_FILE_ID>")
    print("  3. Edit releases.json in the release folder — prepend this entry")
    print(f"     to the '{args.channel}' channel array. Save/replace the same")
    print("     file (don't make a new one) so its shareable URL stays stable.")
    print()
    print("Each office picks it up on their next Check for updates click.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
