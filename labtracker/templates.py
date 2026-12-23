"""HTML templates for the web UI. Plain f-strings — no template engine.

Everything that comes from a user or from OD goes through html.escape() at the boundary.
"""
import datetime as dt
import html
import json as _json
import threading
import urllib.parse

from .config import STATUSES
from .procedure_catalog import (
    RESTORATION_ORDER, RESTORATION_TO_CATEGORY, materials_json,
)


# Per-request current user, set by the web handler before any render call.
# Read by layout() for the top-right chip. None means "no user picked".
_tls = threading.local()


def set_current_user(user: dict | None, next_url: str = "/") -> None:
    """Set the current user for the top-nav chip in this request's thread.

    `user` may be None (nobody signed in yet) or a dict with user_num and
    display_name. `next_url` is round-tripped into the sign-in link so
    the picker returns the person to where they were.
    """
    _tls.user = user
    _tls.next_url = next_url


def _current_user():
    return getattr(_tls, "user", None)


def _next_url():
    return getattr(_tls, "next_url", "/")

# Status is a dot on top of the tinted chip now — bold, high-contrast so it reads even when
# the chip is a pale tint of the same hue.
STATUS_COLOR = {
    "Impression":    "#878787",
    "Design":        "#5A4FCF",
    "Mill/Print":    "#1D6FC0",
    "Finish":        "#D47A00",
    "Ready to Seat": "#128A5A",
    "Delivered":     "#5DCAA5",
}

# Per-category tint (bg + stroke + strong text). Each category gets its own hue so a glance at
# the calendar/list tells you "that's a crown, that's a denture." Dot color above is the status.
CATEGORY_STYLE = {
    "crowns":          {"bg": "#E6F4F1", "br": "#A9D8CF", "ink": "#0C5B52", "label": "Crown"},
    "bridges":         {"bg": "#E9E7FB", "br": "#B8B2E8", "ink": "#2E2585", "label": "Bridge"},
    "dentures":        {"bg": "#FDE4EC", "br": "#F4BDCD", "ink": "#8E2A4A", "label": "Denture"},
    "partials":        {"bg": "#F7B9C9", "br": "#E388A0", "ink": "#671A34", "label": "Partial"},
    "occlusal_guards": {"bg": "#DDEEFA", "br": "#A9CBE8", "ink": "#0C447C", "label": "Guard"},
    "stents":          {"bg": "#DFF2E7", "br": "#A4D2BC", "ink": "#0F5A3D", "label": "Stent"},
    "retainers":       {"bg": "#F2E4F6", "br": "#D1B4DC", "ink": "#612A77", "label": "Retainer"},
    # Fallback for cases with no category_key yet (legacy manual rows).
    "_default":        {"bg": "#F1F1F1", "br": "#D4D4D4", "ink": "#444444", "label": "Case"},
}

# Order the restoration radio buttons appear in, drawn from the catalog so form & catalog stay
# in step.
RESTORATIONS = RESTORATION_ORDER

MATERIALS_JSON = _json.dumps(materials_json())


def _cat_style(case):
    try:
        key = case["category_key"]
    except (KeyError, IndexError):
        key = None
    return CATEGORY_STYLE.get(key or "_default", CATEGORY_STYLE["_default"])


def _lab_cell(case):
    try:
        lab = case["lab_type"]
    except (KeyError, IndexError):
        lab = None
    if lab in ("internal", "external"):
        s = LAB_STYLE[lab]
        return (f'<span class="lab-chip" style="background:{s["bg"]};color:{s["ink"]};'
                f'border:1px solid {s["br"]}">{s["label"]}</span>')
    return '<span style="color:#999">—</span>'


def _e(s):
    return html.escape(str(s if s is not None else ""))


def _parts(csv):
    if not csv:
        return []
    return [p.strip() for p in csv.split(",") if p.strip()]


def _material_is_sent_out(material: str) -> bool:
    """Any material whose stored label marks it as a 3rd-party send."""
    if not material:
        return False
    m = material.lower()
    return ("sent to" in m) or ("sent-out" in m) or ("sent out" in m) or ("3rd-party" in m) or ("3rd party" in m)


def _proc_cell(case):
    """Human-readable procedure cell for the detail/list views."""
    try:
        code = case["procedure_code"]
    except (KeyError, IndexError):
        code = None
    try:
        desc = case["procedure_desc"]
    except (KeyError, IndexError):
        desc = None
    if not code:
        return "<span style='color:#888'>—</span>"
    bits = [f'<span class="proc-badge">{_e(code)}</span>']
    if desc:
        bits.append(f' <span style="color:#555">{_e(desc)}</span>')
    return "".join(bits)


