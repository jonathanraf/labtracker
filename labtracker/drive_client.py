"""Minimal Google Drive API v3 client for the LabTracker updater.

Authenticates with a service account (RS256 JWT -> OAuth 2.0 access token),
then uses that token to list and download files from a specific Drive
folder. No `google-api-python-client` dependency — just urllib + PyJWT.

Scopes used:
    https://www.googleapis.com/auth/drive.readonly   (default, for office PCs)
    https://www.googleapis.com/auth/drive.file       (dev-side release script)

The service account's email must be granted access to the release folder
in Drive (share the folder with the service account's email, Viewer for
office PCs, Editor for the dev-side script).
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

try:
    import jwt as _jwt  # PyJWT
except ImportError as e:  # pragma: no cover
    raise ImportError(
        "LabTracker's Google Drive updater needs PyJWT[crypto]. "
        "Install with: pip install 'PyJWT[crypto]>=2.8'"
    ) from e


class DriveError(Exception):
    """Any failure talking to Drive (network, auth, API error)."""


_TOKEN_URL = "https://oauth2.googleapis.com/token"
_DRIVE_API = "https://www.googleapis.com/drive/v3"

SCOPE_READONLY = "https://www.googleapis.com/auth/drive.readonly"
SCOPE_FILE = "https://www.googleapis.com/auth/drive.file"


class DriveClient:
    """Service-account-backed Drive v3 client.

    One instance per service-account JSON. Access tokens are cached and
    refreshed shortly before expiry.
    """

    def __init__(
        self,
        service_account_json: dict | str | Path,
        *,
        scope: str = SCOPE_READONLY,
    ):
        sa = self._load_sa(service_account_json)
        required = ("client_email", "private_key", "token_uri")
        missing = [k for k in required if not sa.get(k)]
        if missing:
            raise DriveError(f"Service account JSON missing keys: {missing!r}")
        self._sa = sa
        self._scope = scope
        self._token: Optional[str] = None
        self._token_exp: float = 0.0

    @staticmethod
    def _load_sa(src: dict | str | Path) -> dict:
        if isinstance(src, dict):
            return src
        p = Path(src)
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise DriveError(f"Can't read service account JSON at {p}: {e}") from e

    # ----- auth -----

    def _sign_jwt(self) -> str:
        now = int(time.time())
        payload = {
            "iss": self._sa["client_email"],
            "scope": self._scope,
            "aud": self._sa.get("token_uri", _TOKEN_URL),
            "iat": now,
            "exp": now + 3600,
        }
        try:
            return _jwt.encode(
                payload, self._sa["private_key"], algorithm="RS256"
            )
        except Exception as e:
            raise DriveError(f"Failed to sign service-account JWT: {e!r}") from e

    def _get_access_token(self) -> str:
        if self._token and time.time() < self._token_exp - 60:
            return self._token
        assertion = self._sign_jwt()
        body = urllib.parse.urlencode(
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            }
        ).encode("ascii")
        req = urllib.request.Request(
            self._sa.get("token_uri", _TOKEN_URL),
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            raise DriveError(
                f"Access token exchange returned HTTP {e.code}: {body}"
            ) from e
        except Exception as e:
            raise DriveError(f"Access token exchange failed: {e!r}") from e
        token = data.get("access_token")
        if not token:
            raise DriveError(f"Token response missing access_token: {data!r}")
        self._token = token
        self._token_exp = time.time() + int(data.get("expires_in", 3600))
        return token

    # ----- API -----

    def _api(
        self,
        path: str,
        params: dict | None = None,
        *,
        binary: bool = False,
        method: str = "GET",
        data: bytes | None = None,
        content_type: str | None = None,
        timeout: float = 120.0,
    ) -> Any:
        token = self._get_access_token()
        url = f"{_DRIVE_API}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"Authorization": f"Bearer {token}"}
        if content_type:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(
            url, headers=headers, method=method, data=data
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                if binary:
                    return raw
                if not raw:
                    return {}
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            raise DriveError(
                f"Drive API {method} {path} returned HTTP {e.code}: {body}"
            ) from e
        except Exception as e:
            raise DriveError(f"Drive API {method} {path} failed: {e!r}") from e

    def find_file_by_name(self, folder_id: str, name: str) -> Optional[dict]:
        """Find a file by exact name inside the given folder. Trashed files ignored."""
        safe_name = name.replace("\\", "\\\\").replace("'", "\\'")
        q = (
            f"'{folder_id}' in parents and name = '{safe_name}' "
            "and trashed = false"
        )
        data = self._api(
            "/files",
            {
                "q": q,
                "fields": "files(id,name,modifiedTime,size,md5Checksum)",
                "pageSize": 10,
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            },
        )
        files = data.get("files") or []
        return files[0] if files else None

    def download_file(self, file_id: str) -> bytes:
        """Download the media contents for a non-Google-native file."""
        return self._api(
            f"/files/{file_id}",
            {"alt": "media", "supportsAllDrives": "true"},
            binary=True,
            timeout=300.0,
        )

    # ----- Dev-side helpers (only used by scripts/release.py) -----
    #
    # These require the drive.file scope and that the service account has
    # Editor access to the release folder.

    def upload_or_replace(
        self,
        folder_id: str,
        name: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> dict:
        """Create `name` in `folder_id`, or overwrite media if it already exists.
        Returns the file metadata.
        """
        existing = self.find_file_by_name(folder_id, name)
        if existing:
            return self._media_update(existing["id"], data, content_type)
        return self._multipart_create(folder_id, name, data, content_type)

    def _multipart_create(
        self, folder_id: str, name: str, data: bytes, content_type: str
    ) -> dict:
        boundary = "labtracker_boundary_" + str(int(time.time()))
        metadata = json.dumps({"name": name, "parents": [folder_id]})
        body = (
            f"--{boundary}\r\n"
            "Content-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{metadata}\r\n"
            f"--{boundary}\r\n"
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
        token = self._get_access_token()
        url = (
            "https://www.googleapis.com/upload/drive/v3/files?"
            "uploadType=multipart&supportsAllDrives=true"
        )
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": f"multipart/related; boundary={boundary}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=300.0) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body_txt = e.read().decode("utf-8", "replace")
            raise DriveError(
                f"Drive upload returned HTTP {e.code}: {body_txt}"
            ) from e
        except Exception as e:
            raise DriveError(f"Drive upload failed: {e!r}") from e

    def _media_update(
        self, file_id: str, data: bytes, content_type: str
    ) -> dict:
        token = self._get_access_token()
        url = (
            f"https://www.googleapis.com/upload/drive/v3/files/{file_id}"
            "?uploadType=media&supportsAllDrives=true"
        )
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": content_type,
            },
            method="PATCH",
        )
        try:
            with urllib.request.urlopen(req, timeout=300.0) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body_txt = e.read().decode("utf-8", "replace")
            raise DriveError(
                f"Drive media update returned HTTP {e.code}: {body_txt}"
            ) from e
        except Exception as e:
            raise DriveError(f"Drive media update failed: {e!r}") from e
