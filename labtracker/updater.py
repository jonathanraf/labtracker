"""Remote update: the office PC is a `git clone` of the LabTracker repo. The Setup page
calls here to compare local HEAD against the remote tracking branch, pull, and restart.

Design choices
--------------
Pull (not push). The office PC reaches *out* to the repo, so the practice network never
has to accept inbound connections from us. That matches the HIPAA posture of the rest of
the app.

Admin-triggered. No nightly cron — a bad commit at 2am would lock the office out at 8am.
Admin clicks "Check for updates", sees the diffstat and the incoming commit messages,
and clicks "Apply". A rollback is a `git reset --hard <sha>` away.

No uncommitted local changes. If `git status --porcelain` shows anything, we refuse the
pull with a clear message — somebody has been editing on the office PC and that work
would be clobbered by the pull.

Restart. On apply we write `.restart-pending` next to the entrypoint and exit the
process. The process supervisor (Task Scheduler with "If the task fails, restart" or
NSSM) brings it back on the new code. For dev, the admin just re-runs the launch command.
"""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import __version__


REPO_ROOT = Path(__file__).resolve().parent.parent
RESTART_MARKER = REPO_ROOT / ".restart-pending"


class UpdaterError(Exception):
    pass


def _git(*args: str, timeout: int = 30) -> str:
    """Run a git command in the repo root. Returns stdout (stripped). Raises on nonzero."""
    try:
        r = subprocess.run(
            ["git", *args],
            cwd=str(REPO_ROOT),
            capture_output=True, text=True, timeout=timeout,
            # Git's progress / passphrase prompts would hang us; disable them.
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except FileNotFoundError:
        raise UpdaterError("git is not installed on this PC (or not on PATH).")
    except subprocess.TimeoutExpired:
        raise UpdaterError(f"git {args[0]} timed out after {timeout}s.")
    if r.returncode != 0:
        raise UpdaterError((r.stderr or r.stdout or "git failed").strip())
    return r.stdout.strip()


def is_git_clone() -> bool:
    try:
        _git("rev-parse", "--is-inside-work-tree", timeout=5)
        return True
    except UpdaterError:
        return False


def current_sha() -> str | None:
    try:
        return _git("rev-parse", "HEAD", timeout=5)
    except UpdaterError:
        return None


def current_branch() -> str | None:
    try:
        return _git("rev-parse", "--abbrev-ref", "HEAD", timeout=5)
    except UpdaterError:
        return None


def remote_url() -> str | None:
    """`origin` is what we fetch from; return its URL for the Setup page's "update source" line."""
    try:
        return _git("remote", "get-url", "origin", timeout=5)
    except UpdaterError:
        return None


def has_local_changes() -> bool:
    try:
        return bool(_git("status", "--porcelain", timeout=5))
    except UpdaterError:
        return False


def status() -> dict:
    """What the Setup page shows under "Software". No network."""
    sha = current_sha()
    return {
        "app_version": __version__,
        "is_git_clone": is_git_clone(),
        "sha": sha,
        "sha_short": sha[:7] if sha else None,
        "branch": current_branch(),
        "remote": remote_url(),
        "has_local_changes": has_local_changes(),
        "restart_pending": RESTART_MARKER.is_file(),
    }


def check_for_updates() -> dict:
    """`git fetch` then summarize what the remote has that we don't. Hits the network."""
    if not is_git_clone():
        raise UpdaterError(
            "This install isn't a git clone. Remote update is off. See the README."
        )
    branch = current_branch()
    if not branch or branch == "HEAD":
        raise UpdaterError(
            "Can't tell what branch we're on (detached HEAD). Check out a branch first."
        )
    # 30s is enough for a small-repo fetch over most office internet; raise for a slow line.
    _git("fetch", "--quiet", "origin", branch, timeout=60)
    local = _git("rev-parse", "HEAD")
    try:
        remote = _git("rev-parse", f"origin/{branch}")
    except UpdaterError as e:
        raise UpdaterError(f"origin/{branch} doesn't exist on the remote yet: {e}")

    if local == remote:
        return {"available": False, "sha": local, "sha_short": local[:7], "branch": branch}

    # What's coming in. Count commits, grab subjects, and a cheap diffstat.
    count = int(_git("rev-list", "--count", f"HEAD..origin/{branch}") or "0")
    log = _git(
        "log", "--pretty=format:%h\x1f%an\x1f%ar\x1f%s", f"HEAD..origin/{branch}", "-20"
    )
    commits = []
    for line in log.splitlines():
        parts = line.split("\x1f")
        if len(parts) == 4:
            commits.append({"sha": parts[0], "author": parts[1], "when": parts[2], "subject": parts[3]})
    try:
        diffstat = _git("diff", "--stat", f"HEAD..origin/{branch}")
    except UpdaterError:
        diffstat = ""
    return {
        "available": True,
        "branch": branch,
        "local_sha": local,
        "local_sha_short": local[:7],
        "remote_sha": remote,
        "remote_sha_short": remote[:7],
        "commits_ahead": count,
        "commits": commits,
        "diffstat": diffstat,
    }


def apply_update() -> dict:
    """Fast-forward pull. Refuses if there are uncommitted local changes."""
    if not is_git_clone():
        raise UpdaterError("This install isn't a git clone.")
    if has_local_changes():
        raise UpdaterError(
            "There are uncommitted edits on this PC. Review them (git status) and either "
            "commit, stash, or revert before updating."
        )
    branch = current_branch()
    # --ff-only so we never merge; if origin diverged, surface it clearly.
    before = current_sha()
    try:
        _git("pull", "--ff-only", "--quiet", "origin", branch, timeout=60)
    except UpdaterError as e:
        raise UpdaterError(f"pull refused (probably diverged from origin): {e}")
    after = current_sha()
    return {"ok": True, "before": before, "after": after,
            "before_short": (before or "")[:7], "after_short": (after or "")[:7]}


def schedule_restart(delay_sec: float = 1.5) -> None:
    """Write the restart marker, then exit the process shortly after so the current HTTP
    response has time to flush. The supervisor brings the service back on the new code.
    """
    try:
        RESTART_MARKER.write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        # Non-fatal; the restart marker is informational for the next boot.
        pass

    def _exit():
        time.sleep(delay_sec)
        # _exit skips atexit handlers — the HTTP server is daemon-threaded so nothing to
        # clean up, and sys.exit() can hang if a thread refuses to join.
        os._exit(0)

    threading.Thread(target=_exit, daemon=True).start()


def clear_restart_marker() -> None:
    """Called at startup — the marker's only job was to tell the admin a restart happened."""
    try:
        RESTART_MARKER.unlink(missing_ok=True)
    except OSError:
        pass
