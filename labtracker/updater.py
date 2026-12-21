"""Remote update: office PCs fetch versioned release zips from a Drive
folder, the admin reviews what's coming in, and clicks Apply.

Design (same spirit as the earlier git-pull design, different mechanics)
-----------------------------------------------------------------------
Pull. The office PC reaches *out* to Google Drive — the practice LAN
never has to accept inbound connections.

Admin-triggered. No nightly cron: a bad release at 2am would lock the
office out at 8am. Admin clicks "Check for updates", sees the version
and notes, and clicks "Apply". Rollback restores the most recent
backup folder.

No PHI in the update channel. `data/` (SQLite DB, backups,
secrets.json) is never touched by apply or rollback. Only the
`labtracker/` package code changes.

Integrity. Each release lists its SHA-256 in the manifest. The updater
refuses to apply a zip whose bytes don't match.

Trust boundary
--------------
    HTTPS to Drive + the service account's read-only scope + the
    owner's control of the release folder + SHA-256 in the manifest.

The maintainer is the only one who can write to the release folder;
each office's service account is read-only.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import shutil
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Optional

from . import __version__

log = logging.getLogger("labtracker.updater")


class UpdaterError(Exception):
    """Any failure from a check / apply / rollback."""


# ----- Paths -----

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_DIR = Path(__file__).resolve().parent
RESTART_MARKER = REPO_ROOT / ".restart-pending"
MANIFEST_NAME = "releases.json"


# ----- State -----

_STATE_FILE = "updater_state.json"
K_LAST_CHECK = "last_check_at"
K_LAST_CHECK_RESULT = "last_check_result"
K_LATEST_SEEN = "latest_version_seen"
K_AVAILABLE = "update_available"
K_PENDING_RELEASE = "pending_release"
K_LAST_APPLY = "last_apply_at"
K_LAST_APPLY_RESULT = "last_apply_result"
K_PREVIOUS_VERSION = "previous_version"


def _state_path(data_dir: Path) -> Path:
    return Path(data_dir) / _STATE_FILE


def _read_state(data_dir: Path) -> dict:
    p = _state_path(data_dir)
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(data_dir: Path, state: dict) -> None:
    p = _state_path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(p)


def _utc_iso() -> str:
    return (
        dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0, tzinfo=None)
        .isoformat()
        + "Z"
    )


# ----- Version comparison -----

def _parse_version(s: str) -> tuple[int, ...]:
    s = str(s or "").strip().lstrip("v")
    parts = []
    for part in s.split("."):
        head = ""
        for ch in part:
            if ch.isdigit():
                head += ch
            else:
                break
        parts.append(int(head) if head else -1)
    return tuple(parts) if parts else (0,)


def is_newer(candidate: str, current: str) -> bool:
    try:
        return _parse_version(candidate) > _parse_version(current)
    except Exception:
        return False


# ----- Config helpers -----

def _updater_cfg(config) -> dict:
    """Pull [updater] block out of Config (dataclass or dict) as a plain dict."""
    up = getattr(config, "updater", None)
    if up is None and isinstance(config, dict):
        up = config.get("updater")
    if up is None:
        return {}
    if isinstance(up, dict):
        return dict(up)
    # Dataclass or plain object: pull known fields off.
    keys = (
        "drive_folder_id", "channel", "auto_check", "check_interval_hours",
        "auto_apply", "keep_backups", "backup_dir",
    )
    return {k: getattr(up, k, None) for k in keys if getattr(up, k, None) is not None}


def _folder_id(config) -> Optional[str]:
    return _updater_cfg(config).get("drive_folder_id") or None


def _channel(config) -> str:
    return _updater_cfg(config).get("channel") or "stable"


def _service_account_path(config) -> Optional[str]:
    """Where the service account JSON file lives. Set via Setup -> Google."""
    g = getattr(config, "google", None)
    if g is None:
        return None
    return getattr(g, "service_account_path", None) or None


def _configured(config) -> tuple[bool, Optional[str]]:
    """(ok, reason_if_not_ok). Used by status() and gating checks."""
    if not _folder_id(config):
        return False, "No release folder ID in config [updater].drive_folder_id."
    sa = _service_account_path(config)
    if not sa:
        return False, "No Google service account yet. Paste one in Setup → Google."
    if not Path(sa).is_file():
        return False, f"Service account JSON missing on disk: {sa}"
    return True, None


# ----- Drive client (lazy, so a broken install can still render Setup) -----

def _client(config, *, scope: Optional[str] = None):
    try:
        from .drive_client import DriveClient, SCOPE_READONLY
    except ImportError as e:
        raise UpdaterError(
            "PyJWT[crypto] isn't installed on this PC. "
            "Run: pip install -r requirements.txt"
        ) from e
    sa = _service_account_path(config)
    if not sa:
        raise UpdaterError("No Google service account configured.")
    try:
        return DriveClient(sa, scope=scope or SCOPE_READONLY)
    except Exception as e:
        raise UpdaterError(f"Can't initialise Drive client: {e}") from e


# ----- status() -----

def status(config=None) -> dict:
    """What the Setup page's Software block shows. Never raises; failures
    surface as `configured=False` with a reason."""
    restart_pending = RESTART_MARKER.is_file()
    if config is None:
        # Legacy call shape from older web.py; most callers will pass config.
        return {
            "app_version": __version__,
            "source_kind": "drive",
            "source_label": "Google Drive release folder",
            "configured": False,
            "not_configured_reason": "Updater not initialised.",
            "restart_pending": restart_pending,
            "last_check_at": None,
            "last_check_result": None,
            "last_apply_at": None,
            "last_apply_version": None,
            "channel": "stable",
        }

    ok, reason = _configured(config)
    data_dir = Path(getattr(config, "data_dir", "data"))
    state = _read_state(data_dir)
    folder_id = _folder_id(config) or ""
    channel = _channel(config)

    short = folder_id[:6] + "…" + folder_id[-4:] if len(folder_id) > 14 else folder_id
    src_label = (
        f"Google Drive · folder {short} · channel {channel}"
        if folder_id
        else "Google Drive (no folder configured)"
    )

    return {
        "app_version": __version__,
        "source_kind": "drive",
        "source_label": src_label,
        "configured": ok,
        "not_configured_reason": reason,
        "restart_pending": restart_pending,
        "last_check_at": state.get(K_LAST_CHECK),
        "last_check_result": state.get(K_LAST_CHECK_RESULT),
        "last_apply_at": state.get(K_LAST_APPLY),
        "last_apply_version": state.get(K_PREVIOUS_VERSION),
        "channel": channel,
    }


# ----- check_for_updates() -----

def check_for_updates(config) -> dict:
    """Fetch releases.json from Drive; compare its top entry on this
    channel to the running version. Updates updater_state.json."""
    data_dir = Path(getattr(config, "data_dir", "data"))
    channel = _channel(config)
    now_iso = _utc_iso()
    state = _read_state(data_dir)
    state[K_LAST_CHECK] = now_iso

    ok, reason = _configured(config)
    if not ok:
        state[K_LAST_CHECK_RESULT] = f"error: {reason}"
        _write_state(data_dir, state)
        raise UpdaterError(reason or "Updater not configured.")

    folder_id = _folder_id(config)
    try:
        client = _client(config)
        meta = client.find_file_by_name(folder_id, MANIFEST_NAME)
        if not meta:
            raise UpdaterError(
                f"{MANIFEST_NAME} not found in release folder. "
                "Upload releases.json to the release folder on Drive."
            )
        raw = client.download_file(meta["id"])
        manifest = json.loads(raw.decode("utf-8"))
    except UpdaterError:
        state[K_LAST_CHECK_RESULT] = "error: Drive"
        _write_state(data_dir, state)
        raise
    except Exception as e:
        state[K_LAST_CHECK_RESULT] = f"error: {e!r}"
        _write_state(data_dir, state)
        raise UpdaterError(f"Fetch manifest failed: {e!r}") from e

    releases = (manifest.get("channels") or {}).get(channel) or []
    if not releases:
        state[K_LAST_CHECK_RESULT] = f"error: no releases on channel '{channel}'"
        _write_state(data_dir, state)
        raise UpdaterError(
            f"No releases on channel '{channel}' in {MANIFEST_NAME}."
        )

    latest = releases[0]
    if "version" not in latest or "zip_name" not in latest or "sha256" not in latest:
        state[K_LAST_CHECK_RESULT] = "error: malformed release entry"
        _write_state(data_dir, state)
        raise UpdaterError(
            "Top release entry is missing version/zip_name/sha256."
        )

    available = is_newer(latest["version"], __version__)
    state[K_LAST_CHECK_RESULT] = "ok"
    state[K_LATEST_SEEN] = latest["version"]
    state[K_AVAILABLE] = available
    state[K_PENDING_RELEASE] = latest if available else None
    _write_state(data_dir, state)

    return {
        "available": available,
        "current": __version__,
        "latest": latest["version"],
        "channel": channel,
        "release": latest if available else None,
        "checked_at": now_iso,
    }


# ----- apply_update() -----

def _validate_zip(zp: Path) -> None:
    if not zipfile.is_zipfile(zp):
        raise UpdaterError(f"Not a zip file: {zp}")
    with zipfile.ZipFile(zp) as zf:
        names = zf.namelist()
        has_pkg = any(n.startswith("labtracker/") for n in names)
        has_init = any(
            n == "labtracker/__init__.py"
            or n.endswith("/labtracker/__init__.py")
            for n in names
        )
        if not has_pkg:
            raise UpdaterError("Zip has no top-level labtracker/ directory.")
        if not has_init:
            raise UpdaterError("Zip is missing labtracker/__init__.py.")
        for n in names:
            if n.startswith("/") or ".." in Path(n).parts:
                raise UpdaterError(f"Unsafe path inside zip: {n}")


def _backup_dir(config) -> Path:
    bd = _updater_cfg(config).get("backup_dir")
    if bd:
        return Path(bd)
    return Path(getattr(config, "data_dir", "data")) / "backups" / "labtracker"


def _prune_backups(bd: Path, keep: int) -> None:
    if not bd.exists():
        return
    items = sorted(
        (p for p in bd.iterdir() if p.is_dir() and p.name.startswith("labtracker-")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in items[keep:]:
        shutil.rmtree(old, ignore_errors=True)


def apply_update(config) -> dict:
    """Download the pending release (or re-check first), verify SHA-256,
    swap the labtracker/ package, and write the restart marker. The
    current process does not exit here — call schedule_restart() when
    you're ready."""
    data_dir = Path(getattr(config, "data_dir", "data"))
    state = _read_state(data_dir)
    release = state.get(K_PENDING_RELEASE)
    if not release:
        info = check_for_updates(config)
        release = info.get("release") if info.get("available") else None
    if not release:
        raise UpdaterError("No pending update. Click Check for updates first.")

    ok, reason = _configured(config)
    if not ok:
        raise UpdaterError(reason or "Updater not configured.")

    folder_id = _folder_id(config)
    client = _client(config)
    zip_name = release["zip_name"]
    want_sha = str(release["sha256"]).lower().strip()
    new_version = release["version"]

    # Fetch the zip
    meta = client.find_file_by_name(folder_id, zip_name)
    if not meta:
        raise UpdaterError(
            f"Release zip {zip_name!r} not found in the release folder."
        )
    data = client.download_file(meta["id"])
    got_sha = hashlib.sha256(data).hexdigest()
    if got_sha != want_sha:
        raise UpdaterError(
            f"SHA-256 mismatch for {zip_name}: "
            f"expected {want_sha}, got {got_sha}"
        )

    # Save to disk so we can zipfile-validate and extract it
    updates_dir = data_dir / "updates"
    updates_dir.mkdir(parents=True, exist_ok=True)
    zip_path = updates_dir / zip_name
    tmp = zip_path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(zip_path)

    _validate_zip(zip_path)

    # Back up the current package
    bd = _backup_dir(config)
    bd.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = bd / f"labtracker-{__version__}-{stamp}"
    shutil.copytree(PACKAGE_DIR, backup)

    # Extract to a sibling dir and swap
    t = int(time.time())
    extract_root = REPO_ROOT / f".labtracker-new-{t}"
    extract_root.mkdir()
    swapped_old: Optional[Path] = None
    try:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(extract_root)
        new_pkg = extract_root / "labtracker"
        if not new_pkg.exists() or not (new_pkg / "__init__.py").exists():
            raise UpdaterError("Extracted zip has no labtracker/__init__.py.")
        swapped_old = REPO_ROOT / f".labtracker-old-{t}"
        PACKAGE_DIR.rename(swapped_old)
        try:
            new_pkg.rename(PACKAGE_DIR)
        except OSError as e:
            try:
                swapped_old.rename(PACKAGE_DIR)
            except OSError:
                pass
            raise UpdaterError(f"Install failed: {e!r}") from e
        shutil.rmtree(swapped_old, ignore_errors=True)
        swapped_old = None
    finally:
        shutil.rmtree(extract_root, ignore_errors=True)
        if swapped_old and swapped_old.exists():
            if not PACKAGE_DIR.exists():
                try:
                    swapped_old.rename(PACKAGE_DIR)
                except OSError:
                    log.exception("Could not restore labtracker package!")

    keep = int(_updater_cfg(config).get("keep_backups", 3))
    _prune_backups(bd, keep=keep)

    applied_at = _utc_iso()
    state[K_LAST_APPLY] = applied_at
    state[K_LAST_APPLY_RESULT] = "ok"
    state[K_PREVIOUS_VERSION] = __version__
    state[K_LATEST_SEEN] = new_version
    state[K_AVAILABLE] = False
    state[K_PENDING_RELEASE] = None
    _write_state(data_dir, state)

    try:
        RESTART_MARKER.write_text(
            f"{applied_at} update: {__version__} -> {new_version}\n",
            encoding="utf-8",
        )
    except OSError:
        pass

    return {
        "ok": True,
        "before": __version__,
        "after": new_version,
        "backup": str(backup),
        "applied_at": applied_at,
    }


