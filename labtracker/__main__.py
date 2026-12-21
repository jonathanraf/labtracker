"""CLI entry point: python -m labtracker [--config PATH] <command>."""
import argparse
import sys
import webbrowser
from pathlib import Path
from threading import Timer

from . import config as cfgmod
from . import web, store, sync as sync_mod
from . import procedure_catalog as cat


def main():
    p = argparse.ArgumentParser(prog="labtracker")
    p.add_argument("--config", default="config.dev.toml", help="path to the TOML config")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="start the server")
    r.add_argument("--open", action="store_true", help="open the browser after starting")
    sub.add_parser("check", help="validate config and OD connectivity")
    sub.add_parser("sync-once", help="run a single OD → LabTracker poll and exit")
    sub.add_parser("list-codes", help="print every ADA code the enabled categories cover")

    args = p.parse_args()
    cfg_path = Path(args.config)
    if not cfg_path.is_file():
        print(f"config not found: {cfg_path}", file=sys.stderr); sys.exit(2)
    cfg = cfgmod.load(cfg_path)

    if args.cmd == "run":
        if args.open:
            url = f"http://{cfg.web.host if cfg.web.host != '0.0.0.0' else '127.0.0.1'}:{cfg.web.port}/"
            Timer(1.0, lambda: webbrowser.open(url)).start()
        try:
            web.serve(cfg)
        except KeyboardInterrupt:
            print("\nStopped.")
    elif args.cmd == "check":
        print(f"config: {cfg_path}")
        print(f"data_dir: {cfg.data_dir}")
        print(f"web: {cfg.web.host}:{cfg.web.port}  allowed={cfg.web.allowed_clients}  tls={bool(cfg.web.tls_cert)}")
        print(f"opendental.base_url: {cfg.opendental.base_url}")
        has_keys = bool(cfg.opendental.developer_key and cfg.opendental.customer_key)
        has_ini = bool(cfg.opendental.config_ini_path and Path(cfg.opendental.config_ini_path).is_file())
        print(f"od keys configured: {has_keys or has_ini}")
        print(f"sync: enabled={cfg.sync.enabled}  every {cfg.sync.poll_interval_minutes} min  "
              f"lookback={cfg.sync.lookback_days}d")
        enabled = sorted(cfg.sync.enabled_keys)
        print(f"sync categories on: {enabled or '(none)'}")
    elif args.cmd == "sync-once":
        import threading
        conn_lock = threading.Lock()
        conn = store.connect(cfg.db_path)
        r = sync_mod.poll_once(cfg, conn, conn_lock)
        if r.error:
            print(f"error: {r.error}"); sys.exit(1)
        print(f"scanned {r.scanned}, created {r.created}, "
              f"skipped_dup {r.skipped_dup}, skipped_unmapped {r.skipped_unmapped}")
    elif args.cmd == "list-codes":
        enabled = cfg.sync.enabled_keys
        for c in cat.ALL_CATEGORIES:
            on = "on " if c.key in enabled else "off"
            print(f"{on}  {c.key:<16} {c.label:<30} ({len(c.codes)} codes)  default: {c.restoration} / +{c.due_days}d")
        all_codes = cat.all_enabled_codes(enabled)
        print(f"\ntotal ADA codes watched: {len(all_codes)}")
        if all_codes:
            for i in range(0, len(all_codes), 10):
                print("  " + "  ".join(all_codes[i:i+10]))


if __name__ == "__main__":
    main()
