# LabTracker — install guide for an office

A one-page guide for installing LabTracker on a dedicated Windows PC on
your practice's LAN. Give this to whoever will set up the PC.

---

## What LabTracker is

An in-house dental lab case tracker. One PC in the office runs it;
every workstation opens it in a web browser. It pulls patient and
procedure data from Open Dental on demand, and keeps lab cases,
materials, and status history in a local SQLite database on the host
PC.

Patient data stays inside your network. The only outbound calls are to
the Open Dental HQ-hosted API (your office's keys) and to Google Drive
to check for application updates. Neither carries patient data.

---

## What you'll receive

From your office IT contact:

1. **Installer download link** — a Google Drive share-by-link URL
   pointing at `LabTrackerSetup-<version>.exe` (~11 MB).
2. **Your office's Open Dental developer key and customer key** —
   sent separately via your office's secure channel (1Password,
   encrypted email, etc.). You'll enter these on the Setup page after
   install.

The manifest URL for software updates is pre-baked into the installer
— you don't need to type it.

---

## Before you start

You'll need:

1. **A dedicated Windows 10/11 PC** that stays on during office hours.
   Any machine from the last 5 years works. Wired LAN connection,
   static IP on your workstation subnet.
2. **Administrator rights** on that PC (for the install step).
3. **Your workstation subnet in CIDR notation**, e.g. `192.168.1.0/24`.
   To find it, open PowerShell and run:
   `Get-NetIPConfiguration | Where-Object { $_.IPv4Address }`
   Take the IPv4 address, zero out the last octet, add `/<Prefix>`.

That's it. No Python install, no PowerShell scripts, no `pip install`.

---

## Install

**Five minutes, five clicks.**

1. **Download** `LabTrackerSetup-<version>.exe` from the link your IT
   contact gave you. Save it anywhere.
2. **Double-click** the downloaded file.
3. **UAC prompt** → click Yes.
4. **Welcome** page → Next.
5. **LabTracker configuration** page:
   - **Workstation subnet** — enter your subnet, e.g. `192.168.1.0/24`.
   - **Manifest URL** — leave as-is (pre-filled).
   - Click Next.
6. **Ready to Install** → Install. Progress bar runs for ~10 seconds.
7. **Finish** — leave the "Open LabTracker setup page in browser"
   checkbox ticked. Your default browser opens to
   `http://localhost:8766/setup`.

At this point LabTracker is already running as a Windows service and
will auto-start every time this PC boots. You'll see a `LabTracker`
service in `services.msc`, set to Automatic.

### One-time Open Dental setup

On the Setup page in your browser:

1. **Open Dental → Developer key / Customer key** → paste the two
   keys your IT contact gave you → **Save & test**. You should see
   "OD connection OK".
2. Scroll to **Software**. It should show your version number and the
   manifest URL. Click **Check for updates** — expect "Up to date".

You're done. Tell your workstations to open
`http://<host-PC's-IP>:8766/` — they should see the case calendar.

---

## How updates work

New versions are published to the shared Drive release folder. The PC
does **not** auto-update — a human clicks a button when they want the
new version.

**Setup → Software → Check for updates**:
1. The PC fetches the release manifest over HTTPS from Drive (no auth).
2. If a newer version is available, a preview appears: new version,
   release notes, download size.
3. Review it. If you're not ready, do nothing — walk away safely.
4. When ready, click **Apply update**. The PC downloads the new zip,
   verifies its SHA-256 against the manifest, backs up the current
   install into `C:\ProgramData\LabTracker\backups\labtracker\`, and
   swaps the new code in. If the SHA-256 doesn't match — e.g. the zip
   was tampered with in transit — the update is refused and nothing
   changes on disk.
5. Click **Restart**. The service stops, the Windows service manager
   auto-restarts it on the new version within ~2 seconds, and the
   page comes back.

Your database, Open Dental keys, and configuration are never touched
during an update. Only the application code changes.

---

## Rollback

Each install keeps the 3 previous versions as backups in
`C:\ProgramData\LabTracker\backups\labtracker\`.

**From an elevated PowerShell**:

```powershell
sc.exe stop LabTracker
# Replace with the backup folder you want to roll back to:
Copy-Item 'C:\ProgramData\LabTracker\backups\labtracker\labtracker-0.3.0-*' `
          'C:\Program Files\LabTracker\labtracker' -Recurse -Force
sc.exe start LabTracker
```

A one-click Rollback button in the Setup page is planned for a near-term
release.

---

## Uninstall

**Settings → Apps → Installed apps → LabTracker → Uninstall**.
Stops the service, removes the install, **keeps**
`C:\ProgramData\LabTracker\` intact — so your case database, config,
and Open Dental keys survive. Re-installing later picks up where you
left off.

To wipe everything: after uninstall, delete `C:\ProgramData\LabTracker\`
manually.

---

## Troubleshooting

### Setup page won't load
From any PowerShell:
```powershell
Get-Service LabTracker                       # Status should be Running
Get-Content C:\ProgramData\LabTracker\stderr.log -Tail 20
```
If the service is in Paused or Stopped, elevated:
```powershell
sc.exe stop LabTracker; Start-Sleep 2; sc.exe start LabTracker
```

### Workstations can't reach the host
Confirm the host's IP hasn't changed (`ipconfig`) and that its subnet
is in `C:\ProgramData\LabTracker\config.toml`'s `allowed_clients` list.
Edit the file, then restart the service.

### "Manifest HTTP 404" or "HTTP 403"
The update manifest URL has changed or lost its Anyone-with-link
sharing. Ask your IT contact for the current URL and paste it into
`C:\ProgramData\LabTracker\config.toml`'s `[updater].manifest_url`,
then restart the service.

### "SHA-256 mismatch" on Apply
The downloaded zip doesn't match what the manifest promised. Don't
click Apply again; email your IT contact. The current install is
untouched.

Anything else — email the person who set up your office.

---

## Appendix — manual install (for developers)

The installer is the officially supported path. If you need to run
LabTracker from a Python checkout (dev, custom builds, CI):

```powershell
# Prerequisites: Python 3.11+ on PATH.
git clone https://github.com/jonathanraf/labtracker.git C:\LabTracker
cd C:\LabTracker
copy config.example.toml config.toml
# edit config.toml: set data_dir, [web].allowed_clients, [web].allow_plaintext_lan,
# and [updater].manifest_url
python -m labtracker --config config.toml run
```

No `pip install` needed — the app is pure standard library.
