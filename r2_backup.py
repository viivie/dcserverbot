"""Cloudflare R2 backup for the SQLite database."""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import Config


LOGGER = logging.getLogger("fumao-worship-bot.r2")
SQLITE_MIME_TYPE = "application/x-sqlite3"


class R2Backup:
    """Upload SQLite snapshots to a private Cloudflare R2 bucket."""

    def __init__(self, config: Config) -> None:
        self.endpoint_url = config.r2_endpoint_url
        self.access_key_id = config.r2_access_key_id
        self.secret_access_key = config.r2_secret_access_key
        self.bucket = config.r2_bucket
        self.prefix = config.r2_backup_prefix.strip("/")
        self.filename = config.r2_backup_filename
        self.interval = config.r2_backup_interval
        self.retention_count = config.r2_backup_retention_count

    @property
    def configured(self) -> bool:
        return all(
            (
                self.endpoint_url,
                self.access_key_id,
                self.secret_access_key,
                self.bucket,
            )
        )

    @property
    def enabled(self) -> bool:
        return self.configured

    async def run_periodically(self, database_path: Path) -> None:
        if not self.enabled:
            return

        while True:
            try:
                await asyncio.to_thread(self.backup_now, database_path)
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.exception("Cloudflare R2 database backup failed")
            await asyncio.sleep(self.interval)

    def backup_now(self, database_path: Path) -> None:
        snapshot_path = self._create_snapshot(database_path)
        try:
            client = self._build_client()
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            archive_key = self._key("archive", f"{timestamp}-{self.filename}")
            latest_key = self._key("latest", self.filename)

            extra_args = {"ContentType": SQLITE_MIME_TYPE}
            client.upload_file(
                str(snapshot_path),
                self.bucket,
                archive_key,
                ExtraArgs=extra_args,
            )
            client.upload_file(
                str(snapshot_path),
                self.bucket,
                latest_key,
                ExtraArgs=extra_args,
            )
            self._remove_expired_archives(client)
            LOGGER.info("backed up %s to R2 as %s", database_path.name, latest_key)
        finally:
            snapshot_path.unlink(missing_ok=True)

    def _key(self, category: str, filename: str) -> str:
        parts = [part for part in (self.prefix, category, filename) if part]
        return "/".join(parts)

    def _build_client(self) -> Any:
        try:
            import boto3
        except ImportError as error:
            raise RuntimeError(
                "R2 backup needs boto3; install dependencies with "
                "pip install -r requirements.txt"
            ) from error

        return boto3.client(
            service_name="s3",
            endpoint_url=self.endpoint_url,
            aws_access_key_id=self.access_key_id,
            aws_secret_access_key=self.secret_access_key,
            region_name="auto",
        )

    def _remove_expired_archives(self, client: Any) -> None:
        archive_prefix = self._key("archive", "") + "/"
        objects: list[dict[str, Any]] = []
        request: dict[str, Any] = {
            "Bucket": self.bucket,
            "Prefix": archive_prefix,
        }

        while True:
            response = client.list_objects_v2(**request)
            objects.extend(response.get("Contents", []))
            if not response.get("IsTruncated"):
                break
            request["ContinuationToken"] = response["NextContinuationToken"]

        objects.sort(key=lambda item: str(item.get("Key", "")), reverse=True)
        expired = objects[self.retention_count :]
        if not expired:
            return

        client.delete_objects(
            Bucket=self.bucket,
            Delete={
                "Objects": [{"Key": item["Key"]} for item in expired],
                "Quiet": True,
            },
        )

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