_CSS = """
*{box-sizing:border-box}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',system-ui,sans-serif;font-size:14px;color:#222;background:#f6f6f6;line-height:1.5}
a{color:#185FA5;text-decoration:none}
a:hover{text-decoration:underline}
.nav{background:#fff;border-bottom:0.5px solid rgba(0,0,0,0.1);padding:10px 20px;display:flex;align-items:center;gap:20px}
.nav .brand{font-weight:500;font-size:15px}
.nav a{color:#555;padding:4px 8px;border-radius:6px}
.nav a.on{background:#E6F1FB;color:#0C447C}
.nav .right{margin-left:auto;display:flex;gap:8px;align-items:center}
.nav .ws{font-size:12px;color:#888}
.container{max-width:1200px;margin:1.25rem auto;padding:0 20px}
.card{background:#fff;border:0.5px solid rgba(0,0,0,0.1);border-radius:12px;padding:1.25rem 1.5rem;margin-bottom:1.25rem}
.head{display:flex;align-items:center;justify-content:space-between;margin-bottom:1rem;padding-bottom:.75rem;border-bottom:0.5px solid rgba(0,0,0,0.1)}
.btn{display:inline-flex;align-items:center;gap:6px;background:#191919;color:#fff;border:0;border-radius:8px;padding:8px 14px;font-size:13px;font-weight:500;cursor:pointer;text-decoration:none;font-family:inherit}
.btn:hover{background:#3c3c3c;color:#fff;text-decoration:none}
.btn.sec{background:transparent;color:#222;border:0.5px solid rgba(0,0,0,0.4)}
.btn.sec:hover{background:#f0f0f0}
.btn.go{background:#1D9E75}
.btn.go:hover{background:#0F6E56}
.views{display:inline-flex;border:0.5px solid rgba(0,0,0,0.4);border-radius:8px;overflow:hidden}
.views a{font-size:12px;padding:6px 12px;color:#555;border-right:0.5px solid rgba(0,0,0,0.1)}
.views a:last-child{border-right:0}
.views a.on{background:#eee;color:#222;font-weight:500}
.views a:hover{text-decoration:none;background:#f3f3f3}
.range{font-size:16px;font-weight:500}
.arr{background:transparent;border:0.5px solid rgba(0,0,0,0.4);border-radius:8px;width:30px;height:30px;display:inline-flex;align-items:center;justify-content:center;cursor:pointer;text-decoration:none;color:#222}
.overdue{background:#FCEBEB;border:0.5px solid #F7C1C1;color:#791F1F;border-radius:8px;padding:10px 14px;margin-bottom:1rem;font-size:13px}
.overdue b{font-weight:500}
.week{display:grid;grid-template-columns:repeat(5,1fr);gap:6px}
.day{background:#F1F1F1;border-radius:8px;min-height:220px;padding:10px;display:flex;flex-direction:column;gap:6px}
.day.today{background:#E6F1FB;box-shadow:inset 0 0 0 0.5px #B5D4F4}
.day-h{display:flex;align-items:baseline;justify-content:space-between;padding:0 2px 6px;border-bottom:0.5px solid rgba(0,0,0,0.1)}
.dname{font-size:11px;color:#666;text-transform:uppercase;letter-spacing:.05em}
.day.today .dname{color:#0C447C;font-weight:500}
.dnum{font-size:14px;font-weight:500}
.day.today .dnum{color:#0C447C}
.case{display:block;border-radius:6px;padding:7px 9px 7px 11px;font-size:12px;line-height:1.3;color:#222;position:relative;border:0.5px solid transparent}
.case:hover{text-decoration:none;box-shadow:0 0 0 0.5px rgba(0,0,0,0.25)}
.case.late{outline:1px solid #E24B4A;outline-offset:-1px}
.case .cp{font-weight:500;padding-right:16px}
.case .cd{font-size:11px;margin-top:1px;opacity:.78}
.case .sd{position:absolute;top:8px;right:8px;width:10px;height:10px;border-radius:50%;box-shadow:0 0 0 1.5px #fff}
.case.late .cp:after{content:"overdue";margin-left:6px;font-size:10px;color:#A32D2D;font-weight:500;text-transform:uppercase;letter-spacing:.04em}
.empty{color:#888;font-size:11px;font-style:italic;padding:4px 2px}
.month{display:grid;grid-template-columns:repeat(7,1fr);gap:4px}
.mh{font-size:10px;color:#888;text-transform:uppercase;letter-spacing:.05em;text-align:center;padding:4px 0}
.mc{background:#F1F1F1;border-radius:6px;min-height:80px;padding:6px 7px;display:flex;flex-direction:column;gap:2px}
.mc.off{background:transparent;opacity:.5}
.mc.today{background:#E6F1FB;box-shadow:inset 0 0 0 0.5px #B5D4F4}
.mnum{font-size:11px;font-weight:500;color:#666}
.mc.today .mnum{color:#0C447C}
.mcase{display:flex;align-items:center;gap:4px;font-size:10px;padding:2px 5px;border-radius:3px;color:#222;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;line-height:1.35;border:0.5px solid transparent}
.mcase.late{outline:1px solid #E24B4A;outline-offset:-1px}
.mcase:hover{text-decoration:none}
.mcase .sd{width:6px;height:6px;border-radius:50%;flex-shrink:0;box-shadow:0 0 0 1px #fff}
.mcase .mn{overflow:hidden;text-overflow:ellipsis}
.legend{display:flex;gap:14px;flex-wrap:wrap;margin-top:1rem;padding-top:.75rem;border-top:0.5px solid rgba(0,0,0,0.1);font-size:11px;color:#666}
.sw{width:3px;height:10px;border-radius:2px;display:inline-block;vertical-align:1px;margin-right:5px}
.list-tbl{width:100%;border-collapse:separate;border-spacing:0 6px;font-size:13px}
.list-tbl th{text-align:left;font-weight:500;color:#666;font-size:11px;text-transform:uppercase;letter-spacing:.05em;padding:4px 10px}
.list-tbl th.th-sort a{color:#666}
.list-tbl th.th-sort a:hover{color:#111}
.list-tbl th.th-sort-on a{color:#111;font-weight:600}
.list-tbl tr.filter-row td{padding:6px 10px;background:#FAFAFA;border-top:0.5px solid #ECECEC;border-bottom:0.5px solid #ECECEC}
.list-tbl tr.filter-row select,.list-tbl tr.filter-row input{font:inherit;font-size:12px;padding:4px 8px;border:1px solid #D8D8D8;border-radius:6px;background:#fff;color:#222;width:100%;max-width:170px}
.list-tbl tr.filter-row input.col-search{max-width:220px}
.list-tbl tr.filter-row .btn-link{font-size:12px;color:#444;text-decoration:none;padding:4px 8px;border-radius:6px}
.list-tbl tr.filter-row .btn-link:hover{background:#ECECEC;color:#111}
.lab-chip{display:inline-block;font-size:11px;padding:2px 8px;border-radius:999px;font-weight:500;letter-spacing:.02em}
.lab-chip.lab-empty{color:#AAA;border:1px dashed #DDD;background:transparent;font-weight:400}
.list-tbl td{padding:10px 10px;vertical-align:middle;border-top:0.5px solid transparent;border-bottom:0.5px solid transparent}
.list-tbl tr.row td{border-top-color:inherit;border-bottom-color:inherit}
.list-tbl tr.row td:first-child{border-left:0.5px solid transparent;border-radius:8px 0 0 8px;padding-left:12px}
.list-tbl tr.row td:last-child{border-right:0.5px solid transparent;border-radius:0 8px 8px 0;padding-right:12px}
.cat-tag{display:inline-block;font-size:10px;padding:1px 7px;border-radius:999px;font-weight:500;text-transform:uppercase;letter-spacing:.04em;margin-left:6px}
.status-chip{display:inline-flex;align-items:center;gap:7px;font-size:12px;padding:4px 10px 4px 8px;border-radius:999px;background:rgba(255,255,255,0.75);color:#222;font-weight:500;border:0.5px solid rgba(0,0,0,0.08)}
.status-chip .sd{width:9px;height:9px;border-radius:50%}
.sent-badge{display:inline-flex;align-items:center;font-size:10px;padding:2px 7px;border-radius:999px;background:#FAEEDA;color:#854F0B;font-weight:500;margin-left:6px;border:0.5px solid #ECC894}
.row-late{box-shadow:inset 3px 0 0 0 #E24B4A}
.field{margin-bottom:14px}
.field.inline{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.label{display:block;font-size:12px;color:#555;font-weight:500;margin-bottom:6px}
.hint{font-size:11px;color:#888;font-weight:400;margin-left:6px}
.in,.ta{font-size:13px;padding:8px 10px;border:0.5px solid rgba(0,0,0,0.4);border-radius:8px;background:#fff;color:#222;font-family:inherit;width:100%}
.ta{min-height:60px;resize:vertical}
.opts{display:grid;grid-template-columns:repeat(auto-fit, minmax(140px, 1fr));gap:6px}
.opt{display:flex;align-items:center;gap:8px;padding:8px 10px;background:#fff;border:0.5px solid rgba(0,0,0,0.1);border-radius:8px;font-size:13px;cursor:pointer;user-select:none}
.opt:hover{border-color:rgba(0,0,0,0.4);background:#f8f8f8}
.opt input{display:none}
.opt .b{width:16px;height:16px;border:0.5px solid rgba(0,0,0,0.4);border-radius:4px;background:#fff;display:inline-flex;align-items:center;justify-content:center;flex-shrink:0;position:relative}
.opt.r .b{border-radius:50%}
.opt input:checked ~ *:last-child, .opt:has(input:checked){background:#E6F1FB;border-color:#B5D4F4;color:#0C447C}
.opt:has(input:checked) .b{background:#378ADD;border-color:#378ADD}
.opt:has(input:checked) .b:after{content:"✓";color:#fff;font-size:11px;line-height:1}
.opt.r:has(input:checked) .b{background:#fff;border:5px solid #378ADD}
.opt.r:has(input:checked) .b:after{content:""}
.foot{display:flex;justify-content:flex-end;gap:8px;padding-top:1rem;border-top:0.5px solid rgba(0,0,0,0.1);margin-top:4px}
.specs{display:grid;grid-template-columns:140px 1fr;gap:6px 14px;font-size:13px;padding:1rem 0;border-top:0.5px solid rgba(0,0,0,0.1);border-bottom:0.5px solid rgba(0,0,0,0.1);margin-bottom:1rem}
.sk{color:#666}
.avatar{width:40px;height:40px;border-radius:50%;background:#E6F1FB;color:#0C447C;display:inline-flex;align-items:center;justify-content:center;font-size:14px;font-weight:500}
.status-bar{display:flex;align-items:center;justify-content:space-between;background:#F1F1F1;border-radius:8px;padding:12px 14px;margin-bottom:1rem}
.hist{list-style:none;margin:0;padding:0;font-size:13px}
.hist li{display:flex;gap:10px;padding:8px 0;border-bottom:0.5px solid rgba(0,0,0,0.1)}
.hist li:last-child{border-bottom:0}
.dot{width:8px;height:8px;border-radius:50%;background:#878787;margin-top:6px;flex-shrink:0}
.dot.now{background:#1D9E75}
.hist .w{font-size:11px;color:#888;margin-top:1px}
.search-wrap{position:relative}
.search-results{margin-top:2px;background:#fff;border:0.5px solid rgba(0,0,0,0.4);border-radius:8px;max-height:220px;overflow-y:auto;display:none}
.search-results.on{display:block}
.pr{padding:8px 10px;border-bottom:0.5px solid rgba(0,0,0,0.1);cursor:pointer;font-size:13px}
.pr:hover{background:#f0f8ff}
.pr:last-child{border-bottom:0}
.pr .pn{font-weight:500}
.pr .px{font-size:11px;color:#888;margin-top:1px}
.picked{margin-top:6px;padding:8px 10px;background:#E1F5EE;color:#085041;border-radius:8px;font-size:12px}
.proc-block{margin-bottom:14px;padding:12px;background:#F6F6F6;border-radius:8px;display:none}
.proc-block.on{display:block}
.proc-head{font-size:12px;color:#555;font-weight:500;margin-bottom:8px;display:flex;align-items:center;justify-content:space-between}
.proc-head .hint{font-weight:400;color:#888}
.proc-list{max-height:220px;overflow-y:auto;background:#fff;border:0.5px solid rgba(0,0,0,0.1);border-radius:6px}
.proc-item{display:grid;grid-template-columns:70px 50px 70px 1fr 50px;gap:8px;align-items:center;padding:8px 10px;border-bottom:0.5px solid rgba(0,0,0,0.08);font-size:12px;cursor:pointer}
.proc-item:last-child{border-bottom:0}
.proc-item:hover{background:#E6F1FB}
.proc-item.picked{background:#E1F5EE}
.proc-date{color:#666}
.proc-status{font-size:10px;padding:2px 6px;border-radius:999px;font-weight:500;text-align:center}
.proc-status.tp{background:#EEEDFE;color:#3C3489}
.proc-status.c{background:#E1F5EE;color:#085041}
.proc-code{font-family:'SF Mono',Consolas,monospace;font-weight:500;color:#0C447C}
.proc-desc{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:#222}
.proc-tooth{text-align:right;color:#444;font-weight:500}
.proc-empty{padding:12px;text-align:center;color:#888;font-size:12px}
.proc-badge{display:inline-flex;align-items:center;gap:6px;background:#E6F1FB;color:#0C447C;padding:3px 8px;border-radius:999px;font-size:11px;font-weight:500}
.mat-custom{margin-top:6px;display:none}
.mat-custom.on{display:block}
.mat-info{font-size:11px;color:#854F0B;background:#FAEEDA;border:0.5px solid #ECC894;border-radius:6px;padding:6px 10px;margin-top:6px;display:none}
.mat-info.on{display:flex;align-items:center;gap:6px}
.mat-info:before{content:"→";font-weight:500}
.filter-bar{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px;padding:4px 0 10px;border-bottom:0.5px solid rgba(0,0,0,0.08)}
.fchip{display:inline-flex;align-items:center;font-size:12px;padding:5px 11px;border-radius:999px;background:#F6F6F6;color:#444;text-decoration:none;border:0.5px solid transparent;transition:background .1s}
.fchip:hover{background:#ECECEC;text-decoration:none;color:#222}
.fchip.on{background:#222;color:#fff;font-weight:500}
.fchip.on:hover{background:#000;color:#fff}
.upd-preview{margin-top:12px;background:#F6F6F6;border-radius:8px;padding:14px 16px;border:0.5px solid rgba(0,0,0,0.1)}
.upd-head{font-size:13px;margin-bottom:10px}
.upd-commits{display:flex;flex-direction:column;gap:4px;max-height:200px;overflow-y:auto;background:#fff;border:0.5px solid rgba(0,0,0,0.08);border-radius:6px;padding:8px 10px}
.upd-commit{font-size:12px;line-height:1.5}
.upd-sha{font-family:'SF Mono',Consolas,monospace;font-size:11px;background:#E6F1FB;color:#0C447C;padding:1px 6px;border-radius:3px}
.upd-sub{color:#222}
.upd-when{font-size:11px;color:#888}
.upd-diff{font-family:'SF Mono',Consolas,monospace;font-size:11px;background:#fff;border:0.5px solid rgba(0,0,0,0.08);border-radius:6px;padding:10px 12px;margin:8px 0 0;white-space:pre;overflow-x:auto;color:#333}
.sync-badge{display:inline-flex;align-items:center;gap:4px;background:#EEEDFE;color:#3C3489;padding:2px 7px;border-radius:999px;font-size:10px;font-weight:500;margin-left:6px}
.btn.danger{background:transparent;color:#A32D2D;border:0.5px solid #F7C1C1}
.btn.danger:hover{background:#FCEBEB;color:#791F1F}
.status-row{display:grid;grid-template-columns:140px 1fr auto;gap:12px;align-items:center;padding:12px 14px;background:#F6F6F6;border-radius:8px;margin-bottom:8px}
.status-row .sl{font-size:12px;color:#555;font-weight:500}
.status-row .sv{font-size:13px;color:#222}
.status-row .sm{font-size:11px;color:#888}
.status-dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;vertical-align:1px}
.status-dot.ok{background:#1D9E75}
.status-dot.off{background:#EF9F27}
.status-dot.err{background:#E24B4A}
.section-h{font-size:14px;font-weight:500;margin:1.5rem 0 .75rem;padding-bottom:.5rem;border-bottom:0.5px solid rgba(0,0,0,0.1);color:#222}
.help{font-size:12px;color:#666;line-height:1.5;margin:4px 0 10px}
.help code{background:#F1F1F1;padding:1px 5px;border-radius:3px;font-size:11px}
details{background:#F6F6F6;border-radius:8px;padding:10px 14px;margin:8px 0;font-size:13px}
details summary{cursor:pointer;font-weight:500;color:#444}
details .help{margin-top:8px}
.key-mask{font-family:'SF Mono',Consolas,monospace;font-size:12px;color:#888}
.setup-banner{background:#FAEEDA;color:#854F0B;border:0.5px solid #FAC775;border-radius:8px;padding:10px 14px;margin-bottom:1rem;display:flex;align-items:center;justify-content:space-between;font-size:13px}
.setup-banner a{color:#854F0B;font-weight:500}
.flash{padding:10px 14px;border-radius:8px;margin-bottom:1rem;font-size:13px}
.flash.ok{background:#E1F5EE;color:#085041}
.flash.err{background:#FCEBEB;color:#791F1F}
.user-chip{display:inline-flex;align-items:center;gap:8px;font-size:12px;color:#444;padding:4px 10px;border-radius:999px;background:#F6F6F6;border:0.5px solid rgba(0,0,0,0.1)}
.user-chip .uname{font-weight:500;color:#222}
.user-chip a{color:#666;text-decoration:none;font-size:11px}
.user-chip a:hover{color:#0C447C;text-decoration:underline}
.user-chip.none{background:#FAEEDA;color:#854F0B;border-color:#ECC894}
.user-chip.none a{color:#854F0B;font-weight:500}
.picker{max-width:420px;margin:2rem auto;background:#fff;border-radius:12px;border:0.5px solid rgba(0,0,0,0.1);padding:1.75rem 1.75rem 1.5rem;box-shadow:0 2px 10px rgba(0,0,0,0.04)}
.picker h2{margin:0 0 .25rem;font-size:18px;font-weight:500}
.picker .sub{color:#666;font-size:13px;margin-bottom:1.25rem}
.picker select{font-size:14px;padding:10px 12px;border:0.5px solid rgba(0,0,0,0.3);border-radius:8px;background:#fff;color:#222;font-family:inherit;width:100%;margin-bottom:1rem}
.picker .foot{justify-content:space-between;align-items:center;border-top:0;padding-top:0}
.audit-tbl{width:100%;border-collapse:collapse;font-size:12px}
.audit-tbl th,.audit-tbl td{text-align:left;padding:6px 8px;vertical-align:top;border-bottom:0.5px solid rgba(0,0,0,0.06)}
.audit-tbl th{font-weight:500;color:#666;font-size:11px;text-transform:uppercase;letter-spacing:.05em;background:#F6F6F6;position:sticky;top:0}
.audit-tbl td.ts{font-family:'SF Mono',Consolas,monospace;color:#555;white-space:nowrap}
.audit-tbl td.evt{font-weight:500}
.audit-tbl td.det{font-family:'SF Mono',Consolas,monospace;color:#444;font-size:11px;max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.chain-ok{display:inline-block;background:#E1F5EE;color:#085041;padding:4px 10px;border-radius:999px;font-size:11px;font-weight:500}
.chain-bad{display:inline-block;background:#FCEBEB;color:#791F1F;padding:4px 10px;border-radius:999px;font-size:11px;font-weight:500}
"""


