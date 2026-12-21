"""Open Dental → LabTracker poller.

On a schedule, asks OD for procedures with ProcStatus = Complete (2) whose ADA code belongs
to one of the categories the practice has enabled in [sync.categories]. Each new ProcNum
becomes a lab case at "Impression" status with a sensible default restoration and due date;
duplicates (same ProcNum) are skipped by a UNIQUE index.

Design notes:
- Cursor is a UTC ISO timestamp stored in sync_state. On the first run it starts at
  `now - lookback_days` so you don't drag in the whole practice history.
- One OD query batches by ProcCode IN (...) and DateTStamp > cursor; patients come back in
  a second batched query so names don't require 1 round-trip per case.
- A failed poll logs and keeps the old cursor; the next poll retries the same window.
"""
import datetime as dt
import logging
import sqlite3
import threading
import time
from dataclasses import dataclass

from . import opendental_client as odc
from . import procedure_catalog as cat
from . import store
from .config import Config

log = logging.getLogger("labtracker.sync")

LAST_SEEN_KEY = "od_last_dtstamp"
LAST_RUN_KEY = "od_last_run_at"
LAST_RESULT_KEY = "od_last_result"


@dataclass
class PollResult:
    scanned: int
    created: int
    skipped_dup: int
    skipped_unmapped: int
    error: str | None = None


def _now_sql() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _initial_cursor(lookback_days: int) -> str:
    start = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=lookback_days)
    return start.strftime("%Y-%m-%d %H:%M:%S")


def _patients_by_patnum(cfg: Config, pat_nums: list[int]) -> dict[int, dict]:
    """One batched patient-name lookup for all PatNums in this poll."""
    if not pat_nums:
        return {}
    ids = ",".join(str(int(x)) for x in sorted(set(pat_nums)))
    sql = (f"SELECT PatNum, LName, FName, ChartNumber FROM patient WHERE PatNum IN ({ids})")
    out: dict[int, dict] = {}
    for r in odc.query(cfg.opendental, sql):
        out[int(r["PatNum"])] = r
    return out


def _due_date(cap_days: int, next_apt_iso: str | None) -> str:
    """min(today + cap_days, next_apt_iso) — whichever comes first."""
    today = dt.date.today()
    cap = today + dt.timedelta(days=cap_days)
    if not next_apt_iso:
        return cap.isoformat()
    try:
        apt = dt.date.fromisoformat(next_apt_iso[:10])
    except ValueError:
        return cap.isoformat()
    if apt < today:  # a stale appointment that's somehow already past — ignore it
        return cap.isoformat()
    return min(cap, apt).isoformat()


