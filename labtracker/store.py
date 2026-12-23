"""SQLite store for lab cases and their history. Pure stdlib."""
import datetime as dt
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .config import STATUSES

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    case_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    pat_num         INTEGER NOT NULL,
    patient_name    TEXT NOT NULL,
    chart_num       TEXT,
    tooth_or_arch   TEXT NOT NULL,
    procedure_code  TEXT,
    procedure_desc  TEXT,
    proc_num        INTEGER,
    restoration     TEXT NOT NULL,
    material        TEXT,
    shade           TEXT,
    due_date        TEXT,
    status          TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    created_by      TEXT,
    delivered_at    TEXT,
    notes           TEXT
);

CREATE TABLE IF NOT EXISTS case_events (
    event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    status_from TEXT,
    status_to   TEXT,
    at          TEXT NOT NULL,
    by_ws       TEXT,
    note        TEXT,
    FOREIGN KEY (case_id) REFERENCES cases(case_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_cases_status  ON cases(status);
CREATE INDEX IF NOT EXISTS idx_cases_due     ON cases(due_date);
CREATE INDEX IF NOT EXISTS idx_events_caseid ON case_events(case_id);

CREATE TABLE IF NOT EXISTS sync_state (
    key         TEXT PRIMARY KEY,
    value       TEXT
);

CREATE TABLE IF NOT EXISTS od_users (
    user_num          INTEGER PRIMARY KEY,
    user_name         TEXT NOT NULL,
    fname             TEXT,
    lname             TEXT,
    display_name      TEXT NOT NULL,
    is_hidden         INTEGER NOT NULL DEFAULT 0,
    last_refreshed_at TEXT NOT NULL
);

-- Extra OD ProcNums that belong to the same LabTracker case (e.g., the
-- individual units of a bridge). The case's own cases.proc_num is the
-- "primary" ProcNum; this table lists the rest, so the sync's dup check
-- recognizes them on re-pulls and won't resurrect them as new cases.
CREATE TABLE IF NOT EXISTS case_proc_links (
    proc_num INTEGER PRIMARY KEY,
    case_id  INTEGER NOT NULL,
    FOREIGN KEY (case_id) REFERENCES cases(case_id) ON DELETE CASCADE
);
"""


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _migrate(conn: sqlite3.Connection) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(cases)")}
    for name, ddl in (
        ("procedure_code",  "ALTER TABLE cases ADD COLUMN procedure_code TEXT"),
        ("procedure_desc",  "ALTER TABLE cases ADD COLUMN procedure_desc TEXT"),
        ("proc_num",        "ALTER TABLE cases ADD COLUMN proc_num INTEGER"),
        ("source",          "ALTER TABLE cases ADD COLUMN source TEXT DEFAULT 'manual'"),
        ("material_detail", "ALTER TABLE cases ADD COLUMN material_detail TEXT"),
        ("category_key",    "ALTER TABLE cases ADD COLUMN category_key TEXT"),
        ("lab_type",        "ALTER TABLE cases ADD COLUMN lab_type TEXT"),
    ):
        if name not in cols:
            conn.execute(ddl)

    event_cols = {r["name"] for r in conn.execute("PRAGMA table_info(case_events)")}
    for name, ddl in (
        ("user_num",  "ALTER TABLE case_events ADD COLUMN user_num INTEGER"),
        ("user_name", "ALTER TABLE case_events ADD COLUMN user_name TEXT"),
    ):
        if name not in event_cols:
            conn.execute(ddl)
    # Unique index on proc_num (where present) prevents duplicate auto-creates.
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_cases_procnum "
                 "ON cases(proc_num) WHERE proc_num IS NOT NULL")

    # Backfill category_key on legacy rows (added later), so the color-by-type coding works
    # for rows created before the restoration → category mapping existed.
    legacy_map = (
        ("crowns",          ("crown", "veneer", "inlay", "onlay")),
        ("bridges",         ("bridge",)),
        ("partials",        ("partial",)),
        ("dentures",        ("denture",)),
        ("occlusal_guards", ("guard", "night", "splint", "mouthguard")),
        ("stents",          ("stent",)),
        ("retainers",       ("retainer",)),
    )
    for row in conn.execute("SELECT case_id, restoration FROM cases WHERE category_key IS NULL"):
        rl = (row["restoration"] or "").lower()
        for key, needles in legacy_map:
            if any(n in rl for n in needles):
                conn.execute("UPDATE cases SET category_key = ? WHERE case_id = ?",
                             (key, row["case_id"]))
                break


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: the web layer serializes access through a lock.
    conn = sqlite3.connect(db_path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


@contextmanager
def tx(conn: sqlite3.Connection):
    conn.execute("BEGIN")
    try:
        yield
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def create_case(
    conn: sqlite3.Connection,
    *,
    pat_num: int,
    patient_name: str,
    chart_num: str | None,
    tooth_or_arch: str,
    restoration: str,
    material: str | None,
    shade: str | None,
    due_date: str | None,
    status: str,
    notes: str | None,
    by_ws: str | None,
    procedure_code: str | None = None,
    procedure_desc: str | None = None,
    proc_num: int | None = None,
    source: str = "manual",
    material_detail: str | None = None,
    category_key: str | None = None,
    lab_type: str | None = None,
    user_num: int | None = None,
    user_name: str | None = None,
) -> int:
    if status not in STATUSES:
        raise ValueError(f"unknown status: {status!r}")
    now = _now()
    with tx(conn):
        cur = conn.execute(
            """
            INSERT INTO cases (pat_num, patient_name, chart_num, tooth_or_arch,
                               procedure_code, procedure_desc, proc_num,
                               restoration, material, material_detail, category_key,
                               lab_type, shade, due_date, status,
                               created_at, created_by, notes, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (pat_num, patient_name, chart_num, tooth_or_arch,
             procedure_code, procedure_desc, proc_num,
             restoration, material, material_detail, category_key,
             lab_type, shade, due_date, status,
             now, user_name or by_ws, notes, source),
        )
        case_id = int(cur.lastrowid)
        proc_note = f" · {procedure_code}" if procedure_code else ""
        src_note = f" (from Open Dental)" if source == "od_sync" else ""
        conn.execute(
            "INSERT INTO case_events (case_id, kind, status_to, at, by_ws, user_num, "
            "user_name, note) VALUES (?, 'created', ?, ?, ?, ?, ?, ?)",
            (case_id, status, now, by_ws, user_num, user_name,
             f"Case created · {status}{proc_note}{src_note}"),
        )
    return case_id


def case_exists_for_proc(conn: sqlite3.Connection, proc_num: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM cases WHERE proc_num = ? "
        "UNION ALL SELECT 1 FROM case_proc_links WHERE proc_num = ?",
        (int(proc_num), int(proc_num)),
    ).fetchone()
    return row is not None


def delete_case(conn: sqlite3.Connection, case_id: int) -> None:
    with tx(conn):
        conn.execute("DELETE FROM cases WHERE case_id = ?", (int(case_id),))


# Fields a lab tech may change through the edit form. Identity fields (pat_num, patient_name,
# chart_num, proc_num, source, created_*) stay out — if those are wrong, delete and recreate.
EDITABLE_FIELDS = (
    "tooth_or_arch", "procedure_code", "procedure_desc",
    "restoration", "material", "material_detail", "category_key",
    "lab_type", "shade", "due_date", "notes", "status",
)


def update_case(
    conn: sqlite3.Connection,
    case_id: int,
    *,
    by_ws: str | None,
    note: str | None = None,
    user_num: int | None = None,
    user_name: str | None = None,
    **fields,
) -> list[str]:
    """Apply `fields` to a case; writes a case_events row naming what changed.

    Returns the list of column names that actually changed. Raises ValueError if `status`
    is not in STATUSES or if an unknown field is passed.
    """
    bad = set(fields) - set(EDITABLE_FIELDS)
    if bad:
        raise ValueError(f"not editable: {sorted(bad)!r}")
    if "status" in fields and fields["status"] not in STATUSES:
        raise ValueError(f"unknown status: {fields['status']!r}")

    row = get_case(conn, case_id)
    if row is None:
        raise ValueError(f"no such case: {case_id}")

    changed = []
    sets = []
    vals: list = []
    status_change: tuple[str, str] | None = None
    for col, new in fields.items():
        old = row[col] if col in row.keys() else None
        # Treat empty strings and None as the same for change detection.
        no = new or None
        oo = old or None
        if no == oo:
            continue
        changed.append(col)
        sets.append(f"{col} = ?")
        vals.append(new if new != "" else None)
        if col == "status":
            status_change = (str(old or ""), str(new))

    if not changed:
        return []

    # Delivered gets delivered_at stamped for the first time; un-delivering clears it.
    if status_change:
        _old, new_s = status_change
        if new_s == "Delivered" and not row["delivered_at"]:
            sets.append("delivered_at = ?"); vals.append(_now())
        elif new_s != "Delivered" and row["delivered_at"]:
            sets.append("delivered_at = ?"); vals.append(None)

    vals.append(int(case_id))
    now = _now()
    with tx(conn):
        conn.execute(f"UPDATE cases SET {', '.join(sets)} WHERE case_id = ?", vals)
        # Two event rows if status also changed: one 'edit', one 'status'. Keeps the history
        # readable instead of hiding the status move inside a generic edit entry.
        if status_change:
            old_s, new_s = status_change
            conn.execute(
                "INSERT INTO case_events (case_id, kind, status_from, status_to, at, by_ws, "
                "user_num, user_name, note) VALUES (?, 'status', ?, ?, ?, ?, ?, ?, ?)",
                (case_id, old_s, new_s, now, by_ws, user_num, user_name,
                 f"{old_s} → {new_s} (manual)"),
            )
        other = [c for c in changed if c != "status"]
        if other:
            default_note = "Edited: " + ", ".join(other)
            conn.execute(
                "INSERT INTO case_events (case_id, kind, at, by_ws, user_num, user_name, note) "
                "VALUES (?, 'edit', ?, ?, ?, ?, ?)",
                (case_id, now, by_ws, user_num, user_name, note or default_note),
            )
    return changed


def link_proc_nums(conn: sqlite3.Connection, case_id: int, proc_nums: list[int]) -> int:
    """Mark these ProcNums as belonging to `case_id` so the sync's dup check
    recognizes them on re-pulls. Returns # rows inserted (duplicates ignored)."""
    n = 0
    with tx(conn):
        for pn in proc_nums:
            try:
                pn = int(pn)
            except (TypeError, ValueError):
                continue
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO case_proc_links (proc_num, case_id) VALUES (?, ?)",
                    (pn, int(case_id)),
                )
                n += 1
            except sqlite3.IntegrityError:
                pass
    return n


def refresh_od_users(conn: sqlite3.Connection, users: list[dict]) -> int:
    """Upsert the OD user list into od_users. `users` rows must have UserNum,
    UserName, FName, LName (and optionally IsHidden). Returns # rows kept."""
    now = _now()
    kept = 0
    with tx(conn):
        for u in users:
            try:
                user_num = int(u.get("UserNum"))
            except (TypeError, ValueError):
                continue
            user_name = (u.get("UserName") or "").strip()
            fname = (u.get("FName") or "").strip() or None
            lname = (u.get("LName") or "").strip() or None
            if fname or lname:
                display = f"{fname or ''} {lname or ''}".strip()
            else:
                display = user_name or f"User {user_num}"
            is_hidden = 1 if str(u.get("IsHidden", "0")) in ("1", "true", "True") else 0
            conn.execute(
                "INSERT INTO od_users (user_num, user_name, fname, lname, display_name, "
                "is_hidden, last_refreshed_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(user_num) DO UPDATE SET "
                "  user_name = excluded.user_name, fname = excluded.fname, "
                "  lname = excluded.lname, display_name = excluded.display_name, "
                "  is_hidden = excluded.is_hidden, last_refreshed_at = excluded.last_refreshed_at",
                (user_num, user_name or display, fname, lname, display, is_hidden, now),
            )
            kept += 1
    return kept


def list_od_users_cached(conn: sqlite3.Connection, *, include_hidden: bool = False
                         ) -> list[sqlite3.Row]:
    sql = "SELECT * FROM od_users"
    if not include_hidden:
        sql += " WHERE is_hidden = 0"
    sql += " ORDER BY display_name"
    return list(conn.execute(sql))


def get_od_user(conn: sqlite3.Connection, user_num: int) -> sqlite3.Row | None:
    row = conn.execute("SELECT * FROM od_users WHERE user_num = ?",
                       (int(user_num),)).fetchone()
    return row


def od_users_last_refresh(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT MAX(last_refreshed_at) AS m FROM od_users").fetchone()
    return row["m"] if row and row["m"] else None


def get_sync_state(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM sync_state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_sync_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO sync_state (key, value) VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def get_case(conn: sqlite3.Connection, case_id: int) -> sqlite3.Row | None:
    row = conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
    return row


def list_events(conn: sqlite3.Connection, case_id: int) -> list[sqlite3.Row]:
    return list(conn.execute(
        "SELECT * FROM case_events WHERE case_id = ? ORDER BY event_id DESC",
        (case_id,),
    ))


def advance_status(conn: sqlite3.Connection, case_id: int, by_ws: str | None,
                   *, user_num: int | None = None, user_name: str | None = None) -> str:
    row = get_case(conn, case_id)
    if row is None:
        raise ValueError(f"no such case: {case_id}")
    i = STATUSES.index(row["status"])
    if i >= len(STATUSES) - 1:
        return row["status"]
    new_status = STATUSES[i + 1]
    now = _now()
    delivered_at = now if new_status == "Delivered" else row["delivered_at"]
    with tx(conn):
        conn.execute(
            "UPDATE cases SET status = ?, delivered_at = ? WHERE case_id = ?",
            (new_status, delivered_at, case_id),
        )
        conn.execute(
            "INSERT INTO case_events (case_id, kind, status_from, status_to, at, by_ws, "
            "user_num, user_name, note) VALUES (?, 'status', ?, ?, ?, ?, ?, ?, ?)",
            (case_id, row["status"], new_status, now, by_ws, user_num, user_name,
             f"{row['status']} → {new_status}"),
        )
    return new_status


def list_open_cases(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute(
        "SELECT * FROM cases WHERE status != 'Delivered' ORDER BY due_date IS NULL, due_date, case_id"
    ))


_SORT_FIELDS = {
    # key → (SQL expression, nulls_last clause for ASC)
    "due":      ("due_date",            "due_date IS NULL"),
    "patient":  ("patient_name",        "patient_name IS NULL OR patient_name = ''"),
    "category": ("category_key",        "category_key IS NULL OR category_key = ''"),
    "lab":      ("lab_type",            "lab_type IS NULL OR lab_type = ''"),
    # Status in workflow order (Impression=0 ... Delivered=last), not alphabetical.
    # Generates a CASE expression from STATUSES.
    "status":   ("_status_idx",         "status IS NULL"),
}


_DUE_RANGES = {"any", "today", "this_week", "next_7", "overdue"}


def list_cases(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    overdue: bool = False,
    today_iso: str | None = None,
    sort: str = "due",
    direction: str = "asc",
    category: str | None = None,
    lab_type: str | None = None,
    patient_search: str | None = None,
    due_range: str | None = None,
) -> list[sqlite3.Row]:
    """Filtered + sorted list for the list page.

    status: exact match (any status in STATUSES including 'Delivered'); when given, Delivered
        is NOT hidden, so "All" shows open cases only but "Delivered" shows delivered cases.
    overdue: only open cases past their due_date. Mutually meaningful with status=None.
    category: exact match against category_key (crowns, bridges, dentures, partials,
        occlusal_guards, stents, retainers). Independent from status/overdue; combines
        with them.
    sort: one of due | patient | category | status (default: due).
    direction: asc | desc (default: asc).
    """
    where = []
    args: list = []
    if overdue:
        where.append("status != 'Delivered' AND due_date IS NOT NULL AND due_date < ?")
        args.append(today_iso or dt.date.today().isoformat())
    elif status:
        if status not in STATUSES:
            raise ValueError(f"unknown status: {status!r}")
        where.append("status = ?")
        args.append(status)
    else:
        where.append("status != 'Delivered'")
    if category:
        where.append("category_key = ?")
        args.append(category)
    if lab_type in ("internal", "external"):
        where.append("lab_type = ?")
        args.append(lab_type)
    if patient_search:
        q = str(patient_search).strip()
        if q:
            where.append("(patient_name LIKE ? OR chart_num LIKE ?)")
            pat = f"%{q}%"
            args.append(pat)
            args.append(pat)
    if due_range in _DUE_RANGES and due_range != "any":
        today = today_iso or dt.date.today().isoformat()
        if due_range == "today":
            where.append("due_date = ?")
            args.append(today)
        elif due_range == "this_week":
            # Monday → Sunday containing today.
            d = dt.date.fromisoformat(today)
            monday = d - dt.timedelta(days=d.weekday())
            sunday = monday + dt.timedelta(days=6)
            where.append("due_date >= ? AND due_date <= ?")
            args.append(monday.isoformat()); args.append(sunday.isoformat())
        elif due_range == "next_7":
            end = (dt.date.fromisoformat(today) + dt.timedelta(days=7)).isoformat()
            where.append("due_date >= ? AND due_date <= ?")
            args.append(today); args.append(end)
        elif due_range == "overdue":
            where.append("status != 'Delivered' AND due_date IS NOT NULL AND due_date < ?")
            args.append(today)

    if sort not in _SORT_FIELDS:
        sort = "due"
    direction = "desc" if str(direction).lower() == "desc" else "asc"

    field, nulls_expr = _SORT_FIELDS[sort]
    if sort == "status":
        # Build a CASE that maps each status name to its STATUSES index, so the
        # ordering follows the workflow (Impression → ... → Delivered) and not
        # alphabetical.
        whens = " ".join(f"WHEN '{s}' THEN {i}" for i, s in enumerate(STATUSES))
        field_sql = f"CASE status {whens} ELSE 999 END"
    else:
        field_sql = field
    # Nulls last for ASC, nulls first for DESC. Secondary tiebreaker on
    # due_date so rows inside the same category/status still have a stable
    # chronological order.
    order_bits = []
    if direction == "asc":
        order_bits.append(f"({nulls_expr})")
        order_bits.append(f"{field_sql} ASC")
    else:
        order_bits.append(f"{field_sql} DESC")
    order_bits.append("due_date IS NULL")
    order_bits.append("due_date ASC")
    order_bits.append("case_id ASC")
    sql = (f"SELECT * FROM cases WHERE {' AND '.join(where)} "
           f"ORDER BY {', '.join(order_bits)}")
    return list(conn.execute(sql, args))


def cases_due_between(conn: sqlite3.Connection, start_iso: str, end_iso: str) -> list[sqlite3.Row]:
    return list(conn.execute(
        """SELECT * FROM cases
           WHERE status != 'Delivered' AND due_date IS NOT NULL
             AND due_date >= ? AND due_date <= ?
           ORDER BY due_date, case_id""",
        (start_iso, end_iso),
    ))


def overdue_cases(conn: sqlite3.Connection, today_iso: str) -> list[sqlite3.Row]:
    return list(conn.execute(
        """SELECT * FROM cases
           WHERE status != 'Delivered' AND due_date IS NOT NULL AND due_date < ?
           ORDER BY due_date, case_id""",
        (today_iso,),
    ))
