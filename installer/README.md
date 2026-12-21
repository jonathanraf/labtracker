# LabTracker installer — build notes

The installer is a wizard-based Windows EXE (Inno Setup) that bundles
a Python 3.12 embeddable runtime, the `labtracker` package source, and
NSSM. An office IT person double-clicks it, fills in two fields, and
LabTracker is installed as a Windows service with auto-start at boot
and auto-restart on crash.

Files here:
- `installer.iss` — Inno Setup script. Do **not** run ISCC on this
  directly. It expects `installer/payload/` already staged.
- `payload/` — staged at build time, git-ignored. Contains:
  - `python/` — extracted Python embeddable with `..` added to
    `python3XX._pth` so `import labtracker` finds the sibling package.
  - `labtracker/` — the Python package source copied from `../labtracker/`.
  - `nssm.exe` — Windows service wrapper.
  - `DEPLOY.md`, `README.md` — installed under `{app}\` for reference.

## How to build

On a Windows machine with Inno Setup 6.2+ installed:

```powershell
cd <repo root>
python scripts\build_installer.py
```

On the **first** build the script will download the Python embeddable
zip and NSSM zip into `dist\.cache\` and print their SHA-256 hashes
before refusing to continue. Paste each hash into the matching constant
at the top of `scripts/build_installer.py` (`PYTHON_EMBED_SHA256`,
`NSSM_SHA256`), commit, and re-run. From then on every build verifies
against those pinned hashes.

Output lands in `dist\LabTrackerSetup-<version>.exe`.

## How the installer behaves

- **Install path**: `C:\Program Files\LabTracker\` (admin rights needed).
- **Data path**: `C:\ProgramData\LabTracker\` (writable by Local System;
  holds `config.toml`, `labtracker.db`, `backups/`, `stdout.log`,
  `stderr.log`).
- **Service name**: `LabTracker`, Local System, auto-start, auto-restart
  on exit (2 s delay), command:
  `C:\Program Files\LabTracker\python\python.exe -m labtracker --config C:\ProgramData\LabTracker\config.toml run`
- **Env**: `LABTRACKER_SERVICE=1` is set on the service so future code
  paths can tell they're running under the service wrapper if needed.
- **Post-install**: Chrome/Edge opens on
  `http://localhost:8766/setup` so the office enters OD keys.
- **In-app updates**: unchanged. `apply_update()` swaps
  `C:\Program Files\LabTracker\labtracker\`, writes `.restart-pending`,
  and `schedule_restart()` calls `os._exit(0)`. NSSM's default
  `AppExit = Restart` brings the service back on the new code within
  ~2 s.
- **Uninstall**: stops and removes the service, deletes the install
  tree. Does **not** touch `C:\ProgramData\LabTracker\` — a reinstall
  keeps the office's DB, config and keys.

## When to rebuild

- **Every release**: not required. The in-app updater handles the
  `labtracker/` package; existing installs auto-update themselves.
- **Rebuild on**: new Python minor version, new config fields the
  wizard should ask about, change to the service registration, change
  to the install layout. Rare.

## Debugging an install on the office PC

```powershell
# Is the service running?
sc query LabTracker

# What is NSSM logging?
type C:\ProgramData\LabTracker\stdout.log
type C:\ProgramData\LabTracker\stderr.log

# Force a restart (equivalent to clicking Restart in the UI)
sc stop LabTracker
sc start LabTracker

# Re-register from scratch (if config was edited out-of-band)
"C:\Program Files\LabTracker\nssm.exe" restart LabTracker
```
