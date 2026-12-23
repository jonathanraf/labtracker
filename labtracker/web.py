"""HTTP server for LabTracker. Pure stdlib (http.server)."""
import datetime as dt
import ipaddress
import json
import os
import socket
import threading
import urllib.parse
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

import json as _json

from . import audit, secrets_store, store, sync as sync_mod, templates, updater
from .config import Config, STATUSES
from .opendental_client import (
    ODError, get_patient, get_patient_procedures, get_next_appointment,
    list_od_users, search_patients, PROC_STATUS,
)
from .procedure_catalog import RESTORATION_TO_CATEGORY


USER_COOKIE = "lt_user_num"
USER_COOKIE_MAX_AGE = 60 * 60 * 24  # 24 hours


def _in_allowed(addr: str, allowed: list[str]) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    for a in allowed:
        try:
            if "/" in a:
                if ip in ipaddress.ip_network(a, strict=False):
                    return True
            elif ip == ipaddress.ip_address(a):
                return True
        except ValueError:
            continue
    return False


def _parse_form(body: bytes) -> dict:
    qs = urllib.parse.parse_qs(body.decode("utf-8"), keep_blank_values=True)
    out = {}
    for k, v in qs.items():
        # Multiple values (checkbox groups) are joined with ", " for storage.
        if len(v) == 1:
            out[k] = v[0]
        else:
            out[k] = ", ".join(v)
    return out


def _normalize_lab_type(raw) -> str | None:
    """Coerce a form value into 'internal' / 'external' / None.

    Anything else (unset, empty, unknown) becomes None so the column stays
    blank in the table and is not filtered on.
    """
    v = (raw or "").strip().lower()
    return v if v in ("internal", "external") else None


