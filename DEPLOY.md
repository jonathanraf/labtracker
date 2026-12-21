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

Patient data stays inside your network. The only outbound call is to
the Open Dental HQ-hosted API (and only when you provide your office's
developer and customer keys).

---

## Before you start

You'll need:

1. **A dedicated Windows PC** that stays on during office hours. Nothing
   fancy — any machine from the last 5 years works. Plug it into the
   LAN with a wired connection and give it a static IP on your
   workstation subnet.
2. **Python 3.11 or newer**. Download from
   [python.org](https://www.python.org/downloads/windows/). During
   install, tick **"Add python.exe to PATH"**.
3. **Git for Windows**. Download from [git-scm.com](https://git-scm.com/download/win).
   Defaults are fine.
4. **Your Open Dental developer key and customer key** (from Open
   Dental HQ). You can finish the install without them and add them on
   the Setup page later.

---

## Install

Open **PowerShell** on the office PC and run these commands one at a
time.

```powershell
# 1. Clone the app into C:\LabTracker
cd C:\
git clone https://github.com/jonathanraf/labtracker.git LabTracker
cd C:\LabTracker

# 2. Copy the production config template and open it in Notepad
copy config.example.toml config.toml
notepad config.toml
```

In `config.toml`:

- Set `data_dir` to a path on this PC that the service can write to
  (e.g. `C:/ProgramData/LabTracker`). Create that folder first.
- Under `[web]`, set `allowed_clients` to your workstation subnet
  (e.g. `["192.168.1.0/24"]`), so only in-office machines can open the
  app.
- Leave `developer_key` and `customer_key` under `[opendental]` blank
  — you'll set those from the Setup page in a minute.

Then:

```powershell
# 3. First run — this creates the SQLite DB and starts the web server.
python -m labtracker --config config.toml run
```

Open a browser on any workstation and go to the host PC's IP, port
**8766**:

```
http://192.168.1.50:8766/
```

(Substitute the dedicated PC's actual IP.)

The first time you open it, go to **Setup** in the top nav. Paste your
Open Dental developer and customer keys and click **Save & test**. The
page should flip to "OD connection OK".

That's it — LabTracker is running. Leave the PowerShell window open (or
set up Task Scheduler to run the command at boot; see the README's
deploy playbook).

---

## Getting updates

New versions are published to
[github.com/jonathanraf/labtracker](https://github.com/jonathanraf/labtracker).
The office PC does **not** auto-update — a human clicks a button when
you want the new version.

Updates run from **Setup → Software → Check for updates**:

1. Click **Check for updates**. The PC fetches the latest commit list
   from GitHub.
2. A preview appears showing the incoming commit messages and a
   diff-stat (what files changed, by how much).
3. Review it. If anything looks wrong or you're not ready, do nothing —
   you can walk away safely.
4. When you're happy, click **Apply**. The PC pulls the new code onto
   disk.
5. Click **Restart**. The service stops, your supervisor (Task
   Scheduler / NSSM) restarts it on the new version, and the page
   comes back within a few seconds.

Your database, Open Dental keys, and settings are never touched during
an update. Only the application code changes.

---

## If something goes wrong after an update

**Rollback is one command.** From PowerShell on the host PC:

```powershell
cd C:\LabTracker
git log --oneline -10                   # pick the SHA you want to go back to
git reset --hard <sha>
# then restart the service, or click Restart in Setup
```

If you're not sure which SHA to use, pick the one from immediately
before the update you just applied (the first line of the preview told
you that SHA).

---

## When new offices come online

Hand this file to whoever is doing the install. Each office is an
independent copy of the app: its own PC, its own database, its own
Open Dental keys. The only thing they share is pulling code from the
same GitHub repo.

---

## Getting help

- **Open Dental connection issues**: double-check the developer and
  customer keys on the Setup page. "Test" surfaces the exact error
  from Open Dental's API.
- **Workstations can't reach the host**: confirm the host's IP
  hasn't changed and that its subnet matches `allowed_clients` in
  `config.toml`.
- **Updates fail with "diverged from origin"**: someone edited code
  on the host PC. Run `git status` in `C:\LabTracker` — either commit
  those edits, stash them, or revert them, then try Apply again.
- Anything else, email the person who set up your office.
