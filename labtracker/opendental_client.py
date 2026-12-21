"""Open Dental API client. Pure stdlib, read-only.

Mirrors the pattern in bookapp/ledger/opendental.py: calls go to api.opendental.com with
`Authorization: ODFHIR <developer>/<customer>`. SELECT-only via /queries/ShortQuery. The dev
keys can come from config.toml, from env, or (production) from a shared config.ini.
"""
import configparser
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import ODConfig

PAGE = 100
_WRITE = re.compile(r"\b(insert|update|delete|replace|drop|alter|create|truncate|grant|revoke|lock|call|into)\b", re.I)


class ODError(Exception):
    pass


def _keys(cfg: ODConfig) -> tuple[str, str]:
    if cfg.developer_key and cfg.customer_key:
        return cfg.developer_key, cfg.customer_key
    if cfg.config_ini_path:
        p = Path(cfg.config_ini_path)
        if not p.is_file():
            raise ODError(f"opendental.config_ini_path doesn't exist: {p}")
        cp = configparser.ConfigParser()
        cp.read(p)
        if not cp.has_section("api"):
            raise ODError(f"{p} has no [api] section")
        dev = cp["api"].get("developer_key")
        cus = cp["api"].get("customer_key")
        if not dev or not cus:
            raise ODError(f"{p} is missing developer_key or customer_key")
        return dev, cus
    raise ODError("No Open Dental keys configured. Set [opendental] developer_key and customer_key, "
                  "or opendental.config_ini_path.")


def _headers(cfg: ODConfig) -> dict[str, str]:
    dev, cus = _keys(cfg)
    return {"Authorization": f"ODFHIR {dev}/{cus}", "Content-Type": "application/json"}


def query(cfg: ODConfig, sql: str, opener=None) -> list[dict]:
    """Run one read-only SELECT via /queries/ShortQuery. Writes are rejected locally."""
    body = sql.strip().rstrip(";")
    if ";" in body or not body.lower().startswith("select") or _WRITE.search(body):
        raise ODError("Only single SELECT queries are sent to Open Dental.")
    url = cfg.base_url.rstrip("/") + "/queries/ShortQuery"
    headers = _headers(cfg)
    rows: list[dict] = []
    offset = 0
    while True:
        req = urllib.request.Request(
            f"{url}?Offset={offset}",
            data=json.dumps({"SqlCommand": body}).encode("utf-8"),
            headers=headers,
            method="PUT",
        )
        try:
            with (opener or urllib.request.urlopen)(req, timeout=60) as resp:
                page = json.loads(resp.read().decode("utf-8") or "[]")
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(int(e.headers.get("Retry-After", "5")))
                continue
            raise ODError(f"Open Dental said {e.code}") from None
        except urllib.error.URLError as e:
            raise ODError(f"Couldn't reach Open Dental: {e.reason}") from None
        rows.extend(page)
        if len(page) < PAGE:
            return rows
        offset += PAGE


def get_patient(cfg: ODConfig, pat_num: int) -> dict | None:
    """One patient row by PatNum. Returns None if missing."""
    rows = query(
        cfg,
        f"SELECT PatNum, LName, FName, MiddleI, Preferred, ChartNumber, Birthdate "
        f"FROM patient WHERE PatNum = {int(pat_num)}",
    )
    return rows[0] if rows else None


def search_patients(cfg: ODConfig, term: str, limit: int = 20) -> list[dict]:
    """Search by last name / first name / chart# / PatNum. Case-insensitive prefix match."""
    t = term.strip()
    if not t:
        return []
    like = t.replace("'", "''") + "%"
    # If the term is all digits, treat it as PatNum or ChartNumber.
    if t.isdigit():
        where = f"PatNum = {int(t)} OR ChartNumber = '{int(t)}'"
    else:
        where = (f"LName LIKE '{like}' COLLATE NOCASE "
                 f"OR FName LIKE '{like}' COLLATE NOCASE "
                 f"OR ChartNumber LIKE '{like}' COLLATE NOCASE")
    sql = (f"SELECT PatNum, LName, FName, ChartNumber, Birthdate "
           f"FROM patient WHERE {where} "
           f"ORDER BY LName, FName LIMIT {int(limit)}")
    return query(cfg, sql)


