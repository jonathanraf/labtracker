# LabTracker

In-house dental lab case tracker. Runs on a dedicated Windows PC on the practice's LAN and
serves a case calendar + detail view to the workstations you list. Uses the Open Dental
HQ-hosted API (read-only) to look up patients.

**Status**: dev scaffold on `D:\LabTracker`. Target deployment is a dedicated PC on the
practice network, following the same pattern as `D:\SquareOpenDentalBridge`.

## Run it in dev

Python 3.11+ (needs `tomllib`). No third-party packages.

```powershell
cd D:\LabTracker
python -m labtracker --config config.dev.toml run
```

Then open http://127.0.0.1:8766/ in your browser. The browser-tab icon and the calendar load
without an OD connection; patient search degrades to "type the PatNum yourself" if the OD
keys aren't set.

## What ships

| Piece | Status |
|---|---|
| Case calendar (week / month / list views) | in progress |
| New case with OD patient search | in progress |
| Case detail with status advancement and history | in progress |
| HIPAA scaffolding (HTTPS, IP allowlist, DPAPI keys, audit chain) | TODO before prod |
| Deploy playbook | TODO before prod |
| Remote update (Drive-manifest, admin-triggered from Setup) | ✅ in dev |

## Remote update

Each office PC fetches signed release zips from a maintainer-controlled Google Drive
folder (never the other way — the practice network never has to accept inbound
connections). Setup page → **Software → Check for updates** fetches `releases.json` from
Drive, shows the new version, size, and release notes, and the admin clicks **Apply**
when they're ready. See `DEPLOY.md` for the per-office install flow.

**Per-office setup**, once Python 3.11+ is installed and the bootstrap zip is extracted:

```powershell
cd C:\LabTracker
pip install -r requirements.txt   # PyJWT[crypto]
copy config.example.toml config.toml
# edit config.toml: set data_dir, [web].allowed_clients, [updater].drive_folder_id
python -m labtracker --config config.toml run
```

Then in the browser, open `/setup` and paste the office's service-account JSON into the
Google section. The Software section then shows **Google Drive · folder … · channel
stable** and the Check/Apply/Restart buttons work.

**Trust boundary.** HTTPS to Drive + the service account's read-only scope + SHA-256 of
each zip listed in `releases.json`. Each release zip's bytes must match its listed
SHA-256 before `apply_update()` will swap files. The maintainer's Google account (with
2FA) is the integrity root.

**Restart loop (prod).** Apply writes `.restart-pending` and leaves the current process
running until a Restart click — the OS supervisor then brings it back on the new code.
On Windows, run the service under Task Scheduler with *"If the task fails, restart the
task"* every 30s, or under [NSSM](https://nssm.cc) with auto-restart. In dev, just re-run
`python -m labtracker ... run` after a restart click.

**Safeguards.** Each apply backs up the current `labtracker/` package into
`data/backups/labtracker/` (keeps 3 by default) so rollback is a one-liner. Nothing in
`data/` is ever touched — the DB, secrets, and Google service account JSON survive
updates.

**Cutting a release.** `python scripts/release.py <version> "<notes>"` builds the zip,
computes SHA-256, emits a `manifest-entry.json`. With `--upload --service-account ...
--folder-id ...` it also uploads the zip and the updated `releases.json` to Drive in one
step.

## Layout

```
D:\LabTracker\
  labtracker\
    __init__.py
    __main__.py              # CLI: run
    config.py                # TOML loader
    store.py                 # SQLite: cases, case_events
    opendental_client.py     # OD API (stdlib urllib)
    web.py                   # http.server app (calendar, cases)
    templates.py             # HTML templates (f-strings)
  data\                      # dev data (git-ignored)
    labtracker.db
  tests\
  config.dev.toml            # dev: 127.0.0.1, plain http, keys optional
  config.example.toml        # prod: 0.0.0.0, TLS, IP allowlist
```

## Design notes

- **Pure stdlib Python**, no third-party packages. Mirrors `SquareOpenDentalBridge`.
- **Stages**: Impression → Design → Mill/Print → Finish → Ready to Seat → Delivered. Each advance writes an event row (who / when / from / to).
- **Patient data is never stored** beyond what's on the case (name, chart, PatNum, DOB on view). Patient lookups go to OD on demand.
- **Audit log** (TODO): append-only, hash-chained, workstation-level attribution. Same model as sqbridge.
- **Dev vs prod**: `dev_mode = true` binds loopback and skips TLS. Prod flips both plus DPAPI secrets.
