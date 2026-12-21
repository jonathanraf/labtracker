"""Config loader. Reads config.toml with tomllib (stdlib, Python 3.11+).

Per-office secrets (OD keys, Google service account) live separately in
`{data_dir}/secrets.json` and win over config.toml when both set a value. The Setup page
writes that file; config.toml is shipped with the app.
"""
import ipaddress
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import secrets_store

STATUSES = ("Impression", "Design", "Mill/Print", "Finish", "Ready to Seat", "Delivered")


@dataclass
class WebConfig:
    host: str = "127.0.0.1"
    port: int = 8766
    allowed_clients: list[str] = field(default_factory=lambda: ["127.0.0.1"])
    allow_plaintext_lan: bool = False
    tls_cert: str | None = None
    tls_key: str | None = None


@dataclass
class ODConfig:
    base_url: str = "https://api.opendental.com/api/v1"
    # Keys come from (in order): secrets.json (Setup page), env, config.toml, shared .ini.
    developer_key: str | None = None
    customer_key: str | None = None
    config_ini_path: str | None = None


@dataclass
class GoogleConfig:
    # Path to a Google service-account JSON file (uploaded through the Setup page).
    # The service account is what signs requests to Sheets/Drive from the server.
    service_account_path: str | None = None
    # Convenience fields so the Setup page can display the connected account.
    service_account_email: str | None = None
    project_id: str | None = None
    # Target spreadsheet for backups / mirroring (optional, set later).
    backup_sheet_id: str | None = None


@dataclass
class UpdaterConfig:
    # Public HTTPS URL to the release manifest (releases.json). The manifest
    # lists each release's version, SHA-256, and download URL. The maintainer
    # publishes it to a Google Drive "anyone with the link, Viewer" file (or
    # any other HTTPS host); the link acts as a secret, so keep it out of
    # commits and public channels.
    manifest_url: str | None = None
    # "stable" or "beta" — which channel in releases.json this office follows.
    channel: str = "stable"
    # If true, poll Drive for updates in the background at this interval and
    # (if auto_apply is on) install them. Default off — admin presses the
    # Check button and reviews the preview.
    auto_check: bool = False
    check_interval_hours: int = 24
    auto_apply: bool = False
    # How many previous package backups to keep for rollback.
    keep_backups: int = 3
    # Optional override for where backups live. Default: <data_dir>/backups/labtracker/
    backup_dir: str | None = None


@dataclass
class SyncConfig:
    # Default to sync-on across every restoration category. The user-facing
    # effect of a missing [sync] section is "Sync from OD" returning
    # "no categories enabled" — not useful for a brand-new install, so we
    # make the default do the obvious thing. Offices that want to narrow
    # the set (or turn it off) write an explicit [sync.categories] block
    # in config.toml.
    enabled: bool = True
    poll_interval_minutes: int = 15
    lookback_days: int = 30
    categories: dict[str, bool] = field(default_factory=lambda: {
        "crowns":          True,
        "bridges":         True,
        "dentures":        True,
        "partials":        True,
        "occlusal_guards": True,
        "stents":          True,
        "retainers":       True,
    })

    @property
    def enabled_keys(self) -> set[str]:
        return {k for k, v in self.categories.items() if v}


@dataclass
class Config:
    data_dir: Path
    web: WebConfig
    opendental: ODConfig
    sync: SyncConfig
    google: GoogleConfig
    updater: UpdaterConfig
    dev_mode: bool = False
    # Cap on lab turnaround. The real due date is min(today + due_cap_days, next scheduled
    # OD appointment) — whichever comes first. Applies to both auto-sync and the manual
    # new-case form.
    due_cap_days: int = 14
    # OD keys from config.toml / env at startup, used as the fallback when secrets.json has
    # no key. Clearing through the Setup page falls back to these; prod secrets.json wins.
    _od_baseline_dev: str | None = field(default=None, repr=False)
    _od_baseline_cus: str | None = field(default=None, repr=False)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "labtracker.db"

    def reload_secrets(self) -> None:
        """Re-merge secrets.json into the live ODConfig/GoogleConfig in place.

        Called after the Setup page writes to disk so subsequent requests see the new keys
        without a server restart. secrets.json wins; when a secret is absent, falls back to
        the config.toml / env baseline captured at load time.
        """
        s = secrets_store.load(self.data_dir)
        self.opendental.developer_key = s.get("od_developer_key") or self._od_baseline_dev
        self.opendental.customer_key = s.get("od_customer_key") or self._od_baseline_cus
        self.google.service_account_path = s.get("google_service_account_path") or None
        self.google.service_account_email = s.get("google_service_account_email") or None
        self.google.project_id = s.get("google_project_id") or None
        self.google.backup_sheet_id = s.get("google_backup_sheet_id") or None


