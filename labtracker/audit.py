"""Permanent, append-only, hash-chained CSV audit log.

One file per calendar month at:
    <data_dir>/audit/audit-YYYY-MM.csv

Alongside, a running-hash sidecar:
    <data_dir>/audit/audit-YYYY-MM.chain.txt     (just the last row's hash)

Every row ends in `prev_hash` = SHA-256 of the previous row's full CSV
line. Altering an earlier row breaks every hash after it, which the
`verify_chain` function detects. The sidecar lets you copy one short
hex string somewhere off-site weekly as an external tamper check.

Safety:
  - Append-only, fsync after every write, line-oriented so a mid-write
    crash loses at most the one in-flight row.
  - A single process-level lock serializes concurrent writes.
  - If the write fails (disk full, permission flip), the exception
    propagates — the caller decides whether to roll the triggering
    action back. The web layer refuses the action on failure so there
    is never a change in LabTracker without a matching audit row.

Pure stdlib.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import os
import threading
from pathlib import Path


FIELDS = (
    "timestamp",
    "user_num",
    "user_name",
    "source_ip",
    "event_type",
    "case_id",
    "patient",
    "from_status",
    "to_status",
    "details",
    "prev_hash",
)

_LOCK = threading.Lock()


def _now() -> str:
    return (
        dt.datetime.now(dt.timezone.utc)
        .replace(microsecond=0)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )


def _month_key(now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now(dt.timezone.utc)
    return now.strftime("%Y-%m")


def _audit_dir(data_dir: Path) -> Path:
    p = Path(data_dir) / "audit"
    p.mkdir(parents=True, exist_ok=True)
    return p


def current_month_path(data_dir: Path) -> Path:
    return _audit_dir(data_dir) / f"audit-{_month_key()}.csv"


def chain_file_path(data_dir: Path, month_key: str | None = None) -> Path:
    mk = month_key or _month_key()
    return _audit_dir(data_dir) / f"audit-{mk}.chain.txt"


def available_months(data_dir: Path) -> list[str]:
    """Month keys (YYYY-MM) for which an audit CSV exists, newest first."""
    out = []
    ad = Path(data_dir) / "audit"
    if not ad.is_dir():
        return out
    for p in ad.glob("audit-*.csv"):
        name = p.stem
        if name.startswith("audit-") and len(name) == len("audit-YYYY-MM"):
            out.append(name[len("audit-"):])
    return sorted(out, reverse=True)


def _hash_line(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def _last_prev_hash(csv_path: Path) -> str:
    """The prev_hash column of the last row in csv_path, or '' if empty."""
    if not csv_path.exists() or csv_path.stat().st_size == 0:
        return ""
    # Scan from the end for the last non-empty line.
    with csv_path.open("rb") as f:
        try:
            f.seek(-4096, os.SEEK_END)
        except OSError:
            f.seek(0)
        tail = f.read().decode("utf-8", errors="replace")
    lines = [ln for ln in tail.splitlines() if ln.strip()]
    if not lines:
        return ""
    last = lines[-1]
    # It must have exactly len(FIELDS) columns; use csv to parse.
    try:
        row = next(csv.reader(io.StringIO(last)))
    except StopIteration:
        return ""
    if len(row) != len(FIELDS):
        return ""
    return _hash_line(last)


def _format_row(row: dict) -> str:
    """Render one row as a single CSV line (no trailing newline)."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="")
    w.writerow([row.get(k, "") for k in FIELDS])
    return buf.getvalue()


