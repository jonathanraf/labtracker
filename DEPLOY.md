# LabTracker — install guide for an office

A one-page guide for installing LabTracker on a dedicated PC on your
practice's LAN. Give this to whoever will set up the PC. For developer
docs, read `README.md` instead.

---

## What LabTracker is

An in-house dental lab case tracker. One PC in the office runs it; every
workstation opens it in a web browser. It pulls patient and procedure
data from Open Dental on demand, and keeps lab cases, materials, and
status history in a local SQLite database on the host PC.

Patient data stays inside your network. The only outbound calls are to
the Open Dental HQ-hosted API (your office's keys) and to Google Drive
for application updates (described below). Neither carries patient
data.

---

## What you'll receive

The office IT contact for your practice will give you three things:

1. **A bootstrap zip** — e.g. `labtracker-0.3.0.zip`. The initial
   application files.
2. **A service-account JSON** — e.g. `labtracker-sa-your-office.json`.
   A read-only credential that lets your office PC fetch future updates
   from the maintainer's Google Drive. Keep this file secret.
3. **A release folder ID** — a Drive folder ID (a long string like
   `1AbCdEfGh...`). Where update releases live.

---

## Before you start

You'll need:

1. **A dedicated Windows PC** that stays on during office hours. Nothing
   fancy — any machine from the last 5 years works. Wired LAN
   connection, static IP on your workstation subnet.
2. **Python 3.11 or newer**. Download from
   [python.org](https://www.python.org/downloads/windows/). During
   install, tick **"Add python.exe to PATH"**.
3. **Your Open Dental developer key and customer key** (from Open
   Dental HQ). You can finish the install without them and add them on
   the Setup page later.

---

## Install

Open **PowerShell** on the office PC and run these commands one at a
time.

```powershell
# 1. Unzip the bootstrap into C:\LabTracker
mkdir C:\LabTracker
Expand-Archive labtracker-0.3.0.zip C:\LabTracker-extracted
# Move the labtracker/ folder and other files into place
Move-Item C:\LabTracker-extracted\labtracker C:\LabTracker\
# (Also copy config.example.toml, README.md, DEPLOY.md, requirements.txt
#  into C:\LabTracker if they came in the bootstrap.)

cd C:\LabTracker

# 2. Install Python dependencies (one time)
pip install -r requirements.txt

# 3. Copy the production config template and open it in Notepad
copy config.example.toml config.toml
notepad config.toml
```

In `config.toml`:

- Set `data_dir` to a writable path on this PC (e.g.
  `C:/ProgramData/LabTracker`). Create that folder first.
- Under `[web]`, set `allowed_clients` to your workstation subnet
  (e.g. `["192.168.1.0/24"]`) so only in-office machines can open the
  app.
- Under `[opendental]`, leave `developer_key` and `customer_key` blank
  — you'll enter them in the Setup page.
- Under `[updater]`, set `drive_folder_id` to the folder ID you were
  given. Leave `channel = "stable"` unless told otherwise.

Then:

```powershell
# 4. First run — creates the SQLite DB and starts the web server.
python -m labtracker --config config.toml run
```

Open a browser on any workstation and go to the host PC's IP, port
**8766**:

```
http://192.168.1.50:8766/
```

(Substitute the dedicated PC's actual IP.)

Open **Setup** in the top nav. Two sections to fill in:

1. **Open Dental → Developer key / Customer key** → paste yours → **Save
   & test**. Should say "OD connection OK".
2. **Google → Paste service-account JSON** → paste the entire contents
   of the `labtracker-sa-your-office.json` file your office IT gave you
   → **Save**.

With both saved, scroll to the **Software** section at the bottom. It
should show your version number and `Google Drive · folder … · channel
stable`. Click **Check for updates** to confirm the connection works.

That's it — LabTracker is running. Leave the PowerShell window open (or
set up Task Scheduler to run the command at boot; see README's deploy
playbook).

---

## Getting updates

New versions are published to the shared Drive release folder. The
office PC does **not** auto-update — a human clicks a button when you
want the new version.

Updates run from **Setup → Software**:

1. Click **Check for updates**. The PC fetches the release manifest
   from Drive (signed and verified against SHA-256).
2. A preview appears showing the new version, release notes, and
   download size.
3. Review it. If anything looks wrong or you're not ready, do nothing —
   you can walk away safely.
4. When you're happy, click **Apply update**. The PC downloads the new
   zip, verifies its SHA-256, backs up the current install, swaps the
   new code in.
5. Click **Restart**. The service stops, your supervisor (Task
   Scheduler / NSSM) restarts it on the new version, and the page
   comes back within a few seconds.

Your database, Open Dental keys, and Google credentials are never
touched during an update. Only the application code changes.

---

## If something goes wrong after an update

Each install keeps 3 previous versions as backups in
`data/backups/labtracker/`.

**From the Setup page** (coming in a near-term release): one click on
Rollback.

**From the command line**, right now:

```powershell
cd C:\LabTracker
python -m labtracker --config config.toml update-rollback
# or specify a specific backup:
# python -m labtracker --config config.toml update-rollback --backup labtracker-0.2.0-20261219T...
```

Then restart the service (or click Restart in Setup).

---

## When new offices come online

Each office is an independent copy of the app:

- Its own PC, database, and Open Dental keys (never shared across offices).
- Its own service-account JSON. The maintainer generates one SA per
  office and shares the release folder with each. Revoking an office =
  removing its SA from the folder's sharing.
- Same `drive_folder_id` and same `channel` across all offices.

Hand this file to whoever is doing the install.

---

## Getting help

- **"Updater not configured"** on the Setup page → your
  `drive_folder_id` is blank in `config.toml`, or the service-account
  JSON hasn't been pasted in Setup → Google.
- **"Drive API returned HTTP 403"** → the service account doesn't have
  access to the release folder. Your office IT contact needs to share
  the folder with the SA's email address (Viewer permission).
- **"PyJWT isn't installed"** → run `pip install -r requirements.txt`
  from `C:\LabTracker`.
- **Open Dental connection issues** → double-check the developer and
  customer keys on the Setup page. Test surfaces the exact error from
  Open Dental's API.
- **Workstations can't reach the host** → confirm the host's IP
  hasn't changed and that its subnet matches `allowed_clients` in
  `config.toml`.
- Anything else, email the person who set up your office.