def format_name(row: dict) -> str:
    return f"{row.get('FName', '').strip()} {row.get('LName', '').strip()}".strip()


def get_patient_procedures(cfg: ODConfig, pat_num: int, limit: int = 30) -> list[dict]:
    """TP (1) and Complete (2) procedures for this patient, most recent first.

    Joins procedurelog to procedurecode so the ADA code and description come back in one hop.
    """
    sql = (
        f"SELECT pl.ProcNum, pl.ProcDate, pl.ProcStatus, pl.ToothNum, pl.Surf, "
        f"       pc.ProcCode, pc.Descript, pc.AbbrDesc "
        f"FROM procedurelog pl "
        f"LEFT JOIN procedurecode pc ON pc.CodeNum = pl.CodeNum "
        f"WHERE pl.PatNum = {int(pat_num)} AND pl.ProcStatus IN (1, 2) "
        f"ORDER BY pl.ProcDate DESC, pl.ProcNum DESC "
        f"LIMIT {int(limit)}"
    )
    return query(cfg, sql)


# Human label for an OD ProcStatus.
PROC_STATUS = {1: "TP", 2: "Complete"}


def get_next_appointment(cfg: ODConfig, pat_num: int) -> dict | None:
    """Next scheduled (AptStatus = 1) future appointment for this patient, or None."""
    rows = query(
        cfg,
        f"SELECT AptNum, AptDateTime, AptStatus "
        f"FROM appointment "
        f"WHERE PatNum = {int(pat_num)} AND AptStatus = 1 AND AptDateTime > NOW() "
        f"ORDER BY AptDateTime ASC "
        f"LIMIT 1",
    )
    return rows[0] if rows else None


def list_od_users(cfg: ODConfig, *, include_hidden: bool = False) -> list[dict]:
    """Current OD users. Pulls UserNum + UserName + (optional) employee name.

    `userod` holds the login (UserName) and links to `employee` via EmployeeNum
    for a full real name. The join is LEFT so users with no employee row still
    show up (service accounts, Admin). Used to populate the LabTracker sign-in
    picker — we never create our own users.
    """
    where = "" if include_hidden else " WHERE u.IsHidden = 0"
    sql = (
        "SELECT u.UserNum, u.UserName, e.FName, e.LName, u.IsHidden "
        "FROM userod u LEFT JOIN employee e ON e.EmployeeNum = u.EmployeeNum"
        f"{where} "
        "ORDER BY COALESCE(e.LName, u.UserName), e.FName, u.UserName"
    )
    rows = query(cfg, sql)
    out = []
    for r in rows:
        try:
            un = int(r.get("UserNum"))
        except (TypeError, ValueError):
            continue
        out.append({
            "UserNum":  un,
            "UserName": (r.get("UserName") or "").strip(),
            "FName":    (r.get("FName") or "").strip(),
            "LName":    (r.get("LName") or "").strip(),
            "IsHidden": str(r.get("IsHidden", "0")) in ("1", "true", "True"),
        })
    return out


def next_appointments_by_patnum(cfg: ODConfig, pat_nums: list[int]) -> dict[int, str]:
    """Earliest future scheduled appointment per PatNum. Returns {PatNum: 'YYYY-MM-DD'}."""
    if not pat_nums:
        return {}
    ids = ",".join(str(int(x)) for x in sorted(set(pat_nums)))
    sql = (
        f"SELECT PatNum, MIN(AptDateTime) AS NextApt "
        f"FROM appointment "
        f"WHERE AptStatus = 1 AND AptDateTime > NOW() AND PatNum IN ({ids}) "
        f"GROUP BY PatNum"
    )
    out: dict[int, str] = {}
    for r in query(cfg, sql):
        apt = (r.get("NextApt") or "")
        if apt:
            out[int(r["PatNum"])] = str(apt)[:10]
    return out