def layout(title, body, nav_active="", setup_needed=False):
    def _na(k):
        return "on" if nav_active == k else ""
    banner = ""
    if setup_needed and nav_active != "setup":
        banner = ('<div class="setup-banner"><span><b>Finish setup:</b> Open Dental keys aren\'t '
                  'connected yet, so patient and procedure lookup are off.</span>'
                  '<a href="/setup">Go to Setup →</a></div>')
    user = _current_user()
    nxt = urllib.parse.quote(_next_url())
    if user:
        chip = (
            f'<span class="user-chip" title="User #{_e(user["user_num"])}">'
            f'<span>Signed in as</span>'
            f'<span class="uname">{_e(user["display_name"])}</span>'
            f'<a href="/users/pick?next={nxt}">switch</a>'
            f'</span>'
        )
    else:
        chip = (
            f'<span class="user-chip none">'
            f'<span>Not signed in</span>'
            f'<a href="/users/pick?next={nxt}">sign in</a>'
            f'</span>'
        )
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(title)} · LabTracker</title>
<style>{_CSS}</style>
</head><body>
<nav class="nav">
  <span class="brand">LabTracker</span>
  <a class="{_na('cal')}" href="/calendar">Calendar</a>
  <a class="{_na('list')}" href="/calendar?view=list">List</a>
  <a class="{_na('audit')}" href="/audit">Audit</a>
  <a class="{_na('setup')}" href="/setup">Setup</a>
  <div class="right">
    {chip}
    <a class="btn" href="/cases/new">+ New case</a>
  </div>
</nav>
<div class="container">
{banner}
{body}
</div>
</body></html>"""


def _case_chip(case, late=False):
    """Calendar chip: tinted by case type, status shown as a dot in the top-right."""
    css = "case late" if late else "case"
    style = _cat_style(case)
    status_color = STATUS_COLOR.get(case["status"], "#878787")
    rest = _parts(case["restoration"])
    first = rest[0] if rest else ""
    shade = f" · {case['shade']}" if case["shade"] else ""
    mat = case["material"] if ("material" in case.keys() and case["material"]) else ""
    mat_bit = f" · {mat.split(',')[0].strip()}" if mat else ""
    det = f"{_e(case['tooth_or_arch'])} · {_e(first)}{_e(mat_bit)}{_e(shade)}"
    chip_style = (f"background:{style['bg']};border-color:{style['br']};color:{style['ink']}")
    dot = (f'<span class="sd" style="background:{status_color}" '
           f'title="{_e(case["status"])}"></span>')
    return (f'<a class="{css}" href="/cases/{int(case["case_id"])}" style="{chip_style}" '
            f'title="{_e(case["status"])}">'
            f'{dot}<div class="cp">{_e(case["patient_name"])}</div>'
            f'<div class="cd">{det}</div></a>')


def _mini_chip(case, late=False):
    """Compact chip for the month view."""
    style = _cat_style(case)
    status_color = STATUS_COLOR.get(case["status"], "#878787")
    cls = "mcase late" if late else "mcase"
    chip_style = f"background:{style['bg']};border-color:{style['br']};color:{style['ink']}"
    label = f"{case['patient_name'].split()[0]} · {case['tooth_or_arch']}"
    return (f'<a class="{cls}" href="/cases/{int(case["case_id"])}" style="{chip_style}" '
            f'title="{_e(case["patient_name"])} — {_e(case["status"])}">'
            f'<span class="sd" style="background:{status_color}"></span>'
            f'<span class="mn">{_e(label)}</span></a>')


def week_view(week_start, days, overdue, today, setup_needed=False):
    """days: list of 5 (date, cases)."""
    nav_prev = (week_start - dt.timedelta(days=7)).isoformat()
    nav_next = (week_start + dt.timedelta(days=7)).isoformat()
    range_text = f"{week_start.strftime('%b')} {week_start.day} – {days[-1][0].day}"

    cols = []
    for d, cases in days:
        is_today = d == today
        day_cls = "day today" if is_today else "day"
        dname = d.strftime("%a") + (" · today" if is_today else "")
        dnum = str(d.day)
        chips = "".join(_case_chip(c) for c in cases) or '<div class="empty">—</div>'
        cols.append(f'<div class="{day_cls}"><div class="day-h">'
                    f'<span class="dname">{_e(dname)}</span><span class="dnum">{dnum}</span>'
                    f'</div>{chips}</div>')

    overdue_html = ""
    if overdue:
        chips = "".join(_case_chip(c, late=True) for c in overdue[:8])
        more = f"<div class='empty'>+{len(overdue)-8} more</div>" if len(overdue) > 8 else ""
        overdue_html = (f'<div class="overdue"><b>{len(overdue)} overdue</b> — '
                        f'move these before starting new work.</div>'
                        f'<div class="week" style="margin-bottom:1rem">{chips}{more}</div>')

    status_legend = "".join(
        f'<span><span class="sw" style="background:{c};border-radius:50%;width:9px;height:9px"></span>{s}</span>'
        for s, c in STATUS_COLOR.items() if s != "Delivered"
    )
    status_legend += ('<span><span class="sw" style="background:#fff;'
                      'outline:1px solid #E24B4A;border-radius:50%;width:9px;height:9px"></span>'
                      'Overdue</span>')
    cat_legend = "".join(
        f'<span><span class="sw" style="background:{s["bg"]};border:0.5px solid {s["br"]};'
        f'border-radius:3px;width:10px;height:10px"></span>{s["label"]}</span>'
        for k, s in CATEGORY_STYLE.items() if k != "_default"
    )
    legend = (f'<div style="width:100%;color:#444;font-weight:500;margin-bottom:2px">Status</div>'
              f'{status_legend}'
              f'<div style="width:100%;color:#444;font-weight:500;margin-top:8px;margin-bottom:2px">Case type</div>'
              f'{cat_legend}')

    body = f"""
<div class="card">
  <div class="head">
    <div style="display:flex;align-items:center;gap:10px">
      <a class="arr" href="/calendar?view=week&start={nav_prev}">‹</a>
      <div class="range">{_e(range_text)}</div>
      <a class="arr" href="/calendar?view=week&start={nav_next}">›</a>
      <a class="btn sec" style="margin-left:8px" href="/calendar">Today</a>
    </div>
    <div class="views">
      <a class="on" href="/calendar?view=week">Week</a>
      <a href="/calendar?view=month">Month</a>
      <a href="/calendar?view=list">List</a>
    </div>
  </div>
  {overdue_html}
  <div class="week">{''.join(cols)}</div>
  <div class="legend">{legend}</div>
</div>
"""
    return layout("Calendar", body, "cal", setup_needed=setup_needed)


def month_view(first_day, grid, today, setup_needed=False):
    """grid: list of (date, in_month_bool, cases)."""
    nav_prev_start = (first_day.replace(day=1) - dt.timedelta(days=1)).replace(day=1).isoformat()
    next_month = (first_day.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    nav_next_start = next_month.isoformat()
    cells = ['<div class="mh">Mon</div><div class="mh">Tue</div><div class="mh">Wed</div>'
             '<div class="mh">Thu</div><div class="mh">Fri</div><div class="mh">Sat</div><div class="mh">Sun</div>']
    for d, in_month, cases in grid:
        cls = "mc"
        if not in_month:
            cls += " off"
        elif d == today:
            cls += " today"
        chips = ""
        for c in cases[:2]:
            late = bool(c["due_date"] and c["due_date"] < today.isoformat())
            chips += _mini_chip(c, late=late)
        if len(cases) > 2:
            chips += f'<span style="font-size:10px;color:#888">+{len(cases)-2} more</span>'
        cells.append(f'<div class="{cls}"><span class="mnum">{d.day}</span>{chips}</div>')

    body = f"""
<div class="card">
  <div class="head">
    <div style="display:flex;align-items:center;gap:10px">
      <a class="arr" href="/calendar?view=month&start={nav_prev_start}">‹</a>
      <div class="range">{first_day.strftime('%B %Y')}</div>
      <a class="arr" href="/calendar?view=month&start={nav_next_start}">›</a>
      <a class="btn sec" style="margin-left:8px" href="/calendar?view=month">This month</a>
    </div>
    <div class="views">
      <a href="/calendar?view=week">Week</a>
      <a class="on" href="/calendar?view=month">Month</a>
      <a href="/calendar?view=list">List</a>
    </div>
  </div>
  <div class="month">{''.join(cells)}</div>
