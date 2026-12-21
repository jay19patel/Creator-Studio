"""Thin wrapper around the Drive v3 API, scoped to the app's own files
(`drive.file` scope — this app can only see/edit files it created, not the
user's whole Drive). All source documents and reference photos a user adds,
and every asset this app renders, live under one per-user app folder.
"""

from __future__ import annotations

import datetime as dt
import io

from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload
from sqlalchemy.orm import Session

from app.auth.crypto import decrypt, encrypt
from app.config import get_settings
from app.models import User

APP_FOLDER_NAME = "Creator Studio"


def _credentials_for(user: User) -> Credentials:
    s = get_settings()
    creds = Credentials(
        token=decrypt(user.drive_access_token_enc),
        refresh_token=decrypt(user.drive_refresh_token_enc),
        token_uri="https://oauth2.googleapis.com/token",
        client_id=s.google_client_id,
        client_secret=s.google_client_secret,
        scopes=["https://www.googleapis.com/auth/drive.file"],
    )
    return creds


def _refresh_if_needed(creds: Credentials, user: User, db: Session) -> None:
    if creds.valid:
        return
    creds.refresh(GoogleAuthRequest())
    user.drive_access_token_enc = encrypt(creds.token)
    user.drive_token_expiry = creds.expiry.replace(tzinfo=dt.timezone.utc) if creds.expiry else None
    db.commit()


class DriveService:
    """Open one of these per request/task; it holds a live API client."""

    def __init__(self, user: User, db: Session):
        self.user = user
        self.db = db
        creds = _credentials_for(user)
        _refresh_if_needed(creds, user, db)
        self._client = build("drive", "v3", credentials=creds, cache_discovery=False)

    def ensure_app_folder(self) -> str:
        """Return this user's "Creator Studio" Drive folder id, creating it once."""
        if self.user.drive_folder_id:
            return self.user.drive_folder_id
        existing = (
            self._client.files()
            .list(
                q=(
                    f"name='{APP_FOLDER_NAME}' and mimeType='application/vnd.google-apps.folder' "
                    "and trashed=false"
                ),
                spaces="drive",
                fields="files(id)",
            )
            .execute()
            .get("files", [])
        )
        if existing:
            folder_id = existing[0]["id"]
        else:
            folder = (
                self._client.files()
                .create(
                    body={"name": APP_FOLDER_NAME, "mimeType": "application/vnd.google-apps.folder"},
                    fields="id",
                )
                .execute()
            )
            folder_id = folder["id"]
        self.user.drive_folder_id = folder_id
        self.db.commit()
        return folder_id

    def upload_bytes(self, name: str, data: bytes, mime_type: str, parent_id: str | None = None) -> str:
        parent_id = parent_id or self.ensure_app_folder()
        media = MediaIoBaseUpload(io.BytesIO(data), mimetype=mime_type, resumable=False)
        file = (
            self._client.files()
            .create(body={"name": name, "parents": [parent_id]}, media_body=media, fields="id")
            .execute()
        )
        return file["id"]

    def list_files(self, parent_id: str | None = None) -> list[dict]:
        parent_id = parent_id or self.ensure_app_folder()
        resp = (
            self._client.files()
            .list(
                q=f"'{parent_id}' in parents and trashed=false",
                fields="files(id, name, mimeType, modifiedTime, webViewLink)",
                orderBy="modifiedTime desc",
            )
            .execute()
        )
        return resp.get("files", [])

    def download_bytes(self, file_id: str) -> bytes:
        request = self._client.files().get_media(fileId=file_id)
        buf = io.BytesIO()
        downloader = MediaIoBaseDownload(buf, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        return buf.getvalue()
