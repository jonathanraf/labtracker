#!/usr/bin/env python3
"""Build the LabTracker Windows installer (LabTrackerSetup-<version>.exe).

Prerequisites (Windows):
  - Inno Setup 6.2+ installed (ISCC.exe on PATH, or in the usual
    "C:\\Program Files (x86)\\Inno Setup 6\\" location).
  - Network access to python.org and nssm.cc (one-time, to fill the
    download cache).

Usage:
    python scripts/build_installer.py

Output:
    dist/LabTrackerSetup-<version>.exe

What it does:
  1. Ensures dist/.cache/ holds the Python embeddable zip and NSSM
     release zip. Downloads them on first run. Each download's SHA-256
     is checked against the pinned hash below — if PINNED_SHA256 for a
     file is '', the script prints the computed hash and refuses; paste
     the printed hash back into the constant below and re-run.
  3. Stages installer/payload/ with python/, labtracker/, nssm.exe, and
     docs.
  4. Writes installer/payload/python/python3*.{_pth,pth} so Python can
     find the sibling labtracker/ package.
  5. Invokes ISCC on installer/installer.iss with /DAppVersion=<ver>.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
CACHE = DIST / ".cache"
INSTALLER_DIR = ROOT / "installer"
PAYLOAD = INSTALLER_DIR / "payload"


# ---------------------------------------------------------------------------
# Pinned dependencies — update together with URL changes.
#
# PYTHON_EMBED — the embeddable Python runtime we bundle. Pick the latest
# 3.12.x unless there's a reason to move to 3.13.
# NSSM — the Non-Sucking Service Manager. 2.24 is from 2014 and stable.
# ---------------------------------------------------------------------------

PYTHON_VERSION = "3.12.8"
PYTHON_EMBED_URL = (
    f"https://www.python.org/ftp/python/{PYTHON_VERSION}"
    f"/python-{PYTHON_VERSION}-embed-amd64.zip"
)
# Paste in the printed SHA-256 after first successful download.
PYTHON_EMBED_SHA256 = "8d3f33be9eb810f23c102f08475af2854e50484b8e4e06275e937be61ce3d2fb"

NSSM_URL = "https://nssm.cc/release/nssm-2.24.zip"
NSSM_SHA256 = "727d1e42275c605e0f04aba98095c38a8e1e46def453cdffce42869428aa6743"


def read_version() -> str:
    text = (ROOT / "labtracker" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*[\'"]([^\'"]+)[\'"]', text)
    if not m:
        raise SystemExit("Cannot find __version__ in labtracker/__init__.py")
    return m.group(1)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(url: str, dest: Path, expected_sha: str, label: str) -> None:
    if dest.exists() and expected_sha and sha256_of(dest) == expected_sha:
        print(f"[cache] {label}: {dest.name}")
        return
    if dest.exists():
        dest.unlink()
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"[fetch] {label}: {url}")
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "labtracker-installer-build/1.0"},
    )
    with urllib.request.urlopen(req) as resp, tmp.open("wb") as f:
        shutil.copyfileobj(resp, f)
    tmp.rename(dest)

    actual = sha256_of(dest)
    if not expected_sha:
        print()
        print(f"[first-run] {label} SHA-256:")
        print(f"    {actual}")
        print(f"Paste that into {Path(__file__).name} and re-run.")
        raise SystemExit(2)
    if actual != expected_sha:
        raise SystemExit(
            f"[fail] {label} SHA-256 mismatch\n"
            f"       expected: {expected_sha}\n"
            f"       actual:   {actual}\n"
            f"       path:     {dest}\n"
            "If you deliberately changed the pinned version, update the "
            "constant to the new hash in this script."
        )


def stage_python(src_zip: Path, dest_dir: Path) -> None:
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True)
    with zipfile.ZipFile(src_zip) as zf:
        zf.extractall(dest_dir)

    pths = list(dest_dir.glob("python*._pth"))
    if not pths:
        raise SystemExit(f"[fail] no python*._pth found in {dest_dir}")
    pth = pths[0]
    # Add '..' so python.exe at <app>\python\python.exe can import
    # labtracker from <app>\labtracker. Keep site.main() disabled to
    # match the embeddable default; we use no third-party packages.
    base = pth.read_text(encoding="utf-8").splitlines()
    lines: list[str] = []
    seen_dotdot = False
    for line in base:
        lines.append(line)
        if line.strip() == "..":
            seen_dotdot = True
    if not seen_dotdot:
        for i, line in enumerate(list(lines)):
            if line.strip() == ".":
                lines.insert(i + 1, "..")
                break
        else:
            lines.append("..")
    pth.write_text("\n".join(lines) + "\n", encoding="utf-8")


def stage_nssm(src_zip: Path, dest_dir: Path) -> None:
    with zipfile.ZipFile(src_zip) as zf:
        wanted = [
            n for n in zf.namelist()
            if n.endswith("win64/nssm.exe")
        ]
        if not wanted:
            raise SystemExit("[fail] no win64/nssm.exe in NSSM zip")
        src_name = wanted[0]
        data = zf.read(src_name)
    (dest_dir / "nssm.exe").write_bytes(data)


def stage_labtracker(dest_dir: Path) -> None:
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    shutil.copytree(
        ROOT / "labtracker",
        dest_dir,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )


def stage_docs(dest_dir: Path) -> None:
    for name in ("DEPLOY.md", "README.md"):
        shutil.copy2(ROOT / name, dest_dir / name)


def find_iscc() -> str:
    exe = shutil.which("ISCC")
    if exe:
        return exe
    local_appdata = os.environ.get("LOCALAPPDATA", "")
    candidates = [
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe",
    ]
    if local_appdata:
        candidates.append(os.path.join(local_appdata, r"Programs\Inno Setup 6\ISCC.exe"))
    for c in candidates:
        if Path(c).exists():
            return c
    raise SystemExit(
        "ISCC (Inno Setup Compiler) not found on PATH or at the standard "
        "install path. Install Inno Setup 6.2+ from "
        "https://jrsoftware.org/isdl.php and re-run."
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skip-cache", action="store_true",
                    help="Force re-download of Python embeddable and NSSM.")
    args = ap.parse_args()

    if sys.platform != "win32":
        print("[warn] build_installer.py runs ISCC, which is Windows only.")
        print("       Staging will succeed; the final ISCC step will be skipped.")

    version = read_version()
    print(f"[version] labtracker {version}")

    CACHE.mkdir(parents=True, exist_ok=True)
    py_zip  = CACHE / Path(PYTHON_EMBED_URL).name
    ns_zip  = CACHE / Path(NSSM_URL).name
    if args.skip_cache:
        for p in (py_zip, ns_zip):
            if p.exists(): p.unlink()

    fetch(PYTHON_EMBED_URL, py_zip, PYTHON_EMBED_SHA256, "Python embeddable")
    fetch(NSSM_URL,         ns_zip, NSSM_SHA256,         "NSSM")

    if PAYLOAD.exists():
        shutil.rmtree(PAYLOAD)
    PAYLOAD.mkdir(parents=True)

    print("[stage] python/")
    stage_python(py_zip, PAYLOAD / "python")
    print("[stage] labtracker/")
    stage_labtracker(PAYLOAD / "labtracker")
    print("[stage] nssm.exe")
    stage_nssm(ns_zip, PAYLOAD)
    print("[stage] docs")
    stage_docs(PAYLOAD)

    if sys.platform != "win32":
        print(f"[done] Staged at {PAYLOAD}. Run on Windows to produce the .exe.")
        return 0

    iscc = find_iscc()
    print(f"[iscc] {iscc}")
    DIST.mkdir(parents=True, exist_ok=True)
    cmd = [
        iscc,
        f"/DAppVersion={version}",
        str(INSTALLER_DIR / "installer.iss"),
    ]
    print("[iscc]", " ".join(cmd))
    result = subprocess.run(cmd, cwd=INSTALLER_DIR)
    if result.returncode != 0:
        return result.returncode

    out = DIST / f"LabTrackerSetup-{version}.exe"
    if not out.exists():
        print(f"[warn] expected {out} but it was not produced.", file=sys.stderr)
        return 3
    size = out.stat().st_size
    print()
    print(f"[done] Built {out}")
    print(f"       Size   {size:,} bytes")
    print(f"       SHA256 {sha256_of(out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