</div>
"""
    return layout("Calendar", body, "cal", setup_needed=setup_needed)


LAB_STYLE = {
    "internal": {"bg": "#EEF4FF", "br": "#B8CAEB", "ink": "#1E3A77", "label": "Internal"},
    "external": {"bg": "#FFF4E6", "br": "#F0C98A", "ink": "#7A4A0C", "label": "External"},
}


def list_view(cases, flash=None, setup_needed=False, active_filter="all",
              sort="due", direction="asc", active_category=None,
              active_lab=None, patient_search="", active_due=None):
    today_iso = dt.date.today().isoformat()
    rows = []
    for c in cases:
        style = _cat_style(c)
        status_color = STATUS_COLOR.get(c["status"], "#878787")
        rest = ", ".join(_parts(c["restoration"]))
        shade = f" · {c['shade']}" if c["shade"] else ""
        due = c["due_date"] or "—"
        late = bool(c["due_date"] and c["due_date"] < today_iso)
        try:
            code = c["procedure_code"]
        except (KeyError, IndexError):
            code = None
        try:
            source = c["source"]
        except (KeyError, IndexError):
            source = "manual"
        code_html = f' <span class="proc-badge">{_e(code)}</span>' if code else ""
        src_html = ' <span class="sync-badge">↻ OD</span>' if source == "od_sync" else ""
        cat_tag = (f'<span class="cat-tag" style="background:rgba(255,255,255,0.65);'
                   f'color:{style["ink"]};border:0.5px solid {style["br"]}">{style["label"]}</span>')
        mat_bits = []
        mat = c["material"] if ("material" in c.keys() and c["material"]) else ""
        if mat:
            mat_bits.append(_e(mat.split(",")[0].strip()))
        try:
            mat_detail = c["material_detail"]
        except (KeyError, IndexError):
            mat_detail = None
        if mat_detail:
            mat_bits.append(f'<i style="opacity:.75">({_e(mat_detail)})</i>')
        is_sent = _material_is_sent_out(mat or "")
        sent_html = ' <span class="sent-badge">↗ sent out</span>' if is_sent else ""
        mat_html = (" · " + " ".join(mat_bits)) if mat_bits else ""
        due_html = (f'<span style="color:#A32D2D;font-weight:500">{_e(due)}</span>'
                    if late else f'<span style="color:#444">{_e(due)}</span>')

        row_style = (f"background:{style['bg']};"
                     f"border-top-color:{style['br']};border-bottom-color:{style['br']};"
                     f"color:{style['ink']}")
        first_style = f"border-left-color:{style['br']}"
        last_style = f"border-right-color:{style['br']}"
        late_cls = " row-late" if late else ""
        cid = int(c["case_id"])
        try:
            lab = c["lab_type"]
        except (KeyError, IndexError):
            lab = None
        if lab in LAB_STYLE:
            ls = LAB_STYLE[lab]
            lab_chip = (f'<span class="lab-chip" style="background:{ls["bg"]};'
                        f'color:{ls["ink"]};border:1px solid {ls["br"]}">{ls["label"]}</span>')
        else:
            lab_chip = '<span class="lab-chip lab-empty">—</span>'
        rows.append(
            f'<tr class="row{late_cls}" data-href="/cases/{cid}" '
            f'onclick="location.href=this.dataset.href" '
            f'style="cursor:pointer;{row_style}">'
            f'<td style="{first_style}">{lab_chip}</td>'
            f'<td><div style="font-weight:500">'
            f'{_e(c["patient_name"])}{cat_tag}{src_html}{sent_html}</div>'
            f'<div style="font-size:11px;opacity:.7">Chart {_e(c["chart_num"] or "—")}</div></td>'
            f'<td>{_e(c["tooth_or_arch"])}{code_html} · {_e(rest)}{mat_html}{_e(shade)}</td>'
            f'<td><span class="status-chip"><span class="sd" style="background:{status_color}"></span>'
            f'{_e(c["status"])}</span></td>'
            f'<td>{due_html}</td>'
            f'<td style="{last_style}"><a href="/cases/{cid}" '
            f'style="color:{style["ink"]};text-decoration:underline">Open</a></td></tr>'
        )
    flash_html = f'<div class="flash ok">{_e(flash)}</div>' if flash else ""

    _sort = sort if sort in ("due", "patient", "category", "status", "lab") else "due"
    _dir = "desc" if str(direction).lower() == "desc" else "asc"

    # Build the current filter state, so a header-sort click can carry it. Any
    # filter stays blank unless it's set now; the filter row inside the table
    # is a GET form, so the rest is handled by the browser.
    _current = {
        "view": "list",
    }
    if active_filter in STATUSES:
        _current["status"] = active_filter
    elif active_filter == "overdue":
        # Overdue is also a Due-range option, which is where we now expose it.
        _current["due"] = "overdue"
    if active_category:
        _current["category"] = active_category
    if active_lab:
        _current["lab"] = active_lab
    if patient_search:
        _current["q"] = patient_search
    if active_due and active_due != "overdue":
        # 'overdue' is already covered above; other ranges live under ?due=
        _current["due"] = active_due

    def _sort_url(key, next_dir):
        p = dict(_current)
        if key != "due":
            p["sort"] = key
        if next_dir == "desc":
            p["dir"] = "desc"
        return "/calendar?" + urllib.parse.urlencode(p)

    def _th(label, key):
        if _sort == key:
            next_dir = "asc" if _dir == "desc" else "desc"
            arrow = " ▾" if _dir == "desc" else " ▴"
            on_cls = " th-sort-on"
        else:
            next_dir = "asc"
            arrow = ""
            on_cls = ""
        href = _sort_url(key, next_dir)
        return (f'<th class="th-sort{on_cls}"><a href="{href}" '
                f'style="color:inherit;text-decoration:none">{_e(label)}{arrow}</a></th>')

    # Per-column filter row: one GET form for the table. Hidden inputs keep the
    # active sort. Each <select> submits on change; the patient text box submits
    # on Enter. A "Clear" link at the right drops every filter.
    def _opt(value, label, selected):
        sel = ' selected' if selected else ''
        return f'<option value="{_e(value)}"{sel}>{_e(label)}</option>'
    # Lab filter
    lab_opts = [_opt("", "Any", not active_lab),
                _opt("internal", "Internal", active_lab == "internal"),
                _opt("external", "External", active_lab == "external")]
    # Category filter
    cat_opts = [_opt("", "Any", not active_category)]
    for ckey in ("crowns", "bridges", "dentures", "partials",
                 "occlusal_guards", "stents", "retainers"):
        cat_opts.append(_opt(ckey, CATEGORY_STYLE[ckey]["label"],
                             active_category == ckey))
    # Status filter — 'Any' means every open status; 'Overdue' is in Due.
    status_opts = [_opt("", "Any open", active_filter in ("all", "overdue"))]
    for s in STATUSES:
        status_opts.append(_opt(s, s, active_filter == s))
    # Due filter
    _active_due_eff = active_due or ("overdue" if active_filter == "overdue" else "")
    due_opts = [_opt("", "Any", not _active_due_eff),
                _opt("today", "Today", _active_due_eff == "today"),
                _opt("this_week", "This week", _active_due_eff == "this_week"),
                _opt("next_7", "Next 7 days", _active_due_eff == "next_7"),
                _opt("overdue", "Overdue", _active_due_eff == "overdue")]

    hidden = [('<input type="hidden" name="view" value="list">')]
    if _sort != "due":
        hidden.append(f'<input type="hidden" name="sort" value="{_e(_sort)}">')
    if _dir == "desc":
        hidden.append(f'<input type="hidden" name="dir" value="desc">')
    hidden_html = "".join(hidden)

    filter_row = (
        f'<tr class="filter-row">'
        f'<td><select name="lab" onchange="this.form.submit()">{"".join(lab_opts)}</select></td>'
        f'<td><input type="text" name="q" value="{_e(patient_search)}" '
        f'placeholder="Patient / chart…" class="col-search"></td>'
        f'<td><select name="category" onchange="this.form.submit()">{"".join(cat_opts)}</select></td>'
        f'<td><select name="status" onchange="this.form.submit()">{"".join(status_opts)}</select></td>'
        f'<td><select name="due" onchange="this.form.submit()">{"".join(due_opts)}</select></td>'
        f'<td style="text-align:right">'
        f'<a class="btn-link" href="/calendar?view=list">Clear</a></td>'
        f'</tr>'
    )

    title_parts = ["Cases"]
    if active_lab:
        title_parts.append(f"· {LAB_STYLE[active_lab]['label']} lab")
    if active_category:
        title_parts.append(f"· {CATEGORY_STYLE[active_category]['label']}s")
    if active_filter in STATUSES:
        title_parts.append(f"· {active_filter}")
    if _active_due_eff == "overdue":
        title_parts.append("· Overdue")
    elif _active_due_eff == "today":
        title_parts.append("· Due today")
    elif _active_due_eff == "this_week":
        title_parts.append("· Due this week")
    elif _active_due_eff == "next_7":
        title_parts.append("· Next 7 days")
    if patient_search:
        title_parts.append(f"· matching \u201c{patient_search}\u201d")
    title = " ".join(title_parts)

    body = f"""
<div class="card">
  {flash_html}
  <div class="head">
    <div class="range">{_e(title)} ({len(cases)})</div>
    <div style="display:flex;gap:8px;align-items:center">
      <form method="post" action="/sync/run" style="margin:0">
        <button class="btn sec" type="submit" title="Pull newly-Completed OD procedures now">↻ Sync OD</button>
      </form>
      <div class="views">
        <a href="/calendar?view=week">Week</a>
        <a href="/calendar?view=month">Month</a>
        <a class="on" href="/calendar?view=list">List</a>
      </div>
    </div>
  </div>
  <form method="get" action="/calendar" class="list-filter-form">
    {hidden_html}
    <table class="list-tbl">
      <thead>
        <tr>{_th("Lab","lab")}{_th("Patient","patient")}{_th("Case","category")}{_th("Status","status")}{_th("Due","due")}<th></th></tr>
        {filter_row}
      </thead>
      <tbody>{''.join(rows) or '<tr><td colspan=6 class="empty">No cases match. <a href="/calendar?view=list">Clear filters</a>.</td></tr>'}</tbody>
    </table>
  </form>
</div>
"""
    return layout("Open cases", body, "list", setup_needed=setup_needed)


def new_case_form(error=None, form=None, has_od=False, setup_needed=False):
    form = form or {}
    picked_r = form.get("restoration", "")
    picked_m = form.get("material", "")
    picked_s = form.get("starting_status", "Impression")
    picked_custom = form.get("material_detail", "")

    def _radio(name, group, checked=False, cls_extra=""):
        a = "checked" if checked else ""
        return (f'<label class="opt r {cls_extra}">'
                f'<input type="radio" name="{group}" value="{_e(name)}" {a}>'
                f'<span class="b"></span>{_e(name)}</label>')

    restos = "".join(_radio(n, "restoration", checked=(n == picked_r)) for n in RESTORATIONS)
    statuses = "".join(_radio(n, "starting_status", checked=(n == picked_s))
                       for n in STATUSES if n != "Delivered")

    err_html = f'<div class="flash err">{_e(error)}</div>' if error else ""

    patient_block = f"""
<div class="field">
  <label class="label">Patient <span class="hint">type a name, chart # or PatNum</span></label>
  <div class="search-wrap">
    <input class="in" id="pat-q" placeholder="Smith, or 4821" autocomplete="off"
           value="{_e(form.get('patient_query',''))}">
    <div class="search-results" id="pat-r"></div>
  </div>
  <input type="hidden" name="pat_num" id="pat-num" value="{_e(form.get('pat_num',''))}">
  <input type="hidden" name="patient_name" id="pat-name" value="{_e(form.get('patient_name',''))}">
  <input type="hidden" name="chart_num" id="pat-chart" value="{_e(form.get('chart_num',''))}">
  <div class="picked" id="pat-picked" style="{'' if form.get('pat_num') else 'display:none'}">
    Patient selected: <b id="pat-picked-text">{_e(form.get('patient_name',''))}</b>
    <span style="color:#555"> · PatNum {_e(form.get('pat_num',''))}</span>
  </div>