def _monday(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def _handler_cls(cfg: Config, conn, conn_lock):

    class H(BaseHTTPRequestHandler):
        # Reduce noise.
        def log_message(self, fmt, *args):
            return

        def _client_ip(self) -> str:
            return self.client_address[0]

        def _ws(self) -> str:
            ip = self._client_ip()
            try:
                return socket.gethostbyaddr(ip)[0].split(".")[0]
            except Exception:
                return ip

        def _check_access(self) -> bool:
            if not _in_allowed(self._client_ip(), cfg.web.allowed_clients):
                self.send_error(403, "Not allowed")
                return False
            return True

        def _send_html(self, html, code=200):
            data = html.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, obj, code=200):
            data = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _redirect(self, where):
            self.send_response(303)
            self.send_header("Location", where)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _has_od(self) -> bool:
            od = cfg.opendental
            if od.developer_key and od.customer_key:
                return True
            if od.config_ini_path:
                from pathlib import Path
                return Path(od.config_ini_path).is_file()
            return False

        def _setup_needed(self) -> bool:
            return not self._has_od()

        # --- Cookies ---
        def _get_cookie(self, name: str) -> str | None:
            raw = self.headers.get("Cookie")
            if not raw:
                return None
            jar = SimpleCookie()
            try:
                jar.load(raw)
            except Exception:
                return None
            m = jar.get(name)
            return m.value if m else None

        def _set_cookie(self, name: str, value: str, max_age: int = USER_COOKIE_MAX_AGE):
            self.send_header(
                "Set-Cookie",
                f"{name}={value}; Max-Age={max_age}; Path=/; SameSite=Strict; HttpOnly",
            )

        def _clear_cookie(self, name: str):
            self.send_header("Set-Cookie", f"{name}=; Max-Age=0; Path=/; SameSite=Strict")

        # --- Current user from cookie ---
        def _current_user(self) -> dict | None:
            """Return {user_num, user_name, display_name} or None."""
            raw = self._get_cookie(USER_COOKIE)
            if not raw:
                return None
            try:
                un = int(raw)
            except (TypeError, ValueError):
                return None
            with conn_lock:
                row = store.get_od_user(conn, un)
            if row is None:
                return None
            return {
                "user_num":     row["user_num"],
                "user_name":    row["user_name"],
                "display_name": row["display_name"],
            }

        def _apply_user_to_templates(self):
            """Must be called once per request before any render. Sets the
            thread-local used by templates.layout() for the top-right chip."""
            templates.set_current_user(self._current_user(), self.path)

        def _require_user(self) -> bool:
            """For write routes: if there's no signed-in user, redirect to
            /users/pick?next=<referer> and return False. Caller returns
            without doing further work.

            The next URL is the Referer (the page the form was on), NOT
            self.path — on a POST, self.path names the write endpoint and
            a 303 would land the browser on a GET of that endpoint, which
            404s. Falls back to /calendar when Referer is missing or
            cross-origin.
            """
            if self._current_user() is not None:
                return True
            next_url = "/calendar"
            ref = self.headers.get("Referer") or ""
            if ref:
                p = urllib.parse.urlparse(ref)
                if p.path:
                    next_url = p.path + (("?" + p.query) if p.query else "")
            if not next_url.startswith("/"):
                next_url = "/calendar"
            self._redirect(f"/users/pick?next={urllib.parse.quote(next_url)}")
            return False

        def _audit(self, event_type: str, *,
                   case_id=None, patient=None,
                   from_status=None, to_status=None, details=None):
            """Append one row to the audit log. Must not swallow errors —
            callers decide what to do on failure, but normally the calling
            write-route lets the exception propagate so the UI shows a 500
            and nothing in LabTracker changes without a matching audit row."""
            user = self._current_user() or {}
            return audit.record(
                cfg.data_dir,
                user_num=user.get("user_num"),
                user_name=user.get("display_name"),
                source_ip=self._client_ip(),
                event_type=event_type,
                case_id=case_id,
                patient=patient,
                from_status=from_status,
                to_status=to_status,
                details=details,
            )

        def _refresh_od_users_if_stale(self, *, max_age_hours: int = 24) -> bool:
            """Pull the OD user list into od_users if the cache is empty or
            older than max_age_hours. Returns True when a refresh ran."""
            with conn_lock:
                last = store.od_users_last_refresh(conn)
            if last:
                try:
                    last_dt = dt.datetime.fromisoformat(last.replace("Z", "+00:00"))
                except ValueError:
                    last_dt = None
                if last_dt is not None:
                    now = dt.datetime.now(dt.timezone.utc)
                    if (now - last_dt).total_seconds() < max_age_hours * 3600:
                        return False
            if not self._has_od():
                return False
            try:
                users = list_od_users(cfg.opendental)
            except Exception:
                return False
            with conn_lock:
                store.refresh_od_users(conn, users)
            return True

        # --- GET routing ---
        def do_GET(self):
            if not self._check_access():
                return
            self._apply_user_to_templates()
            u = urllib.parse.urlparse(self.path)
            path = u.path.rstrip("/") or "/"
            q = urllib.parse.parse_qs(u.query)
            try:
                if path == "/users/pick":
                    self._render_user_picker(next_url=q.get("next", ["/"])[0]); return
                if path == "/audit":
                    self._render_audit(
                        month=q.get("month", [None])[0],
                        user_num=q.get("user_num", [None])[0],
                        case_id=q.get("case_id", [None])[0],
                        event_type=q.get("event_type", [None])[0],
                        flash=q.get("flash", [None])[0],
                    ); return
                if path == "/audit/download":
                    self._download_audit(month=q.get("month", [None])[0]); return
                if path == "/":
                    self._redirect("/calendar"); return
                if path == "/calendar":
                    view = (q.get("view", ["week"])[0]).lower()
                    if view == "list":
                        filt = (q.get("filter", [""])[0] or "").lower()
                        status = q.get("status", [""])[0] or None
                        sort = (q.get("sort", ["due"])[0] or "due").lower()
                        direction = (q.get("dir", ["asc"])[0] or "asc").lower()
                        category = (q.get("category", [""])[0] or "").lower() or None
                        if category not in templates.CATEGORY_STYLE or category == "_default":
                            category = None
                        lab_type = (q.get("lab", [""])[0] or "").lower() or None
                        if lab_type not in ("internal", "external"):
                            lab_type = None
                        patient_q = (q.get("q", [""])[0] or "").strip() or None
                        due_range = (q.get("due", [""])[0] or "").lower() or None
                        if due_range == "any":
                            due_range = None
                        self._render_list(
                            flash=q.get("flash", [None])[0],
                            status=status if status in STATUSES else None,
                            overdue=(filt == "overdue"),
                            sort=sort,
                            direction=direction,
                            category=category,
                            lab_type=lab_type,
                            patient_search=patient_q,
                            due_range=due_range,
                        ); return
                    if view == "month":
                        start = q.get("start", [None])[0]
                        self._render_month(start); return
                    start = q.get("start", [None])[0]
                    self._render_week(start); return
                if path == "/cases/new":
                    self._send_html(templates.new_case_form(
                        has_od=self._has_od(), setup_needed=self._setup_needed())); return
                if path.startswith("/cases/") and path.endswith("/edit"):
                    cid = int(path.split("/")[2])
                    self._render_edit(cid); return
                if path.startswith("/cases/") and path.count("/") == 2:
                    cid = int(path.rsplit("/", 1)[1])
                    self._render_detail(cid, flash=q.get("flash", [None])[0]); return
                if path == "/api/patients/search":
                    term = (q.get("q", [""])[0]).strip()
                    self._patient_search(term); return
                if path.startswith("/api/patients/") and path.endswith("/procedures"):
                    pn = int(path.split("/")[3])
                    self._patient_procedures(pn); return
                if path.startswith("/api/patients/") and path.endswith("/next_appointment"):
                    pn = int(path.split("/")[3])
                    self._patient_next_apt(pn); return
                if path == "/sync/status":
                    self._send_json(sync_mod.status(conn, conn_lock)); return
                if path == "/setup":
                    # Flash/error come in via query so PRG from POSTs works.
                    flash = q.get("flash", [None])[0] or None
                    error = q.get("error", [None])[0] or None
                    preview = self.__class__.__dict__.get("_last_check")
                    # One-shot test result stash: pop so a refresh doesn't keep it.
                    test_result = getattr(self.__class__, "_last_test", None)
                    if test_result is not None:
                        try:
                            delattr(self.__class__, "_last_test")
                        except AttributeError:
                            pass
                    self._render_setup(
                        flash=flash, error=error,
                        update_preview=preview, test_result=test_result,
                    ); return
                # Stray GET on a Setup POST URL (e.g. the admin hit Refresh after an
                # Apply): 404 was ugly here — forward to /setup so the URL bar
                # recovers cleanly.
                if path in ("/setup/apply-update", "/setup/check-update",
                            "/setup/test-od", "/setup/restart"):
                    self._redirect("/setup"); return
                self.send_error(404)
            except Exception as e:
                self.send_error(500, str(e))

        # --- POST routing ---
        def do_POST(self):
            if not self._check_access():
                return
            self._apply_user_to_templates()
            u = urllib.parse.urlparse(self.path)
            path = u.path.rstrip("/") or "/"
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length else b""
            try:
                # --- Picker (always unauthenticated) ---
                if path == "/users/pick":
                    self._save_user_picker(_parse_form(body)); return
                if path == "/audit/verify":
                    if not self._require_user(): return
                    self._verify_audit_chain(_parse_form(body)); return

                # --- Write routes: require a signed-in user. ---
                if path == "/cases":
                    if not self._require_user(): return
                    self._create_case(_parse_form(body)); return
                if path.startswith("/cases/") and path.endswith("/advance"):
                    if not self._require_user(): return
                    cid = int(path.split("/")[2])
                    user = self._current_user() or {}
                    with conn_lock:
                        row = store.get_case(conn, cid)
                        new = store.advance_status(
                            conn, cid, self._ws(),
                            user_num=user.get("user_num"),
                            user_name=user.get("display_name"),
                        )
                    self._audit(
                        "status_change", case_id=cid,
                        patient=(row["patient_name"] if row else None),
                        from_status=(row["status"] if row else None),
                        to_status=new,
                        details={"via": "advance"},
                    )
                    self._redirect(f"/cases/{cid}?flash=Moved+to+{urllib.parse.quote(new)}"); return
                if path.startswith("/cases/") and path.endswith("/delete"):
                    if not self._require_user(): return
                    cid = int(path.split("/")[2])
                    with conn_lock:
                        row = store.get_case(conn, cid)
                        store.delete_case(conn, cid)
                    self._audit(
                        "case_delete", case_id=cid,
                        patient=(row["patient_name"] if row else None),
                        details={"was_status": row["status"] if row else None},
                    )
                    self._redirect("/calendar?view=list"); return
                if path.startswith("/cases/") and path.endswith("/edit"):
                    if not self._require_user(): return
                    cid = int(path.split("/")[2])
                    self._save_edit(cid, _parse_form(body)); return
                if path == "/sync/run":
                    if not self._require_user(): return
                    r = sync_mod.poll_once(cfg, conn, conn_lock)
                    self._audit(
                        "od_sync",
                        details={
                            "scanned": r.scanned, "created": r.created,
                            "skipped_dup": r.skipped_dup,
                            "skipped_unmapped": r.skipped_unmapped,
                            "error": r.error or "",
                        },
                    )
                    msg = (f"error: {r.error}" if r.error
                           else f"scanned {r.scanned}, created {r.created}, "
                                f"dup {r.skipped_dup}, unmapped {r.skipped_unmapped}")
                    self._redirect(f"/calendar?view=list&flash={urllib.parse.quote(msg)}"); return
                if path == "/setup":
                    self._save_setup(_parse_form(body)); return
                if path == "/setup/test-od":
                    self._test_od(); return
                if path == "/setup/check-update":
                    self._check_update(); return
                if path == "/setup/apply-update":
                    if not self._require_user(): return
                    self._audit("update_apply", details={"via": "/setup/apply-update"})
                    self._apply_update(); return
                if path == "/setup/restart":
                    if not self._require_user(): return
                    self._audit("service_restart", details={"via": "/setup/restart"})
                    self._do_restart(); return
                self.send_error(404)
            except Exception as e:
                self.send_error(500, str(e))

        # --- Views ---
        def _render_week(self, start_iso):
            today = dt.date.today()
            week_start = dt.date.fromisoformat(start_iso) if start_iso else _monday(today)
            days = []
            with conn_lock:
                for i in range(5):  # Mon..Fri
                    d = week_start + dt.timedelta(days=i)
                    cases = store.cases_due_between(conn, d.isoformat(), d.isoformat())
                    days.append((d, cases))
                overdue = store.overdue_cases(conn, today.isoformat())
            self._send_html(templates.week_view(week_start, days, overdue, today,
                                                 setup_needed=self._setup_needed()))

        def _render_month(self, start_iso):
            today = dt.date.today()
            first = dt.date.fromisoformat(start_iso).replace(day=1) if start_iso else today.replace(day=1)
            # Grid starts on the Monday on or before `first`, covers 6 weeks.
            grid_start = _monday(first)
            next_month = (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
            with conn_lock:
                in_cases = store.cases_due_between(conn, grid_start.isoformat(),
                                                    (grid_start + dt.timedelta(days=41)).isoformat())
            by_day = {}
            for c in in_cases:
                by_day.setdefault(c["due_date"], []).append(c)
            grid = []
            for i in range(42):
                d = grid_start + dt.timedelta(days=i)
                in_month = first <= d < next_month
                grid.append((d, in_month, by_day.get(d.isoformat(), [])))
            self._send_html(templates.month_view(first, grid, today,
                                                  setup_needed=self._setup_needed()))

        def _render_list(self, flash=None, status=None, overdue=False,
                         sort="due", direction="asc", category=None,
                         lab_type=None, patient_search=None, due_range=None):
            with conn_lock:
                cases = store.list_cases(
                    conn, status=status, overdue=overdue,
                    sort=sort, direction=direction, category=category,
                    lab_type=lab_type, patient_search=patient_search,
                    due_range=due_range,
                )
            active = "overdue" if overdue else (status or "all")
            self._send_html(templates.list_view(
                cases, flash=flash, active_filter=active,
                setup_needed=self._setup_needed(),
                sort=sort, direction=direction, active_category=category,
                active_lab=lab_type, patient_search=patient_search or "",
                active_due=due_range,
            ))

        def _render_detail(self, cid, flash=None):
            with conn_lock:
                row = store.get_case(conn, cid)
                if row is None:
                    self.send_error(404); return
                events = store.list_events(conn, cid)
            i = STATUSES.index(row["status"])
            next_status = STATUSES[i + 1] if i < len(STATUSES) - 1 else None
            self._send_html(templates.case_detail(row, events, next_status, flash=flash,
                                                   setup_needed=self._setup_needed()))

        # --- Actions ---
        def _create_case(self, form: dict):
            errors = []
            pat_num_raw = form.get("pat_num", "").strip()
            try:
                pat_num = int(pat_num_raw) if pat_num_raw else 0
            except ValueError:
                pat_num = 0
            if not pat_num:
                errors.append("PatNum required.")
            name = form.get("patient_name", "").strip()
            if not name:
                errors.append("Patient name required.")
            tooth = form.get("tooth_or_arch", "").strip()
            if not tooth:
                errors.append("Tooth or arch required.")
            rest = form.get("restoration", "").strip()
            if not rest:
                errors.append("Pick a restoration.")
            category = RESTORATION_TO_CATEGORY.get(rest)
            category_key = category.key if category else None
            material_detail = (form.get("material_detail") or "").strip() or None
            status = form.get("starting_status", "Impression")
            if status not in STATUSES:
                status = "Impression"
            if errors:
                self._send_html(templates.new_case_form(
                    error=" ".join(errors), form=form,
                    has_od=self._has_od(), setup_needed=self._setup_needed(),
                ), code=400)
                return
            proc_num_raw = form.get("proc_num", "").strip()
            try:
                proc_num = int(proc_num_raw) if proc_num_raw else None
            except ValueError:
                proc_num = None
            user = self._current_user() or {}
            with conn_lock:
                cid = store.create_case(
                    conn,
                    pat_num=pat_num,
                    patient_name=name,
                    chart_num=form.get("chart_num") or None,
                    tooth_or_arch=tooth,
                    restoration=rest,
                    material=form.get("material") or None,
                    material_detail=material_detail,
                    category_key=category_key,
                    lab_type=_normalize_lab_type(form.get("lab_type")),
                    shade=form.get("shade") or None,
                    due_date=form.get("due_date") or None,
                    status=status,
                    notes=form.get("notes") or None,
                    by_ws=self._ws(),
                    procedure_code=form.get("procedure_code") or None,
                    procedure_desc=form.get("procedure_desc") or None,
                    proc_num=proc_num,
                    user_num=user.get("user_num"),
                    user_name=user.get("display_name"),
                )
            self._audit(
                "case_create", case_id=cid, patient=name,
                to_status=status,
                details={
                    "restoration": rest, "tooth": tooth,
                    "material": form.get("material") or "",
                    "pat_num": pat_num,
                },
            )
            self._redirect(f"/cases/{cid}?flash=Case+created")

        # --- Edit ---
        def _render_edit(self, case_id: int, *, error=None, form=None):
            with conn_lock:
                row = store.get_case(conn, case_id)
            if row is None:
                self.send_error(404, "no such case"); return
            self._send_html(templates.edit_case_form(
                row, error=error, form=form, setup_needed=self._setup_needed(),
            ))

        def _save_edit(self, case_id: int, form: dict):
            # Validate the handful of fields we care about and map the restoration to a
            # category_key so the color-by-type stays in step with the picked restoration.
            with conn_lock:
                row = store.get_case(conn, case_id)
            if row is None:
                self.send_error(404, "no such case"); return
            errors = []
            tooth = (form.get("tooth_or_arch") or "").strip()
            if not tooth:
                errors.append("Tooth or arch required.")
            rest = (form.get("restoration") or "").strip()
            if not rest:
                errors.append("Pick a restoration.")
            status = form.get("status") or row["status"]
            if status not in STATUSES:
                errors.append(f"Unknown status: {status!r}")
            if errors:
                self._render_edit(case_id, error=" ".join(errors), form=form); return

            category = RESTORATION_TO_CATEGORY.get(rest)
            fields = dict(
                tooth_or_arch=tooth,
                procedure_code=(form.get("procedure_code") or "").strip() or None,
                procedure_desc=(form.get("procedure_desc") or "").strip() or None,
                restoration=rest,
                material=(form.get("material") or "").strip() or None,
                material_detail=(form.get("material_detail") or "").strip() or None,
                category_key=category.key if category else None,
                lab_type=_normalize_lab_type(form.get("lab_type")),
                shade=(form.get("shade") or "").strip() or None,
                due_date=(form.get("due_date") or "").strip() or None,
                notes=(form.get("notes") or "").strip() or None,
                status=status,
            )
            user = self._current_user() or {}
            try:
                with conn_lock:
                    changed = store.update_case(
                        conn, case_id, by_ws=self._ws(),
                        user_num=user.get("user_num"),
                        user_name=user.get("display_name"),
                        **fields,
                    )
            except ValueError as e:
                self._render_edit(case_id, error=str(e), form=form); return
            if changed:
                status_from = row["status"] if "status" in changed else None
                status_to = fields["status"] if "status" in changed else None
                self._audit(
                    "case_edit", case_id=case_id,
                    patient=row["patient_name"],
                    from_status=status_from, to_status=status_to,
                    details={"changed": changed},
                )
            msg = "Case+updated" if changed else "No+changes"
            self._redirect(f"/cases/{case_id}?flash={msg}")

        # --- Setup ---
        def _setup_context(self, *, flash=None, error=None, test_result=None):
            od = cfg.opendental
            if od.developer_key and od.customer_key:
                od_status = {"state": "ok", "label": "Keys saved on this PC",
                             "detail": f"base: {od.base_url}",
                             "dev_key": od.developer_key, "cus_key": od.customer_key}
            elif od.config_ini_path:
                from pathlib import Path
                exists = Path(od.config_ini_path).is_file()
                od_status = {"state": "ok" if exists else "err",
                             "label": "From shared config.ini" if exists else "config.ini missing",
                             "detail": od.config_ini_path,
                             "dev_key": None, "cus_key": None}
            else:
                od_status = {"state": "off", "label": "Not connected",
                             "detail": "Paste your Developer and Customer keys below, then Save.",
                             "dev_key": None, "cus_key": None}

            g = cfg.google
            if g.service_account_path and g.service_account_email:
                google_status = {"state": "ok",
                                 "label": "Service account connected",
                                 "detail": f"{g.service_account_email} · project {g.project_id or '—'}",
                                 "backup_sheet_id": g.backup_sheet_id}
            else:
                google_status = {"state": "off",
                                 "label": "Not connected",
                                 "detail": "Optional. Needed only for Sheets backups and exports.",
                                 "backup_sheet_id": g.backup_sheet_id}

            web_info = {
                "url": f"https://{cfg.web.host}:{cfg.web.port}" if cfg.web.tls_cert
                       else f"http://{cfg.web.host}:{cfg.web.port}",
                "allowed": cfg.web.allowed_clients,
                "data_dir": cfg.data_dir,
                "secrets_path": secrets_store.path_for(cfg.data_dir),
            }
            sync_info = {
                "enabled": cfg.sync.enabled and bool(cfg.sync.enabled_keys),
                "interval": cfg.sync.poll_interval_minutes,
                "categories": sorted(cfg.sync.enabled_keys),
            }
            return dict(od_status=od_status, google_status=google_status,
                        web_info=web_info, sync_info=sync_info,
                        update_info=updater.status(cfg),
                        flash=flash, error=error, test_result=test_result)

        def _render_setup(self, *, update_preview=None, **kwargs):
            ctx = self._setup_context(**kwargs)
            ctx["update_preview"] = update_preview
            self._send_html(templates.setup_page(**ctx))

        def _save_setup(self, form: dict):
            section = form.get("section", "")
            clear = form.get("clear", "")
            patch: dict = {}
            flash = None
            error = None

            if clear == "opendental":
                patch.update({"od_developer_key": None, "od_customer_key": None})
                secrets_store.update(cfg.data_dir, patch)
                cfg.reload_secrets()
                return self._redirect("/setup?flash=OD+keys+cleared+from+this+PC.")

            if clear == "google":
                patch.update({"google_service_account_path": None,
                              "google_service_account_email": None,
                              "google_project_id": None,
                              "google_backup_sheet_id": None})
                sa_path = cfg.google.service_account_path
                secrets_store.update(cfg.data_dir, patch)
                cfg.reload_secrets()
                # Also remove the JSON file on disk.
                if sa_path:
                    try:
                        import os
                        os.unlink(sa_path)
                    except OSError:
                        pass
                return self._redirect("/setup?flash=Google+service+account+disconnected.")

            if section == "opendental":
                dev = (form.get("od_developer_key") or "").strip()
                cus = (form.get("od_customer_key") or "").strip()
                if dev:
                    patch["od_developer_key"] = dev
                if cus:
                    patch["od_customer_key"] = cus
                if not patch:
                    return self._redirect("/setup?error=Nothing+to+save+(both+fields+were+empty).")
                secrets_store.update(cfg.data_dir, patch)
                cfg.reload_secrets()
                return self._redirect("/setup?flash=OD+keys+saved.+Click+Test+to+verify.")

            if section == "google":
                raw = (form.get("google_service_account_json") or "").strip()
                sheet = (form.get("google_backup_sheet_id") or "").strip()
                if raw:
                    try:
                        sa = _json.loads(raw)
                    except ValueError as e:
                        return self._redirect(f"/setup?error={urllib.parse.quote(f'That does not look like valid JSON: {e}')}")
                    if sa.get("type") != "service_account" or not sa.get("client_email"):
                        return self._redirect(f"/setup?error={urllib.parse.quote('This JSON is not a service-account key. Download a new key from IAM & Admin → Service Accounts → Keys → Add key → JSON.')}")
                    # Save the JSON file inside data_dir.
                    sa_path = cfg.data_dir / "google_service_account.json"
                    sa_path.write_text(_json.dumps(sa, indent=2), encoding="utf-8")
                    try:
                        if os.name != "nt":
                            os.chmod(sa_path, 0o600)
                    except OSError:
                        pass
                    patch.update({
                        "google_service_account_path": str(sa_path),
                        "google_service_account_email": sa.get("client_email"),
                        "google_project_id": sa.get("project_id"),
                    })
                if sheet:
                    patch["google_backup_sheet_id"] = sheet
                elif sheet == "" and "google_service_account_json" in form:
                    # Keep the existing sheet when they only updated the JSON.
                    pass
                if not patch:
                    return self._redirect("/setup?error=Paste+a+service-account+JSON+or+a+Sheet+ID+to+save.")
                secrets_store.update(cfg.data_dir, patch)
                cfg.reload_secrets()
                return self._redirect("/setup?flash=Google+settings+saved.")

            return self._redirect(f"/setup?error={urllib.parse.quote(f'Unknown section: {section!r}')}")

        def _check_update(self):
            try:
                res = updater.check_for_updates(cfg)
            except updater.UpdaterError as e:
                return self._redirect(f"/setup?error={urllib.parse.quote(f'Update check failed: {e}')}")
            if not res["available"]:
                self.__class__._last_check = None
                return self._redirect(f"/setup?flash={urllib.parse.quote(f'Up to date. Current: v{res['current']} (channel {res['channel']}).')}")
            # Stash the result on the handler class so apply has it (avoid re-fetching
            # the network for the preview → apply flow). Keyed by the target version so a
            # later release can't be applied without the admin seeing its preview.
            self.__class__._last_check = res
            return self._redirect("/setup")

        def _apply_update(self):
            # Require that the admin saw the preview this version was computed from.
            try:
                pending_version = (
                    self.__class__.__dict__.get("_last_check") or {}
                ).get("latest")
            except Exception:
                pending_version = None
            if not pending_version:
                msg = ("Click 'Check for updates' first — the preview of what's "
                       "coming in must be shown before Apply.")
                return self._redirect(f"/setup?error={urllib.parse.quote(msg)}")
            try:
                res = updater.apply_update(cfg)
            except updater.UpdaterError as e:
                return self._redirect(f"/setup?error={urllib.parse.quote(f'Apply failed: {e}')}")
            self.__class__._last_check = None
            msg = f"Installed v{res['after']} (was v{res['before']}). Click Restart to load the new code."
            return self._redirect(f"/setup?flash={urllib.parse.quote(msg)}")

        def _do_restart(self):
            # Stamp the audit note *before* we exit, since the exit kills us.
            try:
                updater.schedule_restart(delay_sec=1.5)
            except Exception as e:
                return self._render_setup(error=f"Restart failed: {e}")
            # Last page the admin sees before the process exits. The supervisor restarts us.
            self._send_html(
                "<!doctype html><title>Restarting…</title><meta http-equiv='refresh' "
                "content='4;url=/setup'><div style=\"font-family:-apple-system,sans-serif;"
                "padding:3rem;text-align:center;color:#222\"><h2 style='font-weight:500'>"
                "Restarting LabTracker…</h2><p style='color:#666'>This page will reload "
                "when the service is back. If it stays blank, the supervisor didn't bring "
                "it back — re-run the launch command on the server.</p></div>"
            )

        def _test_od(self):
            if not self._has_od():
                self.__class__._last_test = {
                    "ok": False,
                    "message": "OD is not connected. Save your Developer and Customer keys first."}
                return self._redirect("/setup")
            try:
                # Trivial, cheap read: fetch one row from the small procedurecode table.
                rows = search_patients(cfg.opendental, "a", limit=1)
                msg = f"OD reachable. Returned {len(rows)} patient(s) matching 'a' (limit 1)."
                self.__class__._last_test = {"ok": True, "message": msg}
            except ODError as e:
                self.__class__._last_test = {"ok": False, "message": f"OD said: {e}"}
            except Exception as e:
                self.__class__._last_test = {"ok": False, "message": f"test failed: {e}"}
            return self._redirect("/setup")

        def _patient_search(self, term: str):
            if not self._has_od():
                self._send_json({"ok": False, "error": "OD keys not configured"}); return
            if not term:
                self._send_json({"ok": True, "rows": []}); return
            try:
                rows = search_patients(cfg.opendental, term)
            except ODError as e:
                self._send_json({"ok": False, "error": str(e)}); return
            self._send_json({"ok": True, "rows": rows})

        def _patient_next_apt(self, pat_num: int):
            import datetime as _dt
            cap = cfg.due_cap_days
            cap_date = (_dt.date.today() + _dt.timedelta(days=cap)).isoformat()
            if not self._has_od():
                # No OD → just the cap.
                self._send_json({"ok": True, "next_apt": None, "due_suggested": cap_date,
                                 "cap_days": cap, "reason": "cap (no OD)"})
                return
            try:
                row = get_next_appointment(cfg.opendental, pat_num)
            except ODError as e:
                self._send_json({"ok": False, "error": str(e)}); return
            next_apt = (row.get("AptDateTime") if row else None) or None
            apt_date = str(next_apt)[:10] if next_apt else None
            if apt_date and apt_date < cap_date:
                suggested = apt_date
                reason = "next appointment"
            else:
                suggested = cap_date
                reason = "cap" if not apt_date else f"cap (appt {apt_date} is later)"
            self._send_json({"ok": True, "next_apt": apt_date, "due_suggested": suggested,
                             "cap_days": cap, "reason": reason})

        def _patient_procedures(self, pat_num: int):
            if not self._has_od():
                self._send_json({"ok": False, "error": "OD keys not configured"}); return
            try:
                rows = get_patient_procedures(cfg.opendental, pat_num)
            except ODError as e:
                self._send_json({"ok": False, "error": str(e)}); return
            out = []
            for r in rows:
                out.append({
                    "ProcNum": r.get("ProcNum"),
                    "ProcDate": (r.get("ProcDate") or "")[:10],
                    "Status": PROC_STATUS.get(int(r.get("ProcStatus") or 0), str(r.get("ProcStatus"))),
                    "ToothNum": r.get("ToothNum") or "",
                    "Surf": r.get("Surf") or "",
                    "ProcCode": r.get("ProcCode") or "",
                    "Desc": (r.get("AbbrDesc") or r.get("Descript") or "").strip(),
                })
            self._send_json({"ok": True, "rows": out})

        # --- User picker ---
        def _render_user_picker(self, *, next_url: str = "/", error: str | None = None,
                                  flash: str | None = None):
            if self._has_od():
                self._refresh_od_users_if_stale()
            with conn_lock:
                users = store.list_od_users_cached(conn)
            current = self._current_user()
            user_dicts = [
                {"user_num": r["user_num"], "user_name": r["user_name"],
                 "display_name": r["display_name"]}
                for r in users
            ]
            self._send_html(templates.users_pick(
                user_dicts, next_url=next_url or "/", error=error,
                current_user_num=(current or {}).get("user_num"),
            ))

        def _save_user_picker(self, form: dict):
            next_url = form.get("next") or "/"
            # Keep the redirect on-site: only allow same-origin paths.
            if not next_url.startswith("/"):
                next_url = "/"
            raw = (form.get("user_num") or "").strip()
            try:
                user_num = int(raw)
            except ValueError:
                return self._render_user_picker(next_url=next_url,
                                                 error="Pick a user from the list.")
            with conn_lock:
                row = store.get_od_user(conn, user_num)
            if row is None:
                return self._render_user_picker(next_url=next_url,
                                                 error="That user no longer exists.")
            # Audit the sign-in BEFORE setting the cookie so the row is recorded
            # under the newly picked user.
            prev = self._current_user()
            evt = "sign_switch" if prev and prev.get("user_num") != user_num else "sign_in"
            try:
                audit.record(
                    cfg.data_dir,
                    user_num=user_num, user_name=row["display_name"],
                    source_ip=self._client_ip(),
                    event_type=evt,
                    details={
                        "previous_user_num": (prev or {}).get("user_num"),
                        "workstation": self._ws(),
                    },
                )
            except Exception as e:
                return self._render_user_picker(
                    next_url=next_url,
                    error=f"Could not write audit log: {e}. Sign-in refused.",
                )
            self.send_response(303)
            self.send_header("Location", next_url)
            self._set_cookie(USER_COOKIE, str(user_num))
            self.send_header("Content-Length", "0")
            self.end_headers()

        # --- Audit log view ---
        def _render_audit(self, *, month=None, user_num=None, case_id=None,
                           event_type=None, flash=None):
            months = audit.available_months(cfg.data_dir)
            selected = month or (months[0] if months else dt.datetime.now(dt.timezone.utc)
                                                            .strftime("%Y-%m"))
            rows = audit.read(
                cfg.data_dir, month_key=selected, limit=500,
                user_num=(user_num or None), case_id=(case_id or None),
                event_type=(event_type or None),
            )
            self._send_html(templates.audit_view(
                rows, months=months, selected_month=selected,
                filters={"user_num": user_num or "", "case_id": case_id or "",
                         "event_type": event_type or ""},
                flash=flash,
            ))

        def _download_audit(self, *, month=None):
            months = audit.available_months(cfg.data_dir)
            selected = month or (months[0] if months else dt.datetime.now(dt.timezone.utc)
                                                            .strftime("%Y-%m"))
            from pathlib import Path
            csv_path = Path(cfg.data_dir) / "audit" / f"audit-{selected}.csv"
            if not csv_path.exists():
                self.send_error(404, "no audit for that month")
                return
            data = csv_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition",
                             f'attachment; filename="audit-{selected}.csv"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _verify_audit_chain(self, form: dict):
            month = form.get("month") or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")
            result = audit.verify_chain(cfg.data_dir, month_key=month)
            # Re-render the page with a verdict banner.
            months = audit.available_months(cfg.data_dir)
            rows = audit.read(cfg.data_dir, month_key=month, limit=500)
            self._send_html(templates.audit_view(
                rows, months=months, selected_month=month,
                verify_result=result,
            ))

    return H


def serve(cfg: Config):
    # If the last run exited for a self-update, clear its marker — the Setup page shows
    # "running on <sha>" for one extra tick from the marker, then goes back to normal.
    updater.clear_restart_marker()
    conn_lock = threading.Lock()
    conn = store.connect(cfg.db_path)
    HandlerCls = _handler_cls(cfg, conn, conn_lock)
    srv = ThreadingHTTPServer((cfg.web.host, cfg.web.port), HandlerCls)
    if cfg.web.tls_cert and cfg.web.tls_key:
        import ssl
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(cfg.web.tls_cert, cfg.web.tls_key)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        scheme = "https"
    else:
        if cfg.web.host not in ("127.0.0.1", "::1", "localhost") and not cfg.web.allow_plaintext_lan:
            raise SystemExit(
                "Refusing to serve plain HTTP off loopback. Either set web.tls_cert/tls_key or "
                "web.allow_plaintext_lan = true (see HIPAA.md)."
            )
        scheme = "http"
    poller = None
    if cfg.sync.enabled and cfg.sync.enabled_keys:
        poller = sync_mod.Poller(cfg, conn, conn_lock)
        poller.start()
        print(f"OD sync: polling every {cfg.sync.poll_interval_minutes} min, "
              f"categories: {sorted(cfg.sync.enabled_keys)}", flush=True)
    else:
        why = "sync disabled" if not cfg.sync.enabled else "no categories enabled"
        print(f"OD sync: off ({why}).", flush=True)
    print(f"LabTracker is running at {scheme}://{cfg.web.host}:{cfg.web.port}  "
          f"(data: {cfg.data_dir})  Ctrl+C to stop.", flush=True)
    try:
        srv.serve_forever()
    finally:
        if poller is not None:
            poller.stop()