# ----- rollback -----

def list_backups(config) -> list[str]:
    bd = _backup_dir(config)
    if not bd.exists():
        return []
    items = sorted(
        (p for p in bd.iterdir() if p.is_dir() and p.name.startswith("labtracker-")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return [p.name for p in items]


def rollback(config, backup_name: Optional[str] = None) -> dict:
    bd = _backup_dir(config)
    names = list_backups(config)
    if not names:
        raise UpdaterError("No backups to roll back to.")
    target_name = backup_name or names[0]
    if target_name not in names:
        raise UpdaterError(f"No backup named {target_name!r}.")
    target = bd / target_name

    t = int(time.time())
    aside = REPO_ROOT / f".labtracker-rb-{t}"
    PACKAGE_DIR.rename(aside)
    try:
        shutil.copytree(target, PACKAGE_DIR)
    except Exception:
        if PACKAGE_DIR.exists():
            shutil.rmtree(PACKAGE_DIR, ignore_errors=True)
        aside.rename(PACKAGE_DIR)
        raise
    shutil.rmtree(aside, ignore_errors=True)

    data_dir = Path(getattr(config, "data_dir", "data"))
    state = _read_state(data_dir)
    state[K_LAST_APPLY] = _utc_iso()
    state[K_LAST_APPLY_RESULT] = f"rollback: {target_name}"
    _write_state(data_dir, state)

    try:
        RESTART_MARKER.write_text(f"{_utc_iso()} rollback to {target_name}\n", encoding="utf-8")
    except OSError:
        pass

    return {"ok": True, "restored_from": target_name}


# ----- Restart signalling (same shape as before) -----

def schedule_restart(delay_sec: float = 1.5) -> None:
    """Flush the current HTTP response, then exit. Supervisor restarts us."""
    try:
        RESTART_MARKER.write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        pass

    def _exit() -> None:
        time.sleep(delay_sec)
        os._exit(0)

    threading.Thread(target=_exit, daemon=True).start()


def clear_restart_marker() -> None:
    try:
        RESTART_MARKER.unlink(missing_ok=True)
    except OSError:
        pass


# ----- Background poller (optional; opt in via [updater].auto_check) -----

class UpdatePoller(threading.Thread):
    daemon = True

    def __init__(self, config, interval_hours: float = 24.0):
        super().__init__(name="labtracker-updater-poller")
        self.config = config
        self.interval = max(1.0, float(interval_hours)) * 3600.0
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        # Stagger initial check so many offices don't hit Drive together.
        if self._stop.wait(60.0 + (os.getpid() % 300)):
            return
        while not self._stop.is_set():
            try:
                check_for_updates(self.config)
            except UpdaterError as e:
                log.warning("Update check failed: %s", e)
            except Exception:
                log.exception("Unexpected error in update poller")
            if self._stop.wait(self.interval):
                return
