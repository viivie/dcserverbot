"""Google Drive OAuth backup for the SQLite database."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Awaitable, Callable

from config import Config


LOGGER = logging.getLogger("fumao-worship-bot.google-drive")
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
SQLITE_MIME_TYPE = "application/x-sqlite3"
BackupErrorHandler = Callable[[Exception], Awaitable[None]]


def _escape_drive_query(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


class GoogleDriveBackup:
    """Periodically overwrite one private SQLite backup in Google Drive."""

    def __init__(self, config: Config) -> None:
        self.client_file = Path(config.google_drive_client_file)
        self.token_file = Path(config.google_drive_token_file)
        self.folder_id = config.google_drive_folder_id
        self.filename = config.google_drive_filename
        self.interval = config.google_drive_backup_interval

    @property
    def configured(self) -> bool:
        # Keep the task enabled when OAuth files are missing so the
        # administrator receives a DM explaining that setup is incomplete.
        return bool(self.folder_id)

    @property
    def enabled(self) -> bool:
        return self.configured

    async def run_periodically(
        self,
        database_path: Path,
        *,
        on_error: BackupErrorHandler | None = None,
    ) -> None:
        if not self.enabled:
            return

        while True:
            try:
                await asyncio.to_thread(self.backup_now, database_path)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                LOGGER.exception("Google Drive database backup failed")
                if on_error is not None:
                    try:
                        await on_error(error)
                    except Exception:
                        LOGGER.exception("Google Drive backup error notification failed")
            await asyncio.sleep(self.interval)

    def backup_now(self, database_path: Path) -> None:
        snapshot_path: Path | None = None
        try:
            snapshot_path = self._create_snapshot(database_path)
            service = self._build_service()
            query = (
                f"name = '{_escape_drive_query(self.filename)}' "
                f"and '{_escape_drive_query(self.folder_id)}' in parents "
                "and trashed = false"
            )
            files = (
                service.files()
                .list(
                    q=query,
                    spaces="drive",
                    pageSize=1,
                    fields="files(id,name)",
                    includeItemsFromAllDrives=True,
                    supportsAllDrives=True,
                )
                .execute()
                .get("files", [])
            )

            from googleapiclient.http import MediaFileUpload

            media = MediaFileUpload(
                str(snapshot_path),
                mimetype=SQLITE_MIME_TYPE,
                resumable=False,
            )
            if files:
                service.files().update(
                    fileId=files[0]["id"],
                    media_body=media,
                    supportsAllDrives=True,
                ).execute()
                LOGGER.info("backed up %s to Google Drive", database_path.name)
            else:
                service.files().create(
                    body={"name": self.filename, "parents": [self.folder_id]},
                    media_body=media,
                    fields="id",
                    supportsAllDrives=True,
                ).execute()
                LOGGER.info("created Google Drive backup %s", self.filename)
        finally:
            if snapshot_path is not None:
                snapshot_path.unlink(missing_ok=True)

    def install_token(self, content: bytes) -> None:
        """Validate and atomically replace the OAuth token file."""
        if len(content) > 1_048_576:
            raise ValueError("token 檔案不可超過 1 MB")
        try:
            payload = json.loads(content.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("token 不是有效的 UTF-8 JSON 檔案") from error

        if not isinstance(payload, dict):
            raise ValueError("token JSON 必須是物件格式")
        required_fields = ("refresh_token", "client_id", "client_secret", "token_uri")
        missing_fields = [field for field in required_fields if not payload.get(field)]
        if missing_fields:
            raise ValueError(
                "token 缺少必要欄位：" + ", ".join(missing_fields)
            )

        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        try:
            file_descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{self.token_file.name}.",
                suffix=".tmp",
                dir=self.token_file.parent,
            )
            temporary_path = Path(temporary_name)
            with os.fdopen(file_descriptor, "w", encoding="utf-8") as token_file:
                json.dump(payload, token_file, ensure_ascii=False, indent=2)
                token_file.write("\n")
                token_file.flush()
                os.fsync(token_file.fileno())
            os.chmod(temporary_path, 0o600)
            os.replace(temporary_path, self.token_file)
            temporary_path = None
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def _build_service(self):
        if not self.client_file.is_file():
            raise RuntimeError(f"找不到 Google OAuth Client JSON：{self.client_file}")
        if not self.token_file.is_file():
            raise RuntimeError(
                f"找不到 Google Drive OAuth token：{self.token_file}；"
                "請先執行 python google_drive_auth.py"
            )

        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        try:
            credentials = Credentials.from_authorized_user_file(
                str(self.token_file),
                scopes=[DRIVE_SCOPE],
            )
        except (OSError, ValueError, json.JSONDecodeError) as error:
            raise RuntimeError(f"無法讀取 Google Drive OAuth token：{self.token_file}") from error

        if credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
            self.token_file.write_text(credentials.to_json(), encoding="utf-8")
        if not credentials.valid:
            raise RuntimeError(
                "Google Drive OAuth token 已失效，請重新執行 python google_drive_auth.py"
            )

        return build("drive", "v3", credentials=credentials, cache_discovery=False)

    @staticmethod
    def _create_snapshot(database_path: Path) -> Path:
        file_descriptor, temporary_name = tempfile.mkstemp(
            prefix="fumao-database-",
            suffix=".db",
        )
        os.close(file_descriptor)
        snapshot_path = Path(temporary_name)
        try:
            with sqlite3.connect(database_path) as source, sqlite3.connect(snapshot_path) as target:
                source.backup(target)
        except Exception:
            snapshot_path.unlink(missing_ok=True)
            raise
        return snapshot_path