</div>

<div class="proc-block" id="proc-block">
  <div class="proc-head">
    <span>Open Dental procedures <span class="hint">pick one to fill procedure code and tooth below</span></span>
    <span id="proc-status" style="font-weight:400">loading…</span>
  </div>
  <div class="proc-list" id="proc-list"></div>
  <input type="hidden" name="procedure_code" id="proc-code" value="{_e(form.get('procedure_code',''))}">
  <input type="hidden" name="procedure_desc" id="proc-desc" value="{_e(form.get('procedure_desc',''))}">
  <input type="hidden" name="proc_num"       id="proc-num"  value="{_e(form.get('proc_num',''))}">
</div>
"""
    # Patient search + procedure picker JS. Both hit /api/patients/*.
    js = """
<script>
(function(){
  const q = document.getElementById('pat-q'),
        r = document.getElementById('pat-r'),
        pn = document.getElementById('pat-num'),
        pname = document.getElementById('pat-name'),
        pchart = document.getElementById('pat-chart'),
        picked = document.getElementById('pat-picked'),
        pickedT = document.getElementById('pat-picked-text'),
        procBlock = document.getElementById('proc-block'),
        procList = document.getElementById('proc-list'),
        procStat = document.getElementById('proc-status'),
        procCode = document.getElementById('proc-code'),
        procDesc = document.getElementById('proc-desc'),
        procNum = document.getElementById('proc-num'),
        toothIn = document.getElementById('tooth-in'),
        dueIn = document.getElementById('due-date'),
        dueHint = document.getElementById('due-hint');
  let dueUserEdited = !!(dueIn && dueIn.value);
  if (dueIn) dueIn.addEventListener('input', () => { dueUserEdited = true; });
  let t = null;

  function esc(s){ return String(s==null?'':s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }

  function clearProcs(){
    procBlock.classList.remove('on');
    procList.innerHTML = '';
    procCode.value = ''; procDesc.value = ''; procNum.value = '';
  }

  async function loadDueSuggestion(patNum){
    if (!dueIn) return;
    dueHint.textContent = 'checking appointments…';
    try {
      const res = await fetch('/api/patients/' + encodeURIComponent(patNum) + '/next_appointment');
      const data = await res.json();
      if (!data.ok) { dueHint.textContent = data.error || 'appointment check failed'; return; }
      if (!dueUserEdited) { dueIn.value = data.due_suggested; }
      const aptBit = data.next_apt ? ('next appt ' + data.next_apt) : 'no scheduled appt';
      dueHint.textContent = aptBit + ' · due set from ' + data.reason;
    } catch(e) { dueHint.textContent = 'appointment check failed'; }
  }

  async function loadProcs(patNum){
    procBlock.classList.add('on');
    procStat.textContent = 'loading…';
    procList.innerHTML = '';
    try {
      const res = await fetch('/api/patients/' + encodeURIComponent(patNum) + '/procedures');
      const data = await res.json();
      if (!data.ok) { procStat.textContent = data.error || 'unavailable'; return; }
      if (!data.rows.length) { procStat.textContent = 'no TP or Complete procedures'; procList.innerHTML = '<div class="proc-empty">Nothing to pick from.</div>'; return; }
      procStat.textContent = data.rows.length + ' procedures';
      procList.innerHTML = data.rows.map(p => {
        const cls = p.Status === 'TP' ? 'tp' : 'c';
        const tooth = p.ToothNum ? '#' + p.ToothNum : '—';
        return `<div class="proc-item" data-code="${esc(p.ProcCode)}" data-desc="${esc(p.Desc)}" data-pnum="${esc(p.ProcNum)}" data-tooth="${esc(p.ToothNum)}">
          <span class="proc-date">${esc(p.ProcDate)}</span>
          <span class="proc-status ${cls}">${esc(p.Status)}</span>
          <span class="proc-code">${esc(p.ProcCode)}</span>
          <span class="proc-desc">${esc(p.Desc)}</span>
          <span class="proc-tooth">${esc(tooth)}</span>
        </div>`;
      }).join('');
    } catch(e) {
      procStat.textContent = 'request failed'; procList.innerHTML = '';
    }
  }

  q.addEventListener('input', () => {
    clearTimeout(t);
    pn.value = ''; pname.value = ''; pchart.value = ''; picked.style.display = 'none';
    clearProcs();
    const v = q.value.trim();
    if (!v) { r.classList.remove('on'); r.innerHTML=''; return; }
    t = setTimeout(async () => {
      try {
        const res = await fetch('/api/patients/search?q=' + encodeURIComponent(v));
        const data = await res.json();
        if (!data.ok) { r.innerHTML = '<div class="pr"><em>' + esc(data.error||'Search unavailable') + '</em></div>'; r.classList.add('on'); return; }
        if (!data.rows.length) { r.innerHTML = '<div class="pr"><em>No matches</em></div>'; r.classList.add('on'); return; }
        r.innerHTML = data.rows.map(row => {
          return `<div class="pr" data-pn="${esc(row.PatNum)}" data-name="${esc(row.FName + ' ' + row.LName)}" data-chart="${esc(row.ChartNumber||'')}">
            <div class="pn">${esc(row.LName)}, ${esc(row.FName)}</div>
            <div class="px">Chart ${esc(row.ChartNumber||'—')} · PatNum ${esc(row.PatNum)} · DOB ${esc(row.Birthdate||'—')}</div>
          </div>`;
        }).join('');
        r.classList.add('on');
      } catch(e) {
        r.innerHTML = '<div class="pr"><em>Search failed</em></div>'; r.classList.add('on');
      }
    }, 250);
  });

  r.addEventListener('click', (e) => {
    const row = e.target.closest('.pr'); if (!row || !row.dataset.pn) return;
    pn.value = row.dataset.pn;
    pname.value = row.dataset.name;
    pchart.value = row.dataset.chart;
    pickedT.textContent = row.dataset.name;
    picked.querySelector('span').textContent = ' · PatNum ' + row.dataset.pn;
    picked.style.display = '';
    q.value = row.dataset.name;
    r.classList.remove('on');
    loadProcs(row.dataset.pn);
    loadDueSuggestion(row.dataset.pn);
  });

  procList.addEventListener('click', (e) => {
    const row = e.target.closest('.proc-item'); if (!row) return;
    procList.querySelectorAll('.proc-item.picked').forEach(el => el.classList.remove('picked'));
    row.classList.add('picked');
    procCode.value = row.dataset.code;
    procDesc.value = row.dataset.desc;
    procNum.value = row.dataset.pnum;
    const tooth = row.dataset.tooth;
    if (tooth && !toothIn.value) toothIn.value = '#' + tooth;
    else if (tooth) toothIn.value = '#' + tooth;
  });

  if (pn.value) { loadProcs(pn.value); loadDueSuggestion(pn.value); }
})();
</script>
"""

    # Material-picker JS: show only the materials for the currently-picked restoration, with
    # custom-text input and a "sent to 3rd-party lab" hint. Runs whether or not OD is on.
    material_js = f"""
<script>
(function(){{
  const MAT_MAP = {MATERIALS_JSON};
  const PICKED_MAT = {_json.dumps(picked_m)};
  const PICKED_CUSTOM = {_json.dumps(picked_custom)};
  const wrap = document.getElementById('mat-wrap'),
        empty = document.getElementById('mat-empty'),
        opts = document.getElementById('mat-opts'),
        customBlock = document.getElementById('mat-custom'),
        customIn = document.getElementById('mat-detail'),
        sentInfo = document.getElementById('mat-info');
  function esc(s){{ return String(s==null?'':s).replace(/[&<>"]/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[c])); }}

  function render(restoration){{
    const mats = MAT_MAP[restoration] || [];
    customBlock.classList.remove('on');
    sentInfo.classList.remove('on');
    if (!mats.length){{
      empty.style.display = restoration ? 'none' : 'block';
      opts.innerHTML = '';
      if (restoration){{
        opts.innerHTML = '<div style="padding:8px;color:#888;font-size:12px">No preset materials for this restoration — leave material blank.</div>';
      }}
      return;
    }}
    empty.style.display = 'none';
    opts.innerHTML = mats.map(m => {{
      const picked = (m.label === PICKED_MAT);
      return `<label class="opt r"><input type="radio" name="material" value="${{esc(m.label)}}" ${{picked?'checked':''}} data-custom="${{m.custom?1:0}}" data-sentout="${{m.sent_out?1:0}}"><span class="b"></span>${{esc(m.label)}}</label>`;
    }}).join('');
    syncExtras();
  }}

  function syncExtras(){{
    const picked = opts.querySelector('input[name="material"]:checked');
    customBlock.classList.toggle('on', !!(picked && picked.dataset.custom === '1'));
    sentInfo.classList.toggle('on', !!(picked && picked.dataset.sentout === '1'));
    if (picked && picked.dataset.custom === '1' && PICKED_CUSTOM){{ customIn.value = PICKED_CUSTOM; }}
  }}

  // On restoration change, swap materials.
  document.querySelectorAll('input[name="restoration"]').forEach(el => {{
    el.addEventListener('change', e => render(e.target.value));
  }});
  // On material change, toggle custom/sent-out hints.
  opts.addEventListener('change', syncExtras);

  const initial = document.querySelector('input[name="restoration"]:checked');
  if (initial){{ render(initial.value); }}
}})();
</script>
"""
    offline = "" if has_od else """
<div class="flash err" style="background:#FAEEDA;color:#854F0B">
  Open Dental API keys aren't set — patient search and procedure auto-fill are off. Type the
  fields below manually, or add keys to config.toml.
</div>
<div class="field inline">
  <div><label class="label">PatNum</label>
    <input class="in" name="pat_num" value="%s" required></div>
  <div><label class="label">Chart #</label>
    <input class="in" name="chart_num" value="%s"></div>
</div>
<div class="field">
  <label class="label">Patient name</label>
  <input class="in" name="patient_name" value="%s" required>
</div>
<div class="field inline">
  <div><label class="label">Procedure code <span class="hint">e.g. D2740</span></label>
    <input class="in" name="procedure_code" value="%s"></div>
  <div><label class="label">Procedure description</label>
    <input class="in" name="procedure_desc" value="%s"></div>
</div>
""" % (_e(form.get('pat_num','')), _e(form.get('chart_num','')), _e(form.get('patient_name','')),
       _e(form.get('procedure_code','')), _e(form.get('procedure_desc','')))

    body = f"""
<div class="card">
  <div class="head"><div class="range">New case</div><a class="btn sec" href="/calendar">Cancel</a></div>
  {err_html}
  <form method="post" action="/cases">
    {patient_block if has_od else offline}

    <div class="field inline">
      <div><label class="label">Tooth or arch</label>
        <input class="in" name="tooth_or_arch" id="tooth-in" value="{_e(form.get('tooth_or_arch',''))}" required placeholder="#14 or Upper"></div>
      <div><label class="label">Shade</label>
        <input class="in" name="shade" value="{_e(form.get('shade',''))}" placeholder="A2"></div>
    </div>

    <div class="field">
      <label class="label">Restoration <span class="hint">pick one</span></label>
      <div class="opts">{restos}</div>
    </div>

    <div class="field" id="mat-wrap">
      <label class="label">Material <span class="hint">options come from the restoration above</span></label>
      <div id="mat-empty" style="padding:8px;color:#888;font-size:12px">Pick a restoration first.</div>
      <div class="opts" id="mat-opts"></div>
      <div class="mat-custom" id="mat-custom">
        <label class="label" style="margin-top:8px">Custom material / details</label>
        <input class="in" name="material_detail" id="mat-detail" value="{_e(picked_custom)}"
               placeholder="e.g. Trilor PEEK framework — Dr. Smith spec">
      </div>
      <div class="mat-info" id="mat-info">
        This case is going to a 3rd-party lab; it still tracks here but no in-house milling/printing is needed.
      </div>
    </div>

    <div class="field inline">
      <div><label class="label">Due date <span class="hint" id="due-hint">pick a patient first</span></label>
        <input class="in" type="date" name="due_date" id="due-date" value="{_e(form.get('due_date',''))}"></div>
      <div><label class="label">Starting status <span class="hint">pick one</span></label>
        <div class="opts" style="grid-template-columns:repeat(auto-fit, minmax(110px, 1fr))">{statuses}</div></div>
    </div>

    <div class="field">
      <label class="label">Lab <span class="hint">internal in-house mill, external 3rd-party lab</span></label>
      <div class="opts" style="grid-template-columns:repeat(3,1fr)">
        <label class="opt"><input type="radio" name="lab_type" value=""{(" checked" if (form.get("lab_type") or "") == "" else "")}><span>Unset</span></label>
        <label class="opt"><input type="radio" name="lab_type" value="internal"{(" checked" if form.get("lab_type") == "internal" else "")}><span>Internal</span></label>
        <label class="opt"><input type="radio" name="lab_type" value="external"{(" checked" if form.get("lab_type") == "external" else "")}><span>External</span></label>
      </div>
    </div>

    <div class="field">
      <label class="label">Notes</label>
      <textarea class="ta" name="notes">{_e(form.get('notes',''))}</textarea>
    </div>

    <div class="foot">
      <a class="btn sec" href="javascript:history.back()" onclick="history.back();return false">Cancel</a>
      <button class="btn" type="submit">Save case</button>
    </div>
  </form>
</div>
{js if has_od else ''}
{material_js}
"""
    return layout("New case", body, "", setup_needed=setup_needed)


def case_detail(case, events, next_status, flash=None, setup_needed=False):
    initials = "".join(p[0] for p in case["patient_name"].split()[:2]).upper() or "?"
    style = _cat_style(case)
    rest = ", ".join(_parts(case["restoration"]))
    mat_raw = case["material"] or ""
    mat = ", ".join(_parts(mat_raw))
    try:
        mat_detail = case["material_detail"]
    except (KeyError, IndexError):
        mat_detail = None
    mat_display = _e(mat) if mat else "<span style='color:#888'>—</span>"
    if mat_detail:
        mat_display += f' <span style="opacity:.7">({_e(mat_detail)})</span>'
    sent_badge = (' <span class="sent-badge">↗ Sent to 3rd-party lab</span>'
                  if _material_is_sent_out(mat_raw) else "")
    due = case["due_date"] or "—"
    late = (case["due_date"] and case["due_date"] < dt.date.today().isoformat()
            and case["status"] != "Delivered")
    due_html = f'<span style="color:#A32D2D;font-weight:500">{_e(due)} · overdue</span>' if late else _e(due)
    status_color = STATUS_COLOR.get(case["status"], "#878787")

    hist_items = []
    for i, ev in enumerate(events):
        dot = "dot now" if i == 0 else "dot"
        when = ev["at"][:16].replace("T", " ")
        main = _e(ev["note"] or f"{ev['kind']} {ev['status_to'] or ''}")
        by = f" by {_e(ev['by_ws'])}" if ev["by_ws"] else ""
        hist_items.append(f'<li><span class="{dot}"></span><div><div>{main}{by}</div>'
                          f'<div class="w">{_e(when)}</div></div></li>')

    adv_btn = ""
    if next_status:
        adv_btn = (f'<form method="post" action="/cases/{int(case["case_id"])}/advance" style="margin:0">'
                   f'<button class="btn go" type="submit">Advance to {_e(next_status)} →</button></form>')
    else:
        adv_btn = '<span style="font-size:12px;color:#888">No further status</span>'

    try:
        source = case["source"]
    except (KeyError, IndexError):
        source = "manual"
    src_badge = ' <span class="sync-badge">↻ OD</span>' if source == "od_sync" else ""

    edit_btn = f'<a class="btn sec" href="/cases/{int(case["case_id"])}/edit">Edit</a>'
    del_btn = (f'<form method="post" action="/cases/{int(case["case_id"])}/delete" '
               f'style="margin:0" onsubmit="return confirm(\'Delete this case? This cannot be undone.\')">'
               f'<button class="btn danger" type="submit">Delete</button></form>')

    flash_html = f'<div class="flash ok">{_e(flash)}</div>' if flash else ""

    cat_tag = (f'<span class="cat-tag" style="background:{style["bg"]};color:{style["ink"]};'
               f'border:0.5px solid {style["br"]}">{style["label"]}</span>')
    header_style = (f"background:{style['bg']};border-radius:10px;padding:14px 16px;"
                    f"border:0.5px solid {style['br']};color:{style['ink']}")
    body = f"""
<div class="card">
  {flash_html}
  <div class="head" style="{header_style};border-bottom:0.5px solid {style['br']}">
    <div style="display:flex;align-items:center;gap:12px">
      <span class="avatar" style="background:rgba(255,255,255,0.7);color:{style['ink']}">{_e(initials)}</span>
      <div>
        <div style="font-weight:500;font-size:15px">{_e(case["patient_name"])}{cat_tag}{src_badge}{sent_badge}</div>
        <div style="font-size:12px;opacity:.8">Chart {_e(case["chart_num"] or "—")} · PatNum {int(case["pat_num"])} · Case #{int(case["case_id"]):04d}</div>
      </div>
    </div>
    <div style="display:flex;gap:6px">{edit_btn}{del_btn}<a class="btn sec" href="/calendar?view=list" onclick="history.back();return false">Back</a></div>
  </div>
  <div class="specs">
    <div class="sk">Lab</div><div>{_lab_cell(case)}</div>
    <div class="sk">Tooth</div><div>{_e(case["tooth_or_arch"])}</div>
    <div class="sk">Procedure</div><div>{_proc_cell(case)}</div>
    <div class="sk">Restoration</div><div>{_e(rest)}</div>
    <div class="sk">Material</div><div>{mat_display}</div>
    <div class="sk">Shade</div><div>{_e(case["shade"] or "—")}</div>
    <div class="sk">Due</div><div>{due_html}</div>
    <div class="sk">Notes</div><div>{_e(case["notes"] or "—")}</div>
  </div>
  <div class="status-bar">
    <div style="display:flex;align-items:center;gap:10px">
      <span class="sd" style="width:14px;height:14px;border-radius:50%;background:{status_color};display:inline-block;box-shadow:0 0 0 2px #fff,0 0 0 3px {status_color}44"></span>
      <div><div style="font-size:12px;color:#666">Current status</div>
        <div style="font-size:14px;font-weight:500;margin-top:2px">{_e(case["status"])}</div></div>
    </div>
    {adv_btn}
  </div>
  <div style="font-size:12px;color:#888;text-transform:uppercase;letter-spacing:.06em;margin:0 0 .5rem">History</div>
  <ul class="hist">{''.join(hist_items)}</ul>
</div>
"""
    return layout(f"Case #{int(case['case_id']):04d} · {case['patient_name']}", body, "",
                  setup_needed=setup_needed)


def edit_case_form(case, error=None, form=None, setup_needed=False):
    """Edit existing case. Patient identity is locked; everything downstream is editable.

    `form` (dict) is the re-submitted form data on validation error; `case` (sqlite3.Row) is
    always the source of truth when `form` is None.
    """
    form = form or {}
    def v(k, default=""):
        """Current value: form data wins (after a validation error), else the DB row."""
        if k in form:
            return form.get(k) or ""
        try:
            return case[k] or ""
        except (KeyError, IndexError):
            return default

    style = _cat_style(case)
    initials = "".join(p[0] for p in case["patient_name"].split()[:2]).upper() or "?"

    picked_rest = v("restoration")
    picked_mat = v("material")
    picked_custom = v("material_detail")
    picked_status = v("status") or case["status"]

    def _radio(name, group, checked=False):
        a = "checked" if checked else ""
        return (f'<label class="opt r">'
                f'<input type="radio" name="{group}" value="{_e(name)}" {a}>'
                f'<span class="b"></span>{_e(name)}</label>')

    restos = "".join(_radio(n, "restoration", checked=(n == picked_rest)) for n in RESTORATIONS)
    statuses = "".join(_radio(n, "status", checked=(n == picked_status)) for n in STATUSES)

    err_html = f'<div class="flash err">{_e(error)}</div>' if error else ""
    cat_tag = (f'<span class="cat-tag" style="background:{style["bg"]};color:{style["ink"]};'
               f'border:0.5px solid {style["br"]}">{style["label"]}</span>')
    header_style = (f"background:{style['bg']};border-radius:10px;padding:14px 16px;"
                    f"border:0.5px solid {style['br']};color:{style['ink']}")

    try:
        source = case["source"] or "manual"
    except (KeyError, IndexError):
        source = "manual"
    src_badge = ' <span class="sync-badge">↻ OD</span>' if source == "od_sync" else ""

    material_js = f"""
<script>
(function(){{
  const MAT_MAP = {MATERIALS_JSON};
  const PICKED_MAT = {_json.dumps(picked_mat)};
  const PICKED_CUSTOM = {_json.dumps(picked_custom)};
  const empty = document.getElementById('mat-empty'),
        opts = document.getElementById('mat-opts'),
        customBlock = document.getElementById('mat-custom'),
        customIn = document.getElementById('mat-detail'),
        sentInfo = document.getElementById('mat-info');
  function esc(s){{ return String(s==null?'':s).replace(/[&<>"]/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[c])); }}

  function render(restoration){{
    const mats = MAT_MAP[restoration] || [];
    customBlock.classList.remove('on');
    sentInfo.classList.remove('on');
    if (!mats.length){{
      empty.style.display = restoration ? 'none' : 'block';
      opts.innerHTML = restoration ? '<div style="padding:8px;color:#888;font-size:12px">No preset materials for this restoration — leave material blank.</div>' : '';
      return;
    }}
    empty.style.display = 'none';
    opts.innerHTML = mats.map(m => {{
      const picked = (m.label === PICKED_MAT);
      return `<label class="opt r"><input type="radio" name="material" value="${{esc(m.label)}}" ${{picked?'checked':''}} data-custom="${{m.custom?1:0}}" data-sentout="${{m.sent_out?1:0}}"><span class="b"></span>${{esc(m.label)}}</label>`;
    }}).join('');
    syncExtras();
  }}
  function syncExtras(){{
    const picked = opts.querySelector('input[name="material"]:checked');
    customBlock.classList.toggle('on', !!(picked && picked.dataset.custom === '1'));
    sentInfo.classList.toggle('on', !!(picked && picked.dataset.sentout === '1'));
    if (picked && picked.dataset.custom === '1' && PICKED_CUSTOM){{ customIn.value = PICKED_CUSTOM; }}
  }}
  document.querySelectorAll('input[name="restoration"]').forEach(el => {{
    el.addEventListener('change', e => render(e.target.value));
  }});
  opts.addEventListener('change', syncExtras);
  const initial = document.querySelector('input[name="restoration"]:checked');
  if (initial){{ render(initial.value); }}
}})();
</script>
"""

    body = f"""
<div class="card">
  {err_html}
  <div class="head" style="{header_style};border-bottom:0.5px solid {style['br']}">
    <div style="display:flex;align-items:center;gap:12px">
      <span class="avatar" style="background:rgba(255,255,255,0.7);color:{style['ink']}">{_e(initials)}</span>
      <div>
        <div style="font-weight:500;font-size:15px">Edit · {_e(case["patient_name"])}{cat_tag}{src_badge}</div>
        <div style="font-size:12px;opacity:.8">Chart {_e(case["chart_num"] or "—")} · PatNum {int(case["pat_num"])} · Case #{int(case["case_id"]):04d}</div>
      </div>
    </div>
    <a class="btn sec" href="/cases/{int(case["case_id"])}">Cancel</a>
  </div>

  <form method="post" action="/cases/{int(case["case_id"])}/edit">
    <div class="field inline">
      <div><label class="label">Tooth or arch</label>
        <input class="in" name="tooth_or_arch" value="{_e(v('tooth_or_arch'))}" required></div>
      <div><label class="label">Shade</label>
        <input class="in" name="shade" value="{_e(v('shade'))}" placeholder="A2"></div>
    </div>

    <div class="field inline">
      <div><label class="label">Procedure code <span class="hint">e.g. D2740</span></label>
        <input class="in" name="procedure_code" value="{_e(v('procedure_code'))}"></div>
      <div><label class="label">Procedure description</label>
        <input class="in" name="procedure_desc" value="{_e(v('procedure_desc'))}"></div>
    </div>

    <div class="field">
      <label class="label">Restoration <span class="hint">pick one</span></label>
      <div class="opts">{restos}</div>
    </div>

    <div class="field" id="mat-wrap">
      <label class="label">Material <span class="hint">options come from the restoration above</span></label>
      <div id="mat-empty" style="padding:8px;color:#888;font-size:12px;display:none">Pick a restoration first.</div>
      <div class="opts" id="mat-opts"></div>
      <div class="mat-custom" id="mat-custom">
        <label class="label" style="margin-top:8px">Custom material / details</label>
        <input class="in" name="material_detail" id="mat-detail" value="{_e(picked_custom)}"
               placeholder="e.g. Trilor PEEK framework — Dr. Smith spec">
      </div>
      <div class="mat-info" id="mat-info">
        This case is going to a 3rd-party lab; it still tracks here but no in-house milling/printing is needed.
      </div>
    </div>

    <div class="field inline">
      <div><label class="label">Due date</label>
        <input class="in" type="date" name="due_date" value="{_e(v('due_date'))}"></div>
      <div><label class="label">Status <span class="hint">move forward or back</span></label>
        <div class="opts" style="grid-template-columns:repeat(auto-fit, minmax(110px, 1fr))">{statuses}</div></div>
    </div>

    <div class="field">
      <label class="label">Lab <span class="hint">internal in-house mill, external 3rd-party lab</span></label>
      <div class="opts" style="grid-template-columns:repeat(3,1fr)">
        <label class="opt"><input type="radio" name="lab_type" value=""{(" checked" if (v('lab_type') or '') == '' else "")}><span>Unset</span></label>
        <label class="opt"><input type="radio" name="lab_type" value="internal"{(" checked" if v('lab_type') == 'internal' else "")}><span>Internal</span></label>
        <label class="opt"><input type="radio" name="lab_type" value="external"{(" checked" if v('lab_type') == 'external' else "")}><span>External</span></label>
      </div>
    </div>

    <div class="field">
      <label class="label">Notes</label>
      <textarea class="ta" name="notes">{_e(v('notes'))}</textarea>
    </div>

    <div class="foot">
      <a class="btn sec" href="/cases/{int(case["case_id"])}">Cancel</a>
      <button class="btn" type="submit">Save changes</button>
    </div>
  </form>
</div>
{material_js}
"""
    return layout(f"Edit · {case['patient_name']}", body, "", setup_needed=setup_needed)


def _mask_key(k):
    if not k:
        return "not set"
    return f"last 4: {_e(k[-4:])}"


def setup_page(*, od_status, google_status, web_info, sync_info, update_info,
               flash=None, error=None, test_result=None, update_preview=None):
    """od_status / google_status: dicts with keys {state ('ok'|'off'|'err'), label, detail}."""
    def dot(s):
        return f'<span class="status-dot {s}"></span>'

    flash_html = f'<div class="flash ok">{_e(flash)}</div>' if flash else ""
    error_html = f'<div class="flash err">{_e(error)}</div>' if error else ""
    test_html = ""
    if test_result:
        klass = "ok" if test_result.get("ok") else "err"
        test_html = f'<div class="flash {klass}">{_e(test_result["message"])}</div>'

    body = f"""
<div class="card">
  {flash_html}{error_html}{test_html}

  <div class="head">
    <div class="range">Setup</div>
    <div style="font-size:12px;color:#888">Each office fills this in once. Keys stay on this PC.</div>
  </div>

  <div class="status-row">
    <span class="sl">Open Dental</span>
    <span class="sv">{dot(od_status["state"])}<b style="font-weight:500">{_e(od_status["label"])}</b>
      <div class="sm">{_e(od_status["detail"])}</div></span>
    <form method="post" action="/setup/test-od" style="margin:0">
      <button class="btn sec" type="submit">Test</button>
    </form>
  </div>

  <div class="status-row">
    <span class="sl">Google Workspace</span>
    <span class="sv">{dot(google_status["state"])}<b style="font-weight:500">{_e(google_status["label"])}</b>
      <div class="sm">{_e(google_status["detail"])}</div></span>
    <span></span>
  </div>

  <div class="section-h">Open Dental API</div>
  <div class="help">
    Developer key + Customer key for the HQ-hosted OD API at
    <code>https://api.opendental.com/api/v1</code>. Stored in
    <code>{_e(str(web_info["secrets_path"]))}</code> on this PC. Nothing leaves the network
    until it reaches Open Dental.
  </div>

  <form method="post" action="/setup" style="margin-top:8px">
    <input type="hidden" name="section" value="opendental">
    <div class="field inline">
      <div>
        <label class="label">Developer key <span class="hint">{_e(_mask_key(od_status["dev_key"]))}</span></label>
        <input class="in" type="password" name="od_developer_key" placeholder="leave empty to keep current"
               autocomplete="off">
      </div>
      <div>
        <label class="label">Customer key <span class="hint">{_e(_mask_key(od_status["cus_key"]))}</span></label>
        <input class="in" type="password" name="od_customer_key" placeholder="leave empty to keep current"
               autocomplete="off">
      </div>
    </div>
    <div class="foot" style="justify-content:space-between">
      <button class="btn danger" type="submit" name="clear" value="opendental"
              onclick="return confirm('Clear the Open Dental keys from this PC?')">Clear keys</button>
      <button class="btn" type="submit">Save OD keys</button>
    </div>
  </form>

  <details>
    <summary>How to get these keys</summary>
    <div class="help">
      1. Sign in to the <a href="https://api.opendental.com/portal/" target="_blank">OD Developer Portal</a>
         and copy your <b>Developer key</b>.<br>
      2. Still in the portal, create a <b>Customer key</b> for this office with permissions:
         patient (read), procedurelog (read), appointment (read), procedurecode (read).<br>
      3. In Open Dental: <b>Setup → Advanced Setup → API</b>, enable the API, and add this customer key.<br>
      4. Paste both above and click <b>Save</b>, then <b>Test</b>.
    </div>
  </details>

  <div class="section-h">Google Workspace (service account)</div>
  <div class="help">
    Used for optional Sheets backups and exports. A <b>service account</b> is the standard
    way to give a server app access to Google without an interactive login. Each time the
    backup runs, it writes as this account — never as a staff user. The JSON file you paste
    below is stored on this PC only.
  </div>

  <form method="post" action="/setup" style="margin-top:8px">
    <input type="hidden" name="section" value="google">
    <div class="field">
      <label class="label">Service account JSON <span class="hint">paste the whole file contents</span></label>
      <textarea class="ta" name="google_service_account_json" rows="8"
                placeholder='{{&quot;type&quot;: &quot;service_account&quot;, &quot;project_id&quot;: &quot;...&quot;, ...}}'
                style="font-family:'SF Mono',Consolas,monospace;font-size:12px"></textarea>
    </div>
    <div class="field">
      <label class="label">Backup spreadsheet ID <span class="hint">optional — the Sheet you shared with the service account</span></label>
      <input class="in" name="google_backup_sheet_id"
             value="{_e(google_status.get('backup_sheet_id', '') or '')}"
             placeholder="1AbCdEf... (from the Sheet's URL)">
    </div>
    <div class="foot" style="justify-content:space-between">
      <button class="btn danger" type="submit" name="clear" value="google"
              onclick="return confirm('Disconnect Google from this PC?')">Disconnect Google</button>
      <button class="btn" type="submit">Save Google settings</button>
    </div>
  </form>

  <details>
    <summary>How to create a service account (one-time, ~5 min)</summary>
    <div class="help">
      1. Go to the <a href="https://console.cloud.google.com/" target="_blank">Google Cloud Console</a>,
         sign in with your Workspace admin.<br>
      2. Create a new project (or reuse one), then <b>APIs &amp; Services → Enable APIs</b>, enable
         <b>Google Sheets API</b> and <b>Google Drive API</b>.<br>
      3. <b>IAM &amp; Admin → Service accounts → Create service account</b>. Skip the "Grant access"
         step. Click the new account, then <b>Keys → Add Key → Create new key → JSON</b>; a JSON file
         downloads.<br>
      4. Open that file, copy its whole contents, and paste it above.<br>
      5. In Google Drive, create the backup Sheet. <b>Share</b> it with the service account's email
         (shown on this page after you save), with <b>Editor</b> permission.<br>
      6. Copy the Sheet's ID from its URL (<code>docs.google.com/spreadsheets/d/<b>THIS_PART</b>/edit</code>)
         and paste it above.
    </div>
    <div class="help">
      Why a service account and not "sign in with Google"? Backups run unattended; a service
      account doesn't need anyone to be logged in. It also keeps access tied to the practice's
      own GCP project, so you can revoke it any time from the Cloud Console.
    </div>
  </details>

  <div class="section-h">This install</div>
  <div class="status-row">
    <span class="sl">Server URL</span>
    <span class="sv">{_e(web_info["url"])}<div class="sm">Reachable from: {_e(', '.join(web_info['allowed']))}</div></span>
    <span></span>
  </div>
  <div class="status-row">
    <span class="sl">Data folder</span>
    <span class="sv"><code>{_e(str(web_info["data_dir"]))}</code>
      <div class="sm">Back this folder up on your encrypted practice backups.</div></span>
    <span></span>
  </div>
  <div class="status-row">
    <span class="sl">OD auto-sync</span>
    <span class="sv">{dot('ok' if sync_info['enabled'] else 'off')}<b style="font-weight:500">
      {'On' if sync_info['enabled'] else 'Off'}</b>
      <div class="sm">Every {sync_info['interval']} min · categories: {_e(', '.join(sync_info['categories']) or 'none')}</div></span>
    <span></span>
  </div>

  {_software_section(update_info, update_preview)}
</div>
"""
    return layout("Setup", body, "setup", setup_needed=False)


def _software_section(info, preview):
    """The "Software" block on the Setup page: version, source, and the update workflow."""
    # Row 1 — version + configuration state
    label = f"v{_e(info['app_version'])}"
    if info.get("configured"):
        state_dot = "ok"
        detail = _e(info.get("source_label") or "Google Drive release folder")
        if info.get("last_check_at"):
            detail += f' · last checked {_e(info["last_check_at"])}'
    else:
        state_dot = "err"
        detail = _e(info.get("not_configured_reason")
                    or "Remote update not configured.")

    check_btn = ""
    if info.get("configured"):
        check_btn = ('<form method="post" action="/setup/check-update" style="margin:0">'
                     '<button class="btn sec" type="submit">Check for updates</button></form>')

    restart_banner = ""
    if info.get("restart_pending"):
        restart_banner = ('<div class="flash ok" style="background:#E6F1FB;color:#0C447C">'
                          'LabTracker was restarted after an update. '
                          f'Running v<code>{_e(info["app_version"])}</code>.</div>')

    preview_html = ""
    if preview and preview.get("available"):
        release = preview.get("release") or {}
        notes = (release.get("notes") or "").strip()
        notes_html = (f'<div class="upd-commit">{_e(notes)}</div>'
                      if notes else '<div class="upd-commit" style="color:#888">'
                                    'No release notes.</div>')
        released_at = release.get("released_at", "")
        size = release.get("size")
        size_label = ""
        if isinstance(size, int) and size > 0:
            size_label = f" · {size // 1024} KB"
        preview_html = f"""
  <div class="upd-preview">
    <div class="upd-head">
      <b style="font-weight:500">New version: v{_e(release.get("version", "?"))}</b>
      <span style="color:#666">· <code>{_e(preview.get("current", "?"))}</code> → <code>{_e(preview.get("latest", "?"))}</code>{_e(size_label)}</span>
    </div>
    <div class="upd-commits">{notes_html}</div>
    <div class="foot" style="justify-content:space-between;padding-top:12px">
      <span style="font-size:11px;color:#666">Apply downloads the release from Drive, verifies its SHA-256, backs up the current install, swaps it in, then prompts to restart. No data in <code>data/</code> is touched.{(' · released ' + _e(released_at)) if released_at else ''}</span>
      <form method="post" action="/setup/apply-update" style="margin:0">
        <button class="btn go" type="submit">Apply update</button>
      </form>
    </div>
  </div>
"""

    return f"""
  <div class="section-h">Software</div>
  {restart_banner}
  <div class="status-row">
    <span class="sl">LabTracker</span>
    <span class="sv">{('<span class="status-dot ' + state_dot + '"></span>')}<b style="font-weight:500">{label}</b>
      <div class="sm">{detail}</div></span>
    <span style="display:flex;gap:6px">
      {check_btn}
      <form method="post" action="/setup/restart" style="margin:0"
            onsubmit="return confirm('Restart LabTracker now? Any in-flight requests will fail; the supervisor brings the service back on the current code within a few seconds.')">
        <button class="btn sec" type="submit">Restart</button>
      </form>
    </span>
  </div>
  {preview_html}
"""


def users_pick(users, next_url: str = "/", error: str | None = None,
               current_user_num: int | None = None) -> str:
    """Sign-in picker: dropdown of OD users → sets a cookie for 24h."""
    err_html = f'<div class="flash err">{_e(error)}</div>' if error else ""
    if not users:
        body = f"""
<div class="picker">
  <h2>Sign in to LabTracker</h2>
  <p class="sub">No users yet.</p>
  <p class="help">LabTracker couldn't fetch the user list from Open Dental. Check
  that OD keys are configured in <a href="/setup">Setup</a>, then come back here.</p>
</div>
"""
        return layout("Sign in", body, nav_active="")

    opts = []
    for u in users:
        sel = " selected" if current_user_num and int(u["user_num"]) == int(current_user_num) else ""
        opts.append(
            f'<option value="{_e(u["user_num"])}"{sel}>{_e(u["display_name"])}'
            f'{(" (" + _e(u["user_name"]) + ")") if (u["user_name"] and u["user_name"] != u["display_name"]) else ""}'
            f'</option>'
        )
    body = f"""
<div class="picker">
  <h2>Sign in to LabTracker</h2>
  <p class="sub">Pick your name. The choice sticks on this workstation for 24 hours.</p>
  {err_html}
  <form method="post" action="/users/pick">
    <input type="hidden" name="next" value="{_e(next_url)}">
    <select name="user_num" required autofocus>
      <option value="" disabled{" selected" if not current_user_num else ""}>— pick a user —</option>
      {''.join(opts)}
    </select>
    <div class="foot">
      <span class="hint" style="margin:0">
        The office's OD user list — pulled from Open Dental.
      </span>
      <button class="btn" type="submit">Continue</button>
    </div>
  </form>
</div>
"""
    return layout("Sign in", body, nav_active="")


def audit_view(rows, months: list[str], selected_month: str,
               verify_result: dict | None = None,
               filters: dict | None = None,
               flash: str | None = None) -> str:
    """Audit log viewer: table of events, filter chips, chain verify, download."""
    filters = filters or {}
    f_user = (filters.get("user_num") or "").strip()
    f_case = (filters.get("case_id") or "").strip()
    f_evt  = (filters.get("event_type") or "").strip()
    flash_html = f'<div class="flash ok">{_e(flash)}</div>' if flash else ""

    month_opts = []
    for m in months:
        sel = " selected" if m == selected_month else ""
        month_opts.append(f'<option value="{_e(m)}"{sel}>{_e(m)}</option>')
    if not months:
        month_opts.append(f'<option value="{_e(selected_month)}">{_e(selected_month)}</option>')

    if verify_result is None:
        verify_html = ""
    elif verify_result.get("ok"):
        verify_html = (
            f'<div class="flash ok">Chain OK — {verify_result.get("rows", 0)} rows verified. '
            f'Last hash: <code>{_e(str(verify_result.get("last_hash","") )[:16])}…</code></div>'
        )
    else:
        verify_html = (
            f'<div class="flash err"><b>Chain broken at line '
            f'{_e(verify_result.get("first_broken_line"))}.</b> '
            f'Expected prev_hash '
            f'<code>{_e(str(verify_result.get("expected_prev","") )[:16])}…</code>, '
            f'found <code>{_e(str(verify_result.get("found_prev","") )[:16])}…</code>. '
            f'Either the file was edited, or a row was deleted.</div>'
        )

    body_rows = []
    for r in rows:
        case_cell = ""
        cid = r.get("case_id") or ""
        if cid:
            case_cell = f'<a href="/cases/{_e(cid)}">#{_e(cid)}</a>'
        status_cell = ""
        fs = r.get("from_status") or ""
        ts_ = r.get("to_status") or ""
        if fs and ts_:
            status_cell = f"{_e(fs)} → {_e(ts_)}"
        elif ts_:
            status_cell = f"→ {_e(ts_)}"
        elif fs:
            status_cell = _e(fs)
        body_rows.append(
            "<tr>"
            f'<td class="ts">{_e(r.get("timestamp",""))}</td>'
            f'<td>{_e(r.get("user_name") or r.get("user_num","") or "—")}</td>'
            f'<td>{_e(r.get("source_ip","") or "—")}</td>'
            f'<td class="evt">{_e(r.get("event_type",""))}</td>'
            f'<td>{case_cell}</td>'
            f'<td>{_e(r.get("patient",""))}</td>'
            f'<td>{status_cell}</td>'
            f'<td class="det" title="{_e(r.get("details",""))}">{_e(r.get("details",""))}</td>'
            "</tr>"
        )
    table_body = "".join(body_rows) or (
        '<tr><td colspan="8" style="text-align:center;color:#888;padding:2rem">No events match the filter.</td></tr>'
    )

    body = f"""
<div class="card">
  <div class="head">
    <div class="range">Audit log</div>
    <div style="display:flex;gap:6px;align-items:center">
      <form method="get" action="/audit" style="margin:0;display:flex;gap:6px;align-items:center">
        <select name="month" onchange="this.form.submit()" style="font-size:12px;padding:5px 8px;border-radius:6px;border:0.5px solid rgba(0,0,0,0.3)">
          {''.join(month_opts)}
        </select>
        <input class="in" style="width:120px;font-size:12px;padding:5px 8px"
               type="text" name="user_num" value="{_e(f_user)}" placeholder="UserNum">
        <input class="in" style="width:100px;font-size:12px;padding:5px 8px"
               type="text" name="case_id"  value="{_e(f_case)}" placeholder="Case #">
        <input class="in" style="width:120px;font-size:12px;padding:5px 8px"
               type="text" name="event_type" value="{_e(f_evt)}" placeholder="event_type">
        <button class="btn sec" type="submit" style="padding:5px 10px;font-size:12px">Filter</button>
      </form>
      <form method="post" action="/audit/verify" style="margin:0">
        <input type="hidden" name="month" value="{_e(selected_month)}">
        <button class="btn sec" type="submit" style="padding:5px 10px;font-size:12px">Verify chain</button>
      </form>
      <a class="btn" href="/audit/download?month={_e(selected_month)}" style="padding:5px 10px;font-size:12px">Download CSV</a>
    </div>
  </div>
  {flash_html}
  {verify_html}
  <div style="max-height:70vh;overflow-y:auto;border:0.5px solid rgba(0,0,0,0.08);border-radius:8px">
  <table class="audit-tbl">
    <thead>
      <tr>
        <th style="width:160px">When (UTC)</th>
        <th style="width:140px">User</th>
        <th style="width:110px">Source</th>
        <th style="width:110px">Event</th>
        <th style="width:60px">Case</th>
        <th style="width:150px">Patient</th>
        <th style="width:160px">Status</th>
        <th>Details</th>
      </tr>
    </thead>
    <tbody>
      {table_body}
    </tbody>
  </table>
  </div>
  <p class="help" style="margin-top:12px">
    Audit CSVs live at <code>C:\\ProgramData\\LabTracker\\audit\\audit-YYYY-MM.csv</code>.
    One file per calendar month, append-only, hash-chained. Back up the whole folder.
  </p>
</div>
"""
    return layout("Audit", body, nav_active="audit")
