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
| Remote update (git-pull, admin-triggered from Setup) | ✅ in dev |

## Remote update

The office PC pulls updates from a git repo (never the other way — the practice network
never has to accept inbound connections from us). Setup page → **Software → Check for
updates** does a `git fetch`, shows the diffstat and the incoming commit messages, and the
admin clicks **Apply** when they're ready. A rollback is a `git reset --hard <sha>` away.

**One-time per office install**, after copying LabTracker to the office PC:

```powershell
cd D:\LabTracker
git init
git remote add origin https://github.com/you/LabTracker.git  # or your own repo URL
git fetch origin
git checkout -t origin/main
```

Then the Setup page's Software section shows the repo, the commit, and the branch, and the
Check/Apply/Restart buttons work.

**Restart loop (prod).** Apply exits the process when it's done — the OS needs to bring it
back on the new code. On Windows, run the service under Task Scheduler with *"If the task
fails, restart the task"* every 30s, or under [NSSM](https://nssm.cc) with auto-restart. In
dev, just re-run `python -m labtracker ... run` after a restart click.

**Safeguards.** Apply refuses if `git status --porcelain` finds any local edits (someone was
editing on the office PC and the pull would clobber their work). `git pull` runs with
`--ff-only` so a diverged branch surfaces clearly instead of silently merging. Nothing in
`data/` is ever touched — the DB, secrets, and Google service account JSON survive updates.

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