def poll_once(cfg: Config, conn: sqlite3.Connection, conn_lock: threading.Lock) -> PollResult:
    enabled = cfg.sync.enabled_keys
    if not enabled:
        return PollResult(0, 0, 0, 0, error="no categories enabled in [sync.categories]")
    codes = cat.all_enabled_codes(enabled)
    if not codes:
        return PollResult(0, 0, 0, 0, error="no ADA codes for enabled categories")

    with conn_lock:
        cursor = store.get_sync_state(conn, LAST_SEEN_KEY) or _initial_cursor(cfg.sync.lookback_days)

    # Single IN-list; keep query under OD's SQL size limits — 500+ codes is still fine.
    code_list = ",".join(f"'{c}'" for c in codes)
    sql = (
        f"SELECT pl.ProcNum, pl.PatNum, pl.ProcDate, pl.DateTStamp, "
        f"       pl.ToothNum, pl.Surf, pc.ProcCode, pc.Descript, pc.AbbrDesc "
        f"FROM procedurelog pl "
        f"JOIN procedurecode pc ON pc.CodeNum = pl.CodeNum "
        f"WHERE pl.ProcStatus = 2 AND pc.ProcCode IN ({code_list}) "
        f"  AND pl.DateTStamp > '{cursor}' "
        f"ORDER BY pl.DateTStamp, pl.ProcNum"
    )

    try:
        rows = odc.query(cfg.opendental, sql)
    except odc.ODError as e:
        log.warning("poll failed: %s", e)
        with conn_lock:
            store.set_sync_state(conn, LAST_RUN_KEY, _now_sql())
            store.set_sync_state(conn, LAST_RESULT_KEY, f"error: {e}")
        return PollResult(0, 0, 0, 0, error=str(e))

    pat_nums = [int(r["PatNum"]) for r in rows]
    pat_lookup = _patients_by_patnum(cfg, pat_nums)
    # Batched: next scheduled appointment per patient. Empty dict on error so we fall back.
    try:
        next_apts = odc.next_appointments_by_patnum(cfg.opendental, pat_nums)
    except odc.ODError as e:
        log.warning("next_appointments lookup failed, falling back to cap: %s", e)
        next_apts = {}
    today = dt.date.today()

    created = skipped_dup = skipped_unmapped = 0
    newest_ts = cursor

    # Collect per-row shape (category, patient, tooth info) up front, so we can
    # group multi-unit cases (a 3-unit bridge is three procedurelog rows for the
    # same patient on the same date) into one LabTracker case.
    prepared = []
    for r in rows:
        try:
            proc_num = int(r["ProcNum"])
        except (TypeError, ValueError):
            continue
        ts = str(r.get("DateTStamp") or "")
        if ts and ts > newest_ts:
            newest_ts = ts

        code = (r.get("ProcCode") or "").strip().upper()
        category = cat.code_to_category(code, enabled)
        if category is None:
            skipped_unmapped += 1
            continue

        prepared.append({
            "proc_num": proc_num,
            "pat_num":  int(r["PatNum"]),
            "proc_date": (r.get("ProcDate") or "")[:10],
            "code": code,
            "desc": (r.get("AbbrDesc") or r.get("Descript") or "").strip(),
            "tooth_num": (r.get("ToothNum") or "").strip(),
            "tooth_range": (r.get("ToothRange") or "").strip(),
            "category": category,
        })

    # Categories whose units get merged into one case per (PatNum, ProcDate).
    # Bridges: a 3-unit bridge is two abutment crowns + one pontic; crowns of
    # a bridge use D6750-series codes which fall in the "bridges" category,
    # not the "crowns" category, so grouping by category is safe.
    MERGEABLE_CATEGORIES = {"bridges"}

    # Build groups: key = (pat_num, proc_date, category_key); value = list of prepared rows
    # ordered by ProcNum (so the smallest ProcNum becomes the representative).
    groups: dict = {}
    singletons = []
    for p in prepared:
        if p["category"].key in MERGEABLE_CATEGORIES:
            key = (p["pat_num"], p["proc_date"], p["category"].key)
            groups.setdefault(key, []).append(p)
        else:
            singletons.append(p)
    for g in groups.values():
        g.sort(key=lambda x: x["proc_num"])

    def _tooth_label(items: list[dict], category) -> str:
        if category.key in {"occlusal_guards", "retainers", "stents", "dentures"}:
            # Full-arch — pick first non-empty arch hint.
            for it in items:
                arch = cat.arch_from_od(it["tooth_num"], it["tooth_range"])
                if arch: return arch
            return category.restoration
        teeth = sorted({int(it["tooth_num"]) for it in items if it["tooth_num"].isdigit()})
        if not teeth:
            return category.restoration
        if len(teeth) == 1:
            return f"#{teeth[0]}"
        # Contiguous → range form, else comma list.
        if teeth == list(range(teeth[0], teeth[-1] + 1)):
            return f"#{teeth[0]}-#{teeth[-1]}"
        return ", ".join(f"#{t}" for t in teeth)

    def _create_from(items: list[dict]) -> None:
        nonlocal created, skipped_dup
        head = items[0]
        category = head["category"]
        pat_num = head["pat_num"]
        proc_nums = [it["proc_num"] for it in items]
        # If any ProcNum in the group is already tracked, skip the whole group — a
        # later poll will backfill once OD moves the DateTStamp again.
        with conn_lock:
            if any(store.case_exists_for_proc(conn, pn) for pn in proc_nums):
                skipped_dup += 1
                return

        pat = pat_lookup.get(pat_num, {})
        name = (f"{pat.get('FName', '').strip()} {pat.get('LName', '').strip()}").strip() \
               or f"PatNum {pat_num}"
        chart = (pat.get("ChartNumber") or "").strip() or None
        tooth_or_arch = _tooth_label(items, category)
        codes = sorted({it["code"] for it in items})
        code_label = "+".join(codes)
        desc = head["desc"]
        due = _due_date(cfg.due_cap_days, next_apts.get(pat_num))
        apt_note = f" · tied to appt {next_apts[pat_num]}" if next_apts.get(pat_num) == due else ""
        unit_note = f" ({len(items)} units: {code_label})" if len(items) > 1 else ""
        try:
            with conn_lock:
                cid = store.create_case(
                    conn,
                    pat_num=pat_num,
                    patient_name=name,
                    chart_num=chart,
                    tooth_or_arch=tooth_or_arch,
                    restoration=category.restoration,
                    material=None,
                    material_detail=None,
                    category_key=category.key,
                    shade=None,
                    due_date=due,
                    status="Impression",
                    notes=(f"Auto-created from OD procedure {code_label} "
                           f"({category.label}){unit_note}{apt_note}."),
                    by_ws="od_sync",
                    procedure_code=code_label,
                    procedure_desc=desc,
                    proc_num=head["proc_num"],
                    source="od_sync",
                )
                # Link every non-primary ProcNum so re-pulls skip them.
                extras = [it["proc_num"] for it in items[1:]]
                if extras:
                    store.link_proc_nums(conn, cid, extras)
                created += 1
        except sqlite3.IntegrityError:
            skipped_dup += 1

    for p in singletons:
        _create_from([p])
    for items in groups.values():
        _create_from(items)

    with conn_lock:
        store.set_sync_state(conn, LAST_SEEN_KEY, newest_ts)
        store.set_sync_state(conn, LAST_RUN_KEY, _now_sql())
        store.set_sync_state(
            conn, LAST_RESULT_KEY,
            f"scanned {len(rows)}, created {created}, dup {skipped_dup}, unmapped {skipped_unmapped}",
        )

    return PollResult(len(rows), created, skipped_dup, skipped_unmapped)


class Poller:
    def __init__(self, cfg: Config, conn: sqlite3.Connection, conn_lock: threading.Lock):
        self.cfg = cfg
        self.conn = conn
        self.conn_lock = conn_lock
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="od-sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        interval = max(60, self.cfg.sync.poll_interval_minutes * 60)
        # First poll after a small delay so the server is answering by the time it fires.
        self._stop.wait(5)
        while not self._stop.is_set():
            try:
                r = poll_once(self.cfg, self.conn, self.conn_lock)
                if r.error:
                    log.warning("sync: %s", r.error)
                elif r.created:
                    log.info("sync: created %d new case(s), skipped %d dup",
                             r.created, r.skipped_dup)
            except Exception:
                log.exception("sync: unexpected error")
            self._stop.wait(interval)


def status(conn: sqlite3.Connection, conn_lock: threading.Lock) -> dict:
    with conn_lock:
        last_run = store.get_sync_state(conn, LAST_RUN_KEY)
        last_result = store.get_sync_state(conn, LAST_RESULT_KEY)
        last_seen = store.get_sync_state(conn, LAST_SEEN_KEY)
    return {
        "last_run_at": last_run,
        "last_result": last_result,
        "last_seen_dtstamp": last_seen,
    }
