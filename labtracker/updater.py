"""Remote update: office PCs fetch versioned release zips from a public
URL (typically a Google Drive "anyone with the link" file), verify
SHA-256 against a manifest, and swap the new package in.

Design
------
Pull. The office PC reaches *out* over plain HTTPS — the practice LAN
never has to accept inbound connections.

Admin-triggered. No nightly cron by default: a bad release at 2am
would lock the office out at 8am. Admin clicks "Check for updates",
sees the version and notes, and clicks "Apply". Rollback restores the
most recent backup folder.

No PHI in the update channel. `data/` (SQLite DB, backups,
secrets.json) is never touched by apply or rollback. Only the
`labtracker/` package code changes.

Integrity. Each release lists its SHA-256 in the manifest. The updater
refuses to apply a zip whose bytes don't match.

Trust boundary
--------------
    HTTPS to the manifest + download hosts
    + hard-to-guess shareable URL (Drive's anyone-with-link is a secret)
    + SHA-256 of each zip in the manifest.

The maintainer is the only one who can put a release in the folder;
the shareable URL is treated like a password and never pasted into
public channels.

Stdlib only.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import logging
import os
import re
import shutil
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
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
    keys = (
        "manifest_url", "channel", "auto_check", "check_interval_hours",
        "auto_apply", "keep_backups", "backup_dir",
    )
    return {k: getattr(up, k, None) for k in keys if getattr(up, k, None) is not None}


def _manifest_url(config) -> Optional[str]:
    return _updater_cfg(config).get("manifest_url") or None


def _channel(config) -> str:
    return _updater_cfg(config).get("channel") or "stable"


def _configured(config) -> tuple[bool, Optional[str]]:
    """(ok, reason_if_not_ok). status() + gating checks use this."""
    if not _manifest_url(config):
        return False, "No [updater].manifest_url in config.toml."
    return True, None


# ----- HTTPS fetch -----

_USER_AGENT = f"LabTracker-Updater/{__version__}"


def _http_get(url: str, *, timeout: float = 60.0) -> tuple[bytes, dict]:
    """GET `url`, return (body_bytes, response_headers)."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/json, application/octet-stream, text/plain;q=0.9, */*;q=0.8",
        },
    )
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        raise UpdaterError(f"HTTP {e.code} fetching {url}: {e.reason}") from e
    except (urllib.error.URLError, OSError) as e:
        raise UpdaterError(f"Network error fetching {url}: {e}") from e


_DRIVE_CONFIRM_RE = re.compile(
    r'href="(/uc\?export=download[^"]*confirm=[^"]+)"',
    re.IGNORECASE,
)


def _follow_drive_confirm(body: bytes, original_url: str) -> Optional[str]:
    """Google Drive returns an HTML interstitial for large downloads. Parse the
    confirm link out and build an absolute URL, or return None if not an
    interstitial."""
    text = body[:65536].decode("utf-8", errors="replace")
    m = _DRIVE_CONFIRM_RE.search(text)
    if not m:
        return None
    rel = m.group(1).replace("&amp;", "&")
    return urllib.parse.urljoin(original_url, rel)


def _download_release_bytes(url: str) -> bytes:
    """Download a release zip. Handles Drive's "are you sure?" interstitial."""
    body, headers = _http_get(url, timeout=300.0)
    ct = (headers.get("Content-Type") or "").lower()
    if "text/html" in ct and len(body) < 500_000:
        follow = _follow_drive_confirm(body, url)
        if follow:
            body, headers = _http_get(follow, timeout=300.0)
    return body


# ----- status() -----

def status(config=None) -> dict:
    """What the Setup page's Software block shows. Never raises; failures
    surface as `configured=False` with a reason."""
    restart_pending = RESTART_MARKER.is_file()
    if config is None:
        return {
            "app_version": __version__,
            "source_kind": "url",
            "source_label": "Public HTTPS release manifest",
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
    url = _manifest_url(config) or ""
    channel = _channel(config)

    # Short-render the URL so the Setup page doesn't leak the whole secret-ish
    # share link on every page load. Show scheme + host + ellipsis + last 8 chars.
    if url:
        try:
            parsed = urllib.parse.urlparse(url)
            tail = url[-8:] if len(url) > 32 else ""
            short = f"{parsed.scheme}://{parsed.netloc}/…{tail}"
        except Exception:
            short = url
        src_label = f"HTTPS · {short} · channel {channel}"
    else:
        src_label = "No manifest URL configured"

    return {
        "app_version": __version__,
        "source_kind": "url",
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
    """Fetch the release manifest and compare its latest entry on this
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

    url = _manifest_url(config)
    try:
        body, _ = _http_get(url, timeout=60.0)
        manifest = json.loads(body.decode("utf-8"))
    except UpdaterError:
        state[K_LAST_CHECK_RESULT] = "error: fetch manifest"
        _write_state(data_dir, state)
        raise
    except json.JSONDecodeError as e:
        state[K_LAST_CHECK_RESULT] = f"error: manifest is not JSON: {e}"
        _write_state(data_dir, state)
        raise UpdaterError(
            f"Manifest at {url} is not valid JSON: {e}"
        ) from e

    releases = (manifest.get("channels") or {}).get(channel) or []
    if not releases:
        state[K_LAST_CHECK_RESULT] = f"error: no releases on channel '{channel}'"
        _write_state(data_dir, state)
        raise UpdaterError(f"No releases on channel '{channel}' in manifest.")

    latest = releases[0]
    for req in ("version", "url", "sha256"):
        if not latest.get(req):
            state[K_LAST_CHECK_RESULT] = f"error: release missing '{req}'"
            _write_state(data_dir, state)
            raise UpdaterError(
                f"Top release entry missing required field {req!r}."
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
    current process does not exit here — call schedule_restart()."""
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

    url = release["url"]
    want_sha = str(release["sha256"]).lower().strip()
    new_version = release["version"]

    data = _download_release_bytes(url)
    got_sha = hashlib.sha256(data).hexdigest()
    if got_sha != want_sha:
        raise UpdaterError(
            f"SHA-256 mismatch for v{new_version}: "
            f"expected {want_sha}, got {got_sha}. "
            "Someone may have replaced the file on the host, or the download was truncated."
        )

    # Save to disk so we can zipfile-validate and extract
    updates_dir = data_dir / "updates"
    updates_dir.mkdir(parents=True, exist_ok=True)
    zip_path = updates_dir / f"labtracker-{new_version}.zip"
    tmp = zip_path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(zip_path)

    _validate_zip(zip_path)

    # Back up current package
    bd = _backup_dir(config)
    bd.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = bd / f"labtracker-{__version__}-{stamp}"
    shutil.copytree(PACKAGE_DIR, backup)

    # Extract into a sibling, then swap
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
        RESTART_MARKER.write_text(
            f"{_utc_iso()} rollback to {target_name}\n", encoding="utf-8"
        )
    except OSError:
        pass

    return {"ok": True, "restored_from": target_name}


# ----- Restart signalling (unchanged interface) -----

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


# ----- Background poller (opt-in) -----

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
