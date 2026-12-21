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
to check for application updates (described below). Neither carries
patient data.

---

## What you'll receive

The office IT contact for your practice will give you two things:

1. **A bootstrap zip** — e.g. `labtracker-0.3.0.zip`. The initial
   application files.
2. **A manifest URL** — a single long Google Drive link, e.g.
   `https://drive.google.com/uc?export=download&id=1AbCdEfGh...`.
   This is the URL the PC polls to find out about new releases.

Treat the manifest URL like a password. Anyone who has it can see
when new releases ship, so paste it into `config.toml` and don't put it
in email or chat. There is no service-account JSON, no Google sign-in,
and no API key anywhere in this flow.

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

No other dependencies. LabTracker is pure Python standard library — no
`pip install` step.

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
# (Also copy config.example.toml, README.md, DEPLOY.md
#  into C:\LabTracker if they came in the bootstrap.)

cd C:\LabTracker

# 2. Copy the production config template and open it in Notepad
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
- Under `[updater]`, paste the **manifest URL** you were given into
  `manifest_url`. Leave `channel = "stable"` unless told otherwise.

Then:

```powershell
# 3. First run — creates the SQLite DB and starts the web server.
python -m labtracker --config config.toml run
```

Open a browser on any workstation and go to the host PC's IP, port
**8766**:

```
http://192.168.1.50:8766/
```

(Substitute the dedicated PC's actual IP.)

Open **Setup** in the top nav. One section to fill in now:

1. **Open Dental → Developer key / Customer key** → paste yours → **Save
   & test**. Should say "OD connection OK".

Scroll to the **Software** section at the bottom. It should show your
version number and a short preview of the manifest URL, plus
`channel stable`. Click **Check for updates** to confirm the manifest
URL works. (It should say either "Up to date" or show the next
release's details.)

That's it — LabTracker is running. Leave the PowerShell window open (or
set up Task Scheduler to run the command at boot; see README's deploy
playbook).

---

## Getting updates

New versions are published to a shared Google Drive release folder. The
office PC does **not** auto-update — a human clicks a button when you
want the new version.

Updates run from **Setup → Software**:

1. Click **Check for updates**. The PC fetches the release manifest
   over HTTPS from the manifest URL you configured.
2. A preview appears showing the new version, release notes, and
   download size.
3. Review it. If anything looks wrong or you're not ready, do nothing —
   you can walk away safely.
4. When you're happy, click **Apply update**. The PC downloads the new
   zip, verifies its **SHA-256** against the hash in the manifest,
   backs up the current install, and swaps the new code in. If the
   SHA-256 doesn't match the manifest — e.g. the zip was tampered with
   in transit — the update is refused and nothing changes on disk.
5. Click **Restart**. The service stops, your supervisor (Task
   Scheduler / NSSM) restarts it on the new version, and the page
   comes back within a few seconds.

Your database, Open Dental keys, and `config.toml` are never touched
during an update. Only the application code (`labtracker/` package)
changes.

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
- The same manifest URL is used by every office. There is no per-office
  credential to manage. To stop a specific office from receiving further
  updates, the only lever is to tell them to clear `manifest_url` in
  their `config.toml`; rotating the URL for everyone would require
  re-sharing a new URL with the other offices.

Hand this file to whoever is doing the install.

---

## Getting help

- **"Updater not configured"** on the Setup page → your `manifest_url`
  is blank in `config.toml`. Paste the URL you were given, save, and
  restart the service.
- **"Manifest HTTP 404"** or **"Manifest HTTP 403"** → the manifest
  URL has changed or the file isn't shared "Anyone with the link,
  Viewer". Ask your office IT contact for the current URL.
- **"SHA-256 mismatch"** on Apply → the downloaded zip doesn't match
  what the manifest promised. Don't click Apply again; email your
  office IT contact. The current install is untouched.
- **Open Dental connection issues** → double-check the developer and
  customer keys on the Setup page. Test surfaces the exact error from
  Open Dental's API.
- **Workstations can't reach the host** → confirm the host's IP
  hasn't changed and that its subnet matches `allowed_clients` in
  `config.toml`.
- Anything else, email the person who set up your office.
