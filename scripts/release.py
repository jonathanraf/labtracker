#!/usr/bin/env python3
"""Build a LabTracker release and (optionally) publish it to the Drive
release folder.

Usage
-----
Build-only (no network):

    python scripts/release.py 0.3.0 "Fix overdue filter edge case."

With --upload, publishes to the Drive release folder: uploads the zip,
reads the existing releases.json (if any), prepends the new entry on the
configured channel, and uploads the updated releases.json.

    python scripts/release.py 0.3.0 "Fix overdue filter edge case." \\
        --upload \\
        --service-account C:\\labtracker-release\\release-account.json \\
        --folder-id 1AbCdEfGhIjKlMnOpQrStUvWxYz0123456

The service account used here MUST have Editor access to the Drive
folder (unlike the per-office service accounts, which are Viewer).

Outputs (local, in dist/):
    labtracker-<version>.zip
    manifest-entry.json      # the entry for releases.json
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
        "zip_name": zip_path.name,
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


def upload_release(
    service_account: str, folder_id: str, zip_path: Path, entry: dict
) -> None:
    # Imported here so build-only usage doesn't need PyJWT.
    sys.path.insert(0, str(ROOT))
    from labtracker.drive_client import DriveClient, SCOPE_FILE

    client = DriveClient(service_account, scope=SCOPE_FILE)

    # 1) Upload the zip (replacing any existing same-name file)
    zip_bytes = zip_path.read_bytes()
    print(f"Uploading {zip_path.name} ({len(zip_bytes):,} bytes) to folder {folder_id}...")
    meta = client.upload_or_replace(
        folder_id, zip_path.name, zip_bytes, content_type="application/zip"
    )
    print(f"  -> file id {meta.get('id')}")

    # 2) Fetch existing releases.json (may not exist yet)
    existing = client.find_file_by_name(folder_id, "releases.json")
    if existing:
        print(f"Fetching existing releases.json (id {existing['id']})...")
        manifest = json.loads(client.download_file(existing["id"]).decode("utf-8"))
    else:
        print("No releases.json yet — creating.")
        manifest = {"channels": {"stable": [], "beta": []}}

    # 3) Prepend the new entry in its channel
    channels = manifest.setdefault("channels", {})
    chan = channels.setdefault(entry["channel"], [])
    # Remove any prior entry for this version so we don't double-list
    chan = [c for c in chan if c.get("version") != entry["version"]]
    chan.insert(0, entry)
    channels[entry["channel"]] = chan

    # 4) Upload the new releases.json
    body = json.dumps(manifest, indent=2).encode("utf-8")
    print(f"Uploading releases.json ({len(body):,} bytes)...")
    client.upload_or_replace(
        folder_id, "releases.json", body, content_type="application/json"
    )
    print("Published.")


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("version", help='Semver string, e.g. "0.3.0"')
    ap.add_argument("notes", help="Short release notes (one line)")
    ap.add_argument(
        "--channel", default="stable", choices=("stable", "beta"),
        help="Which channel this release goes on. Default: stable.",
    )
    ap.add_argument(
        "--upload", action="store_true",
        help="Publish to Drive after building. Requires --service-account and --folder-id.",
    )
    ap.add_argument(
        "--service-account",
        help="Path to service-account JSON with Editor access to the release folder.",
    )
    ap.add_argument(
        "--folder-id",
        help="Drive folder ID of the release folder.",
    )
    args = ap.parse_args()

    # Sanity: labtracker/__init__.py must have the version bumped first.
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

    if args.upload:
        if not args.service_account or not args.folder_id:
            print("\n--upload requires both --service-account and --folder-id",
                  file=sys.stderr)
            return 2
        print()
        upload_release(args.service_account, args.folder_id, zip_path, entry)
    else:
        print()
        print("Next steps (manual publish):")
        print(f"  1. Upload {zip_path.name} to the Drive release folder.")
        print(
            "  2. Open releases.json in the same folder (create it if it doesn't exist)"
            f" and prepend the entry above to the '{args.channel}' channel."
        )
        print(
            "  Or re-run this with --upload --service-account ... --folder-id ..."
            " to publish automatically."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
