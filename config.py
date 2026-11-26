"""Environment configuration and shared constants."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


BOT_DIR = Path(__file__).resolve().parent
ROOT = BOT_DIR.parent
TARGET_USER_ID = "1146045542082809866"


def load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        if key and key not in os.environ:
            os.environ[key] = value


def first_environment_value(*names: str) -> str:
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def first_environment_name(*names: str) -> str:
    for name in names:
        if os.getenv(name, "").strip():
            return name
    return "none"


@dataclass(frozen=True)
class Config:
    bot_token: str
    data_file: str
    r2_endpoint_url: str
    r2_access_key_id: str
    r2_secret_access_key: str
    r2_bucket: str
    r2_backup_prefix: str
    r2_backup_filename: str
    r2_backup_interval: int
    r2_backup_retention_count: int

    @classmethod
    def from_env(cls) -> "Config":
        load_dotenv(BOT_DIR / ".env")
        load_dotenv(ROOT / ".env")
        return cls(
            bot_token=first_environment_value("DISCORD_BOT_TOKEN", "DISCORD_TOKEN", "BOT_TOKEN", "TOKEN")
            .removeprefix("Bot ")
            .strip(),
            data_file=str(BOT_DIR / "data" / "database.db"),
            r2_endpoint_url=os.getenv("R2_ENDPOINT_URL", "").strip(),
            r2_access_key_id=os.getenv("R2_ACCESS_KEY_ID", "").strip(),
            r2_secret_access_key=os.getenv("R2_SECRET_ACCESS_KEY", "").strip(),
            r2_bucket=os.getenv("R2_BUCKET", "").strip(),
            r2_backup_prefix=os.getenv("R2_BACKUP_PREFIX", "fumao-bot").strip()
            or "fumao-bot",
            r2_backup_filename=os.getenv("R2_BACKUP_FILENAME", "database.db").strip()
            or "database.db",
            r2_backup_interval=_positive_int(
                os.getenv("R2_BACKUP_INTERVAL", "3600"),
                default=3600,
            ),
            r2_backup_retention_count=_positive_int(
                os.getenv("R2_BACKUP_RETENTION_COUNT", "7"),
                default=7,
            ),
        )


def _positive_int(value: str, *, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default
