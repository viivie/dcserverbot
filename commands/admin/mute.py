"""Scheduled Discord communication timeouts for prefix moderation commands."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from typing import Any

import discord


LOGGER = logging.getLogger("fumao-worship-bot")
UTC_PLUS_8 = timezone(timedelta(hours=8), name="UTC+8")
MAX_TIMEOUT = timedelta(days=28)
MAX_TARGETS = 20
ID_PATTERN = re.compile(r"^\d{17,20}$")
USER_MENTION_PATTERN = re.compile(r"^<@!?(\d{17,20})>$")
TIME_ONLY_PATTERN = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")
SHORT_RANGE_PATTERN = re.compile(
    r"^(?P<start>\d{1,2}:\d{2}(?::\d{2})?)\s*[-~]\s*"
    r"(?P<end>\d{1,2}:\d{2}(?::\d{2})?)$"
)
FOUR_PART_RANGE_PATTERN = re.compile(
    r"^(\d{1,2}):(\d{2}):(\d{1,2}):(\d{2})$"
)


@dataclass(frozen=True)
class MuteRequest:
    target_ids: tuple[str, ...]
    start_at_ms: int
    end_at_ms: int


def parse_mute_arguments(arguments: str, *, now: datetime | None = None) -> MuteRequest:
    """Parse ``@members start-end`` using Asia/Taipei as the default timezone."""
    values = arguments.strip().split()
    if not values:
        raise ValueError(
            "用法：&mute @使用者,@使用者 開始時間-結束時間，例如 `&mute @A,@B 20:00-21:00`"
        )

    target_ids: list[str] = []
    time_start = 0
    for index, value in enumerate(values):
        pieces = [piece.strip() for piece in value.split(",") if piece.strip()]
        if not pieces:
            continue
        parsed_pieces: list[str] = []
        for piece in pieces:
            target_id = _parse_target_id(piece)
            if target_id is None:
                time_start = index
                break
            parsed_pieces.append(target_id)
        else:
            target_ids.extend(parsed_pieces)
            time_start = index + 1
            continue
        break

    target_ids = list(dict.fromkeys(target_ids))
    if not target_ids:
        raise ValueError("請先指定至少一位使用者，格式例如 `@使用者,@使用者`。")
    if len(target_ids) > MAX_TARGETS:
        raise ValueError(f"一次最多只能指定 {MAX_TARGETS} 位使用者。")

    time_text = " ".join(values[time_start:]).strip()
    if not time_text:
        raise ValueError(
            "請指定開始與結束時間，例如 `20:00-21:00` 或 `20:00:21:00`。"
        )

    current = now or datetime.now(UTC_PLUS_8)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC_PLUS_8)
    else:
        current = current.astimezone(UTC_PLUS_8)
    start_at, end_at = _parse_time_range(time_text, current)
    if end_at <= current:
        raise ValueError("結束時間必須晚於現在時間。")

    effective_start = max(start_at, current)
    if end_at - effective_start > MAX_TIMEOUT:
        raise ValueError("Discord 最長只能禁言 28 天，請縮短時間範圍。")

    return MuteRequest(
        target_ids=tuple(target_ids),
        start_at_ms=_to_timestamp_ms(start_at),
        end_at_ms=_to_timestamp_ms(end_at),
    )


def format_mute_time(timestamp_ms: int) -> str:
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).astimezone(
        UTC_PLUS_8
    ).strftime("%Y-%m-%d %H:%M:%S UTC+8")


def _parse_target_id(value: str) -> str | None:
    mention = USER_MENTION_PATTERN.fullmatch(value)
    if mention:
        return mention.group(1)
    return value if ID_PATTERN.fullmatch(value) else None


def _parse_time_range(value: str, now: datetime) -> tuple[datetime, datetime]:
    normalized = value.strip().replace("：", ":")

    four_part = FOUR_PART_RANGE_PATTERN.fullmatch(normalized)
    if four_part:
        start_text = f"{four_part.group(1)}:{four_part.group(2)}"
        end_text = f"{four_part.group(3)}:{four_part.group(4)}"
        start_at = _parse_time_endpoint(start_text, now.date())
        end_at = _parse_time_endpoint(end_text, now.date())
    else:
        short_range = SHORT_RANGE_PATTERN.fullmatch(normalized)
        if short_range:
            start_at = _parse_time_endpoint(short_range.group("start"), now.date())
            end_at = _parse_time_endpoint(short_range.group("end"), now.date())
        else:
            endpoints = re.split(r"\s*(?:~|至|到)\s*", normalized, maxsplit=1)
            if len(endpoints) != 2:
                raise ValueError(
                    "時間格式錯誤，請使用 `20:00-21:00`、`20:00:21:00`，"
                    "或 `2026-12-01T20:00~2026-12-01T21:00`。"
                )
            start_at = _parse_datetime_endpoint(endpoints[0])
            end_at = _parse_datetime_endpoint(endpoints[1])

    if end_at <= start_at:
        if _is_time_only_range(normalized):
            end_at += timedelta(days=1)
        else:
            raise ValueError("結束時間必須晚於開始時間。")

    if _is_time_only_range(normalized) and end_at <= now:
        start_at += timedelta(days=1)
        end_at += timedelta(days=1)

    return start_at, end_at


def _is_time_only_range(value: str) -> bool:
    normalized = value.replace("：", ":").strip()
    return bool(
        SHORT_RANGE_PATTERN.fullmatch(normalized)
        or FOUR_PART_RANGE_PATTERN.fullmatch(normalized)
    )


def _parse_time_endpoint(value: str, current_date: date) -> datetime:
    match = TIME_ONLY_PATTERN.fullmatch(value.strip())
    if not match:
        raise ValueError("時間格式錯誤，請使用 `HH:MM` 或 `HH:MM:SS`。")
    hour, minute = int(match.group(1)), int(match.group(2))
    second = int(match.group(3) or 0)
    try:
        parsed_time = datetime_time(hour, minute, second)
    except ValueError as error:
        raise ValueError("時間格式錯誤，請確認時、分、秒的數值有效。") from error
    return datetime.combine(current_date, parsed_time).replace(tzinfo=UTC_PLUS_8)


def _parse_datetime_endpoint(value: str) -> datetime:
    normalized = value.strip().replace("T", " ")
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as error:
        raise ValueError(
            "日期時間格式錯誤，請使用 `YYYY-MM-DDTHH:MM`。"
        ) from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC_PLUS_8)
    return parsed.astimezone(UTC_PLUS_8)


def _to_timestamp_ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)


class MuteScheduler:
    """Persisted scheduler that applies due Discord communication timeouts."""

    def __init__(self, client: Any, store: Any) -> None:
        self.client = client
        self.store = store
        self.process_lock = asyncio.Lock()

    async def run_periodically(self) -> None:
        try:
            while True:
                try:
                    await self.process_due()
                except Exception:
                    LOGGER.exception("scheduled mute worker failed; it will retry")
                await asyncio.sleep(10)
        except asyncio.CancelledError:
            raise

    async def schedule(
        self,
        guild_id: str,
        target_ids: tuple[str, ...],
        start_at_ms: int,
        end_at_ms: int,
        created_by: str,
    ) -> list[int]:
        mute_ids = await asyncio.to_thread(
            self.store.create_scheduled_mutes,
            guild_id,
            target_ids,
            start_at_ms,
            end_at_ms,
            created_by,
        )
        await self.process_due()
        return mute_ids

    async def process_due(self) -> None:
        async with self.process_lock:
            now_ms = int(time.time() * 1000)
            await asyncio.to_thread(self.store.complete_expired_scheduled_mutes, now_ms)
            records = await asyncio.to_thread(self.store.list_due_scheduled_mutes, now_ms)
            for record in records:
                await self._apply_timeout(record)

    async def _apply_timeout(self, record: dict[str, Any]) -> None:
        guild = self.client.get_guild(int(record["guild_id"]))
        if guild is None:
            return

        member = guild.get_member(int(record["user_id"]))
        if member is None:
            try:
                member = await guild.fetch_member(int(record["user_id"]))
            except discord.NotFound:
                return
            except discord.Forbidden:
                LOGGER.warning(
                    "cannot fetch member %s in guild %s for scheduled mute",
                    record["user_id"],
                    record["guild_id"],
                )
                return
            except discord.HTTPException:
                LOGGER.exception(
                    "Discord API failed while fetching member %s in guild %s",
                    record["user_id"],
                    record["guild_id"],
                )
                return

        end_at = datetime.fromtimestamp(record["end_at"] / 1000, tz=timezone.utc)
        current_timeout = member.timed_out_until
        if current_timeout is not None and current_timeout >= end_at:
            await asyncio.to_thread(
                self.store.mark_scheduled_mute_applied,
                record["id"],
                int(time.time() * 1000),
            )
            return

        try:
            await member.timeout(
                end_at,
                reason=f"Scheduled mute by administrator {record['created_by']}",
            )
        except discord.Forbidden:
            LOGGER.warning(
                "cannot timeout member %s in guild %s; missing Moderate Members "
                "permission or hierarchy",
                record["user_id"],
                record["guild_id"],
            )
        except discord.HTTPException:
            LOGGER.exception(
                "Discord API failed while applying scheduled mute %s",
                record["id"],
            )
        else:
            await asyncio.to_thread(
                self.store.mark_scheduled_mute_applied,
                record["id"],
                int(time.time() * 1000),
            )