def record(
    data_dir: Path | str,
    *,
    user_num: int | None,
    user_name: str | None,
    source_ip: str | None,
    event_type: str,
    case_id: int | str | None = None,
    patient: str | None = None,
    from_status: str | None = None,
    to_status: str | None = None,
    details: dict | str | None = None,
) -> str:
    """Append one audit row. Returns the row's SHA-256 (its hash).

    `details` may be a dict (JSON-encoded) or a string. `event_type` is
    free-form; conventions: case_create, case_edit, case_delete,
    status_change, sign_in, sign_switch, od_sync, update_apply,
    update_rollback.

    Raises on failure. Callers refuse the triggering action if this raises.
    """
    data_dir = Path(data_dir)
    csv_path = current_month_path(data_dir)
    chain_path = chain_file_path(data_dir)

    if isinstance(details, dict):
        details_text = json.dumps(details, separators=(",", ":"), sort_keys=True)
    else:
        details_text = str(details or "")

    row = {
        "timestamp":   _now(),
        "user_num":    "" if user_num is None else str(int(user_num)),
        "user_name":   user_name or "",
        "source_ip":   source_ip or "",
        "event_type":  event_type,
        "case_id":     "" if case_id is None else str(case_id),
        "patient":     patient or "",
        "from_status": from_status or "",
        "to_status":   to_status or "",
        "details":     details_text,
        "prev_hash":   "",  # filled in below
    }

    with _LOCK:
        header_needed = not csv_path.exists() or csv_path.stat().st_size == 0
        prev = _last_prev_hash(csv_path)
        row["prev_hash"] = prev
        line = _format_row(row)
        this_hash = _hash_line(line)
        with csv_path.open("a", encoding="utf-8", newline="") as f:
            if header_needed:
                f.write(",".join(FIELDS) + "\n")
            f.write(line + "\n")
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        # Sidecar: just the hash of the last row we wrote.
        try:
            chain_path.write_text(this_hash + "\n", encoding="utf-8")
        except OSError:
            pass

    return this_hash


def read(data_dir: Path | str, month_key: str | None = None, *, limit: int | None = None,
         user_num: int | str | None = None, case_id: int | str | None = None,
         event_type: str | None = None) -> list[dict]:
    """Return rows from the given month (default: current), newest first.

    Optional filters are simple equality matches against the stored string
    values. `limit` caps the number returned after filtering.
    """
    data_dir = Path(data_dir)
    mk = month_key or _month_key()
    csv_path = _audit_dir(data_dir) / f"audit-{mk}.csv"
    if not csv_path.exists():
        return []

    want_user = None if user_num is None else str(user_num)
    want_case = None if case_id is None else str(case_id)
    want_evt  = None if event_type is None else str(event_type)

    out: list[dict] = []
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if want_user is not None and row.get("user_num") != want_user:
                continue
            if want_case is not None and row.get("case_id") != want_case:
                continue
            if want_evt is not None and row.get("event_type") != want_evt:
                continue
            out.append(row)

    out.reverse()
    if limit is not None:
        out = out[:int(limit)]
    return out


def verify_chain(data_dir: Path | str, month_key: str | None = None) -> dict:
    """Replay the chain. Returns {ok, rows, first_broken_line (1-indexed or None),
    expected_prev, found_prev, last_hash}."""
    data_dir = Path(data_dir)
    mk = month_key or _month_key()
    csv_path = _audit_dir(data_dir) / f"audit-{mk}.csv"
    if not csv_path.exists():
        return {"ok": True, "rows": 0, "first_broken_line": None,
                "expected_prev": "", "found_prev": "", "last_hash": ""}

    expected_prev = ""
    last_hash = ""
    rows = 0
    with csv_path.open("r", encoding="utf-8") as f:
        # Read header
        header = f.readline()
        if not header:
            return {"ok": True, "rows": 0, "first_broken_line": None,
                    "expected_prev": "", "found_prev": "", "last_hash": ""}
        line_no = 1  # header is line 1
        for raw in f:
            line_no += 1
            line = raw.rstrip("\r\n")
            if not line:
                continue
            try:
                row = next(csv.reader(io.StringIO(line)))
            except StopIteration:
                continue
            if len(row) != len(FIELDS):
                return {"ok": False, "rows": rows, "first_broken_line": line_no,
                        "expected_prev": expected_prev, "found_prev": "",
                        "last_hash": last_hash}
            found_prev = row[FIELDS.index("prev_hash")]
            if found_prev != expected_prev:
                return {"ok": False, "rows": rows, "first_broken_line": line_no,
                        "expected_prev": expected_prev, "found_prev": found_prev,
                        "last_hash": last_hash}
            last_hash = _hash_line(line)
            expected_prev = last_hash
            rows += 1

    return {"ok": True, "rows": rows, "first_broken_line": None,
            "expected_prev": expected_prev, "found_prev": expected_prev,
            "last_hash": last_hash}