def _parse_allowed(raw) -> list[str]:
    if not raw:
        return ["127.0.0.1"]
    out = []
    for item in raw:
        s = str(item).strip()
        # Validate so a typo doesn't silently let the world in.
        try:
            if "/" in s:
                ipaddress.ip_network(s, strict=False)
            else:
                ipaddress.ip_address(s)
        except ValueError:
            raise ValueError(f"web.allowed_clients: {s!r} isn't an IP or CIDR range")
        out.append(s)
    return out


def load(path: Path) -> Config:
    text = Path(path).read_text(encoding="utf-8-sig")
    data = tomllib.loads(text)
    data_dir = Path(data.get("data_dir", "./data")).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    w = data.get("web", {})
    web = WebConfig(
        host=w.get("host", "127.0.0.1"),
        port=int(w.get("port", 8766)),
        allowed_clients=_parse_allowed(w.get("allowed_clients", ["127.0.0.1"])),
        allow_plaintext_lan=bool(w.get("allow_plaintext_lan", False)),
        tls_cert=w.get("tls_cert"),
        tls_key=w.get("tls_key"),
    )
    o = data.get("opendental", {})
    od = ODConfig(
        base_url=o.get("base_url", "https://api.opendental.com/api/v1").rstrip("/"),
        developer_key=o.get("developer_key") or os.environ.get("LAB_OD_DEVELOPER_KEY"),
        customer_key=o.get("customer_key") or os.environ.get("LAB_OD_CUSTOMER_KEY"),
        config_ini_path=o.get("config_ini_path"),
    )
    s = data.get("sync", {})
    # When the TOML has no [sync] section at all, fall through to the
    # SyncConfig dataclass defaults (on, every category) — otherwise every
    # key here would clobber them with `.get(..., False/{})`. Explicit keys
    # inside a present [sync] block still win over the defaults.
    if s:
        _defaults = SyncConfig()
        sync = SyncConfig(
            enabled=bool(s.get("enabled", _defaults.enabled)),
            poll_interval_minutes=int(s.get("poll_interval_minutes",
                                           _defaults.poll_interval_minutes)),
            lookback_days=int(s.get("lookback_days", _defaults.lookback_days)),
            categories=dict(s.get("categories", _defaults.categories)),
        )
    else:
        sync = SyncConfig()
    google = GoogleConfig()
    u = data.get("updater", {})
    updater = UpdaterConfig(
        manifest_url=(u.get("manifest_url") or None),
        channel=str(u.get("channel") or "stable"),
        auto_check=bool(u.get("auto_check", False)),
        check_interval_hours=int(u.get("check_interval_hours", 24)),
        auto_apply=bool(u.get("auto_apply", False)),
        keep_backups=int(u.get("keep_backups", 3)),
        backup_dir=(u.get("backup_dir") or None),
    )
    cfg = Config(
        data_dir=data_dir,
        web=web,
        opendental=od,
        sync=sync,
        google=google,
        updater=updater,
        dev_mode=bool(data.get("dev_mode", False)),
        due_cap_days=int(data.get("due_cap_days", 14)),
        _od_baseline_dev=od.developer_key,
        _od_baseline_cus=od.customer_key,
    )
    # secrets.json wins over config.toml so each office can set its own keys through the UI.
    cfg.reload_secrets()
    return cfg
