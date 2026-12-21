"""Per-office secrets, editable through the Setup page.

Stored as JSON at {data_dir}/secrets.json. Not checked into source control. On Windows,
protect the containing folder with ACLs (see HIPAA.md). On Linux, this file is written
0o600.

In prod the right place for these is DPAPI (same as SquareOpenDentalBridge). For dev and
the MVP, a local JSON file keeps setup trivial for a small office admin and still keeps
the secrets out of config.toml (which is shipped with the app).
"""
import json
import os
import tempfile
from pathlib import Path
from typing import Any


_FILENAME = "secrets.json"


def path_for(data_dir: Path) -> Path:
    return Path(data_dir) / _FILENAME


def load(data_dir: Path) -> dict[str, Any]:
    p = path_for(data_dir)
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(data_dir: Path, data: dict[str, Any]) -> None:
    p = path_for(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    # Atomic write: temp file in same folder, then os.replace.
    fd, tmp_name = tempfile.mkstemp(prefix=".secrets.", suffix=".json", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
        if os.name != "nt":
            os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, p)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def update(data_dir: Path, patch: dict[str, Any]) -> dict[str, Any]:
    """Merge `patch` into the current secrets (None values delete the key)."""
    current = load(data_dir)
    for k, v in patch.items():
        if v is None:
            current.pop(k, None)
        else:
            current[k] = v
    save(data_dir, current)
    return current
