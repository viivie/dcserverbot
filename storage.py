"""SQLite storage for worship counts and avatar cache."""

from __future__ import annotations

import json
import math
import random
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from commands.worship import next_streak, previous_date, taipei_today

ECONOMY_LOG_RETENTION_MS = 3 * 24 * 60 * 60 * 1000
SQLITE_INTEGER_MAX = 9_223_372_036_854_775_807
TAIPEI = timezone(timedelta(hours=8), name="UTC+8")
LOW_WORSHIP_REWARD_LEVEL_MAX = 10
LEGACY_COMBAT_TABLES = (
    "pvp_profiles",
    "pvp_artifacts",
    "pvp_logs",
)


class WorshipStore:
    def __init__(self, data_file: str):
        self.path = self._resolve_path(data_file)
        self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @staticmethod
    def _resolve_path(data_file: str) -> Path:
        raw = (data_file or "data/database.db").strip()
        if raw.startswith("sqlite:///"):
            raw = raw.removeprefix("sqlite:///")

        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = Path(__file__).resolve().parent / path

        return path

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                INSERT OR IGNORE INTO metadata(key, value) VALUES ('total', '0');
                INSERT OR IGNORE INTO metadata(key, value)
                    VALUES ('give_role_permission_migrated', '0');

                CREATE TABLE IF NOT EXISTS actors (
                    actor_id TEXT PRIMARY KEY,
                    streak INTEGER NOT NULL DEFAULT 0,
                    last_date TEXT
                );

                CREATE TABLE IF NOT EXISTS economy_accounts (
                    user_id TEXT PRIMARY KEY,
                    fumao_coins INTEGER NOT NULL DEFAULT 0,
                    crystals INTEGER NOT NULL DEFAULT 0,
                    grace INTEGER NOT NULL DEFAULT 0,
                    level INTEGER NOT NULL DEFAULT 1,
                    last_daily_date TEXT,
                    last_hourly_at INTEGER
                );

                CREATE TABLE IF NOT EXISTS economy_currency_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    amount INTEGER NOT NULL CHECK(amount != 0),
                    source TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_economy_currency_logs_user_time
                    ON economy_currency_logs(user_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS redeem_codes (
                    code TEXT PRIMARY KEY,
                    currency TEXT NOT NULL,
                    amount INTEGER NOT NULL CHECK(amount > 0),
                    max_redemptions INTEGER NOT NULL
                        CHECK(max_redemptions = -1 OR max_redemptions > 0),
                    condition_field TEXT,
                    condition_operator TEXT,
                    condition_value INTEGER,
                    created_by TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    disabled_at INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_redeem_codes_created
                    ON redeem_codes(created_at DESC);

                CREATE TABLE IF NOT EXISTS redeem_code_claims (
                    code TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    redeemed_at INTEGER NOT NULL,
                    redeemed_count INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (code, user_id),
                    FOREIGN KEY (code) REFERENCES redeem_codes(code)
                );
                CREATE INDEX IF NOT EXISTS idx_redeem_code_claims_code
                    ON redeem_code_claims(code, redeemed_at DESC);

                CREATE TABLE IF NOT EXISTS bets (
                    message_id TEXT PRIMARY KEY,
                    guild_id TEXT NOT NULL,
                    channel_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    started_at INTEGER,
                    currency TEXT NOT NULL DEFAULT 'fumao_coins',
                    resolved_outcome TEXT,
                    closed_at INTEGER
                );

                CREATE TABLE IF NOT EXISTS bet_options (
                    bet_message_id TEXT NOT NULL,
                    option_name TEXT NOT NULL,
                    odds REAL NOT NULL,
                    sort_order INTEGER NOT NULL,
                    PRIMARY KEY (bet_message_id, option_name),
                    FOREIGN KEY (bet_message_id) REFERENCES bets(message_id)
                );

                CREATE TABLE IF NOT EXISTS bet_entries (
                    bet_message_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    option_name TEXT NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'fumao_coins',
                    amount INTEGER NOT NULL,
                    created_at INTEGER NOT NULL,
                    PRIMARY KEY (bet_message_id, user_id, option_name, currency),
                    FOREIGN KEY (bet_message_id) REFERENCES bets(message_id)
                );

                CREATE TABLE IF NOT EXISTS bet_prohibitions (
                    bet_message_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    option_name TEXT NOT NULL,
                    PRIMARY KEY (bet_message_id, user_id, option_name),
                    FOREIGN KEY (bet_message_id) REFERENCES bets(message_id)
                );

                CREATE TABLE IF NOT EXISTS interaction_cards (
                    message_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    guild_id TEXT NOT NULL,
                    actor_id TEXT,
                    target_id TEXT NOT NULL,
                    payload TEXT NOT NULL DEFAULT '{}',
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER,
                    resolved_at INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_interaction_cards_pending
                    ON interaction_cards(kind, resolved_at, expires_at);

                CREATE TABLE IF NOT EXISTS prefix_command_permissions (
                    user_id TEXT NOT NULL,
                    command TEXT NOT NULL,
                    granted_at INTEGER NOT NULL,
                    PRIMARY KEY (user_id, command)
                );

                CREATE TABLE IF NOT EXISTS forced_nicknames (
                    guild_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    nickname TEXT NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (guild_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS scheduled_mutes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    start_at INTEGER NOT NULL,
                    end_at INTEGER NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    applied_at INTEGER,
                    completed_at INTEGER,
                    CHECK (end_at > start_at)
                );
                CREATE INDEX IF NOT EXISTS idx_scheduled_mutes_pending
                    ON scheduled_mutes(completed_at, start_at, end_at);

                CREATE TABLE IF NOT EXISTS entertainment_draw_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id TEXT NOT NULL,
                    channel_id TEXT NOT NULL,
                    registration_message_id TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    participant_data TEXT NOT NULL DEFAULT '[]',
                    hunter_id TEXT,
                    survivor_ids TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_entertainment_draw_logs_guild_time
                    ON entertainment_draw_logs(guild_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS deleted_messages (
                    message_id TEXT PRIMARY KEY,
                    guild_id TEXT NOT NULL,
                    channel_id TEXT NOT NULL,
                    author_id TEXT NOT NULL,
                    author_name TEXT NOT NULL,
                    content TEXT NOT NULL,
                    attachments TEXT NOT NULL,
                    created_at INTEGER NOT NULL DEFAULT 0,
                    deleted_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_deleted_messages_channel_time
                    ON deleted_messages(channel_id, deleted_at DESC);

                CREATE TABLE IF NOT EXISTS master_relationships (
                    guild_id TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    master_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    PRIMARY KEY (guild_id, actor_id, master_id)
                );

                """
            )
            columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(deleted_messages)")
            }
            if "created_at" not in columns:
                connection.execute(
                    "ALTER TABLE deleted_messages ADD COLUMN created_at INTEGER NOT NULL DEFAULT 0"
                )
            redeem_claim_columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(redeem_code_claims)")
            }
            if "redeemed_count" not in redeem_claim_columns:
                connection.execute(
                    "ALTER TABLE redeem_code_claims ADD COLUMN redeemed_count INTEGER NOT NULL DEFAULT 1"
                )
            bet_columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(bets)")
            }
            if "closed_at" not in bet_columns:
                connection.execute(
                    "ALTER TABLE bets ADD COLUMN closed_at INTEGER"
                )
            if "currency" not in bet_columns:
                connection.execute(
                    "ALTER TABLE bets ADD COLUMN currency TEXT NOT NULL DEFAULT 'fumao_coins'"
                )
            if "started_at" not in bet_columns:
                connection.execute(
                    "ALTER TABLE bets ADD COLUMN started_at INTEGER"
                )
                connection.execute(
                    "UPDATE bets SET started_at = created_at WHERE started_at IS NULL"
                )
            bet_entry_columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(bet_entries)")
            }
            if "currency" not in bet_entry_columns:
                connection.execute(
                    "ALTER TABLE bet_entries ADD COLUMN currency TEXT NOT NULL DEFAULT 'fumao_coins'"
                )
            bet_entry_primary_key = [
                row[1]
                for row in sorted(
                    connection.execute("PRAGMA table_info(bet_entries)").fetchall(),
                    key=lambda row: row[5],
                )
                if row[5]
            ]
            expected_bet_entry_primary_key = [
                "bet_message_id",
                "user_id",
                "option_name",
                "currency",
            ]
            if bet_entry_primary_key != expected_bet_entry_primary_key:
                connection.execute("ALTER TABLE bet_entries RENAME TO bet_entries_legacy")
                connection.execute(
                    """
                    CREATE TABLE bet_entries (
                        bet_message_id TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        option_name TEXT NOT NULL,
                        currency TEXT NOT NULL DEFAULT 'fumao_coins',
                        amount INTEGER NOT NULL,
                        created_at INTEGER NOT NULL,
                        PRIMARY KEY (bet_message_id, user_id, option_name, currency),
                        FOREIGN KEY (bet_message_id) REFERENCES bets(message_id)
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT INTO bet_entries(
                        bet_message_id, user_id, option_name, currency,
                        amount, created_at
                    )
                    SELECT bet_message_id, user_id, option_name, currency,
                           amount, created_at
                    FROM bet_entries_legacy
                    """
                )
                connection.execute("DROP TABLE bet_entries_legacy")
            migration = connection.execute(
                "SELECT value FROM metadata WHERE key = 'give_role_permission_migrated'"
            ).fetchone()
            if not migration or migration[0] != "1":
                connection.execute(
                    """
                    INSERT OR IGNORE INTO prefix_command_permissions(
                        user_id, command, granted_at
                    )
                    SELECT user_id, 'give_role', granted_at
                    FROM prefix_command_permissions
                    WHERE command = 'give'
                    """
                )
                connection.execute(
                    "DELETE FROM prefix_command_permissions WHERE command = 'give'"
                )
                connection.execute(
                    """
                    UPDATE metadata
                    SET value = '1'
                    WHERE key = 'give_role_permission_migrated'
                    """
                )
            connection.execute("DROP TABLE IF EXISTS targets")
            self._drop_legacy_combat_tables(connection)

    @staticmethod
    def _drop_legacy_combat_tables(connection: sqlite3.Connection) -> None:
        """Remove tables from the retired combat feature during startup."""
        for table_name in LEGACY_COMBAT_TABLES:
            connection.execute(f"DROP TABLE IF EXISTS {table_name}")
        connection.execute("DROP INDEX IF EXISTS idx_pvp_artifacts_user")
        connection.execute("DROP INDEX IF EXISTS idx_pvp_logs_actor_time")

    def total(self) -> int:
        with self.lock, self._connect() as connection:
            row = connection.execute("SELECT value FROM metadata WHERE key = 'total'").fetchone()
            return int(row[0]) if row else 0

    def board(self) -> dict[str, Any]:
        with self.lock, self._connect() as connection:
            total_row = connection.execute("SELECT value FROM metadata WHERE key = 'total'").fetchone()
            return {
                "total": int(total_row[0]) if total_row else 0,
            }

    def apply_worship(
        self,
        actor_id: str,
        display_name: str,
        tribute_percent: int = 0,
    ) -> dict[str, Any]:
        tribute_percent = int(tribute_percent)
        if not 0 <= tribute_percent <= 10:
            raise ValueError("獻祭百分比必須介於 0 到 10。")

        with self.lock, self._connect() as connection:
            row = connection.execute(
                "SELECT streak, last_date FROM actors WHERE actor_id = ?",
                (actor_id,),
            ).fetchone()
            old_streak = int(row[0]) if row else 0
            last_date = row[1] if row else None
            today = taipei_today()
            next_value, counted = next_streak(last_date, old_streak, today)

            account = self._select_economy_account(connection, str(actor_id).removeprefix("discord:"))
            if not counted:
                total_row = connection.execute("SELECT value FROM metadata WHERE key = 'total'").fetchone()
                return {
                    "displayName": display_name,
                    "total": int(total_row[0]) if total_row else 0,
                    "streak": next_value,
                    "counted": False,
                    "reason": "already_counted",
                    "balance": int(account["fumao_coins"]),
                    "tribute_percent": tribute_percent,
                    "tribute_amount": 0,
                    "crystals_reward": 0,
                }

            user_id = str(actor_id).removeprefix("discord:")
            balance = int(account["fumao_coins"])
            tribute_amount = (
                max(100, balance * tribute_percent // 100)
                if tribute_percent > 0
                else 0
            )
            if tribute_amount and balance < tribute_amount:
                total_row = connection.execute("SELECT value FROM metadata WHERE key = 'total'").fetchone()
                return {
                    "displayName": display_name,
                    "total": int(total_row[0]) if total_row else 0,
                    "streak": next_value,
                    "counted": False,
                    "reason": "insufficient_funds",
                    "balance": balance,
                    "tribute_percent": tribute_percent,
                    "tribute_amount": tribute_amount,
                    "crystals_reward": 0,
                }

            worship_level = max(1, int(account.get("level", 1)))
            # The chance scales linearly from 9.5% at 1% tribute to 95% at
            # 10% tribute. Low levels keep the approachable 1-5 reward. At
            # higher levels, the successful reward is calibrated so that its
            # expected value reaches the next level's crystal cost in roughly
            # 10 daily worships at 10% tribute.
            crystal_chance = tribute_percent * 0.095
            from commands.economy import crystal_cost_for_level

            target_level = min(worship_level + 1, 30)
            target_crystal_cost = crystal_cost_for_level(target_level)
            if worship_level <= LOW_WORSHIP_REWARD_LEVEL_MAX:
                crystal_reward_min = 1
                crystal_reward_max = 5
                reward_days = None
            else:
                successful_reward_average = max(
                    1,
                    math.ceil(target_crystal_cost / (10 * 0.95)),
                )
                reward_spread = int(round(successful_reward_average * 0.2))
                crystal_reward_min = max(1, successful_reward_average - reward_spread)
                crystal_reward_max = successful_reward_average + reward_spread
                reward_days = 10
            crystals_reward = (
                random.randint(crystal_reward_min, crystal_reward_max)
                if random.random() < min(1.0, crystal_chance)
                else 0
            )
            connection.execute(
                """
                INSERT INTO actors(actor_id, streak, last_date) VALUES (?, ?, ?)
                ON CONFLICT(actor_id) DO UPDATE SET streak = excluded.streak, last_date = excluded.last_date
                """,
                (actor_id, next_value, today),
            )
            connection.execute(
                "UPDATE metadata SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'total'"
            )
            connection.execute(
                "UPDATE economy_accounts SET fumao_coins = fumao_coins - ?, crystals = crystals + ? WHERE user_id = ?",
                (tribute_amount, crystals_reward, user_id),
            )
            self._record_economy_currency_change(
                connection,
                user_id,
                "fumao_coins",
                -tribute_amount,
                f"膜拜獻祭 {tribute_percent}%",
                int(time.time() * 1000),
            )
            if crystals_reward:
                self._record_economy_currency_change(
                    connection,
                    user_id,
                    "crystals",
                    crystals_reward,
                    "膜拜獻祭獎勵",
                    int(time.time() * 1000),
                )

            total_row = connection.execute("SELECT value FROM metadata WHERE key = 'total'").fetchone()
            return {
                "displayName": display_name,
                "total": int(total_row[0]) if total_row else 0,
                "streak": next_value,
                "counted": counted,
                "reason": "counted",
                "balance": balance - tribute_amount,
                "tribute_percent": tribute_percent,
                "tribute_amount": tribute_amount,
                "crystals_reward": crystals_reward,
                "crystal_chance": crystal_chance,
                "crystal_reward_min": crystal_reward_min,
                "crystal_reward_max": crystal_reward_max,
                "worship_level": worship_level,
                "crystal_target_level": target_level,
                "crystal_target_cost": target_crystal_cost,
                "crystal_reward_days": reward_days,
            }

    def reset_worship_today(self, actor_id: str) -> dict[str, Any]:
        """Clear today's worship claim while preserving the streak on retry."""
        normalized_actor_id = str(actor_id).removeprefix("discord:")
        storage_actor_id = f"discord:{normalized_actor_id}"
        today = taipei_today()
        with self.lock, self._connect() as connection:
            row = connection.execute(
                "SELECT streak, last_date FROM actors WHERE actor_id = ?",
                (storage_actor_id,),
            ).fetchone()
            if row is None or row[1] != today:
                return {
                    "reset": False,
                    "user_id": normalized_actor_id,
                    "streak": int(row[0]) if row else 0,
                    "reason": "not_worshipped_today",
                }

            old_streak = int(row[0])
            restored_streak = max(0, old_streak - 1)
            connection.execute(
                """
                UPDATE actors
                SET streak = ?, last_date = ?
                WHERE actor_id = ?
                """,
                (restored_streak, previous_date(today), storage_actor_id),
            )
            return {
                "reset": True,
                "user_id": normalized_actor_id,
                "streak": restored_streak,
                "reason": "reset",
            }

    @staticmethod
    def _economy_account_from_row(row: tuple[Any, ...] | None) -> dict[str, Any]:
        if row is None:
            return {
                "user_id": "",
                "fumao_coins": 0,
                "crystals": 0,
                "grace": 0,
                "level": 1,
                "last_daily_date": None,
                "last_hourly_at": None,
            }
        return {
            "user_id": str(row[0]),
            "fumao_coins": int(row[1]),
            "crystals": int(row[2]),
            "grace": int(row[3]),
            "level": int(row[4]),
            "last_daily_date": row[5],
            "last_hourly_at": int(row[6]) if row[6] is not None else None,
        }

    @staticmethod
    def _select_economy_account(connection: sqlite3.Connection, user_id: str) -> dict[str, Any]:
        row = connection.execute(
            """
            SELECT user_id, fumao_coins, crystals, grace, level,
                   last_daily_date, last_hourly_at
            FROM economy_accounts
            WHERE user_id = ?
            """,
            (str(user_id),),
        ).fetchone()
        if row is None:
            connection.execute(
                "INSERT INTO economy_accounts(user_id) VALUES (?)",
                (str(user_id),),
            )
            return WorshipStore._economy_account_from_row((str(user_id), 0, 0, 0, 1, None, None))
        return WorshipStore._economy_account_from_row(row)

    def economy_account(self, user_id: str) -> dict[str, Any]:
        with self.lock, self._connect() as connection:
            return self._select_economy_account(connection, str(user_id))

    def create_redeem_code(
        self,
        code: str,
        currency: str,
        amount: int,
        max_redemptions: int = 1,
        condition_field: str | None = None,
        condition_operator: str | None = None,
        condition_value: int | None = None,
        created_by: str = "system",
    ) -> None:
        """Create a redeem code with an optional account condition.

        ``max_redemptions`` is the number of successful uses allowed per user.
        ``-1`` means unlimited.  Conditions can separately limit the total
        number of users or total successful uses.
        """
        currency_columns = {
            "fumao_coins": "fumao_coins",
            "crystals": "crystals",
            "grace": "grace",
        }
        if currency not in currency_columns:
            raise ValueError(f"未知的貨幣種類：{currency}")
        amount = int(amount)
        if not 1 <= amount <= 9_000_000_000_000_000_000:
            raise ValueError("兌換碼發放數量超出允許範圍。")
        max_redemptions = int(max_redemptions)
        if max_redemptions == 0 or max_redemptions < -1 or max_redemptions > 9_000_000_000_000_000_000:
            raise ValueError("可兌換次數只能是 -1 或正整數。")
        valid_condition_fields = {
            "fumao_coins",
            "crystals",
            "grace",
            "level",
            "redeem_users",
            "redeem_uses",
            "redeem_date",
        }
        if condition_field is None:
            if condition_operator is not None or condition_value is not None:
                raise ValueError("兌換條件資料不完整。")
        else:
            if condition_field not in valid_condition_fields or condition_value is None:
                raise ValueError("兌換條件欄位無效或資料不完整。")
            if condition_operator not in {"==", ">=", "<=", ">", "<"}:
                raise ValueError("兌換條件運算子無效。")
            if abs(int(condition_value)) > 9_000_000_000_000_000_000:
                raise ValueError("兌換條件數值超出允許範圍。")

        normalized_code = str(code).strip().upper()
        now_ms = int(time.time() * 1000)
        try:
            with self.lock, self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO redeem_codes(
                        code, currency, amount, max_redemptions,
                        condition_field, condition_operator, condition_value,
                        created_by, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        normalized_code,
                        currency,
                        amount,
                        max_redemptions,
                        condition_field,
                        condition_operator,
                        int(condition_value) if condition_value is not None else None,
                        str(created_by),
                        now_ms,
                    ),
                )
        except sqlite3.IntegrityError as error:
            raise ValueError("這個兌換碼已存在。") from error

    @staticmethod
    def _redeem_condition_matches(
        account: dict[str, Any],
        field: str,
        operator: str,
        expected: int,
    ) -> tuple[bool, int]:
        current = int(account.get(field, 0))
        expected = int(expected)
        matches = {
            "==": current == expected,
            ">=": current >= expected,
            "<=": current <= expected,
            ">": current > expected,
            "<": current < expected,
        }
        return bool(matches.get(operator, False)), current

    def redeem_code(
        self,
        code: str,
        user_id: str,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Atomically redeem a code and return a status/result dictionary."""
        normalized_code = str(code).strip().upper()
        current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        currency_columns = {
            "fumao_coins": "fumao_coins",
            "crystals": "crystals",
            "grace": "grace",
        }

        with self.lock, self._connect() as connection:
            row = connection.execute(
                """
                SELECT code, currency, amount, max_redemptions,
                       condition_field, condition_operator, condition_value,
                       disabled_at
                FROM redeem_codes
                WHERE code = ?
                """,
                (normalized_code,),
            ).fetchone()
            if row is None:
                return {"status": "not_found", "code": normalized_code}

            code_value = str(row[0])
            currency = str(row[1])
            amount = int(row[2])
            max_redemptions = int(row[3])
            condition_field = str(row[4]) if row[4] is not None else None
            condition_operator = str(row[5]) if row[5] is not None else None
            condition_value = int(row[6]) if row[6] is not None else None
            if row[7] is not None:
                return {"status": "disabled", "code": code_value}

            claim_row = connection.execute(
                """
                SELECT redeemed_count
                FROM redeem_code_claims
                WHERE code = ? AND user_id = ?
                """,
                (code_value, str(user_id)),
            ).fetchone()
            user_redeemed_count = int(claim_row[0]) if claim_row is not None else 0
            if max_redemptions != -1 and user_redeemed_count >= max_redemptions:
                return {
                    "status": "user_limit",
                    "code": code_value,
                    "max_redemptions": max_redemptions,
                    "user_redeemed_count": user_redeemed_count,
                }

            total_people, total_uses = connection.execute(
                """
                SELECT COUNT(*), COALESCE(SUM(redeemed_count), 0)
                FROM redeem_code_claims
                WHERE code = ?
                """,
                (code_value,),
            ).fetchone()
            total_people = int(total_people)
            total_uses = int(total_uses)

            account = self._select_economy_account(connection, str(user_id))
            condition_values = dict(account)
            condition_values.update(
                {
                    "redeem_users": total_people,
                    "redeem_uses": total_uses,
                    "redeem_date": int(datetime.now(TAIPEI).strftime("%Y%m%d")),
                }
            )
            if condition_field is not None and condition_operator is not None and condition_value is not None:
                matched, current_value = self._redeem_condition_matches(
                    condition_values,
                    condition_field,
                    condition_operator,
                    condition_value,
                )
                if not matched:
                    return {
                        "status": "condition_failed",
                        "code": code_value,
                        "condition_field": condition_field,
                        "condition_operator": condition_operator,
                        "condition_value": condition_value,
                        "current_value": current_value,
                    }

            column = currency_columns.get(currency)
            if column is None:
                return {"status": "invalid", "code": code_value}
            if int(account[currency]) > 9_223_372_036_854_775_807 - amount:
                return {"status": "balance_overflow", "code": code_value}

            if claim_row is None:
                connection.execute(
                    """
                    INSERT INTO redeem_code_claims(
                        code, user_id, redeemed_at, redeemed_count
                    ) VALUES (?, ?, ?, 1)
                    """,
                    (code_value, str(user_id), current_ms),
                )
            else:
                connection.execute(
                    """
                    UPDATE redeem_code_claims
                    SET redeemed_at = ?, redeemed_count = redeemed_count + 1
                    WHERE code = ? AND user_id = ?
                    """,
                    (current_ms, code_value, str(user_id)),
                )
            connection.execute(
                f"UPDATE economy_accounts SET {column} = {column} + ? WHERE user_id = ?",
                (amount, str(user_id)),
            )
            self._record_economy_currency_change(
                connection,
                str(user_id),
                currency,
                amount,
                f"兌換碼 {code_value}",
                current_ms,
            )
            account = self._select_economy_account(connection, str(user_id))
            return {
                "status": "redeemed",
                "code": code_value,
                "currency": currency,
                "amount": amount,
                "balance": int(account[currency]),
                "max_redemptions": max_redemptions,
                "user_redeemed_count": user_redeemed_count + 1,
                "total_people": total_people + (1 if claim_row is None else 0),
                "total_uses": total_uses + 1,
            }

    def list_redeem_codes(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                """
                SELECT code, currency, amount, max_redemptions,
                       condition_field, condition_operator, condition_value,
                       created_by, created_at, disabled_at,
                       (SELECT COALESCE(SUM(redeemed_count), 0)
                        FROM redeem_code_claims AS claims
                        WHERE claims.code = redeem_codes.code) AS total_uses,
                       (SELECT COUNT(*)
                        FROM redeem_code_claims AS claims
                        WHERE claims.code = redeem_codes.code) AS total_people
                FROM redeem_codes
                ORDER BY created_at DESC, code ASC
                LIMIT ?
                """,
                (max(1, min(int(limit), 200)),),
            ).fetchall()
        return [
            {
                "code": str(row[0]),
                "currency": str(row[1]),
                "amount": int(row[2]),
                "max_redemptions": int(row[3]),
                "condition_field": str(row[4]) if row[4] is not None else None,
                "condition_operator": str(row[5]) if row[5] is not None else None,
                "condition_value": int(row[6]) if row[6] is not None else None,
                "created_by": str(row[7]),
                "created_at": int(row[8]),
                "disabled_at": int(row[9]) if row[9] is not None else None,
                "total_uses": int(row[10]),
                "used_count": int(row[10]),
                "total_people": int(row[11]),
            }
            for row in rows
        ]

    def delete_redeem_code(self, code: str) -> bool:
        normalized_code = str(code).strip().upper()
        with self.lock, self._connect() as connection:
            exists = connection.execute(
                "SELECT 1 FROM redeem_codes WHERE code = ?",
                (normalized_code,),
            ).fetchone()
            if exists is None:
                return False
            connection.execute(
                "DELETE FROM redeem_code_claims WHERE code = ?",
                (normalized_code,),
            )
            connection.execute(
                "DELETE FROM redeem_codes WHERE code = ?",
                (normalized_code,),
            )
            return True

    def redeem_code_users(
        self,
        code: str,
        limit: int = 100,
    ) -> dict[str, Any]:
        normalized_code = str(code).strip().upper()
        with self.lock, self._connect() as connection:
            code_row = connection.execute(
                "SELECT code FROM redeem_codes WHERE code = ?",
                (normalized_code,),
            ).fetchone()
            if code_row is None:
                return {"exists": False, "code": normalized_code, "users": []}
            rows = connection.execute(
                """
                SELECT user_id, redeemed_count, redeemed_at
                FROM redeem_code_claims
                WHERE code = ?
                ORDER BY redeemed_at DESC, user_id ASC
                LIMIT ?
                """,
                (normalized_code, max(1, min(int(limit), 500))),
            ).fetchall()
        return {
            "exists": True,
            "code": normalized_code,
            "users": [
                {
                    "user_id": str(row[0]),
                    "redeemed_count": int(row[1]),
                    "redeemed_at": int(row[2]),
                }
                for row in rows
            ],
        }

    @staticmethod
    def _purge_economy_currency_logs(
        connection: sqlite3.Connection,
        now_ms: int,
    ) -> None:
        connection.execute(
            "DELETE FROM economy_currency_logs WHERE created_at < ?",
            (int(now_ms) - ECONOMY_LOG_RETENTION_MS,),
        )

    @staticmethod
    def _record_economy_currency_change(
        connection: sqlite3.Connection,
        user_id: str,
        currency: str,
        amount: int,
        source: str,
        created_at: int,
    ) -> None:
        if int(amount) == 0:
            return
        connection.execute(
            """
            INSERT INTO economy_currency_logs(
                user_id, currency, amount, source, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (str(user_id), currency, int(amount), source[:120], int(created_at)),
        )

    def economy_currency_logs(
        self,
        user_id: str,
        now_ms: int | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        with self.lock, self._connect() as connection:
            self._purge_economy_currency_logs(connection, current_ms)
            rows = connection.execute(
                """
                SELECT currency, amount, source, created_at
                FROM economy_currency_logs
                WHERE user_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (str(user_id), max(1, min(int(limit), 100))),
            ).fetchall()
            return [
                {
                    "currency": str(row[0]),
                    "amount": int(row[1]),
                    "source": str(row[2]),
                    "created_at": int(row[3]),
                }
                for row in rows
            ]

    def claim_quick_checkin(
        self,
        user_id: str,
        day: str,
        now_ms: int,
        daily_base_reward: int,
        daily_multiplier: float,
        hourly_base_reward: int,
        saved_hours: int,
        hourly_multiplier: float,
    ) -> dict[str, Any]:
        """Claim both automatic check-ins in one SQLite transaction."""
        user_id = str(user_id)
        now_ms = int(now_ms)
        with self.lock, self._connect() as connection:
            self._purge_economy_currency_logs(connection, now_ms)
            account = self._select_economy_account(connection, user_id)

            daily = dict(account)
            daily["base_reward"] = int(daily_base_reward)
            daily["multiplier"] = float(daily_multiplier)
            daily["random_multiplier"] = 1.0
            if account["last_daily_date"] == day:
                daily["claimed"] = False
                daily["reward"] = 0
            else:
                daily_reward = int(round(daily_base_reward * daily_multiplier))
                connection.execute(
                    """
                    UPDATE economy_accounts
                    SET fumao_coins = fumao_coins + ?, last_daily_date = ?
                    WHERE user_id = ?
                    """,
                    (daily_reward, day, user_id),
                )
                self._record_economy_currency_change(
                    connection,
                    user_id,
                    "fumao_coins",
                    daily_reward,
                    "每日簽到",
                    now_ms,
                )
                daily = self._select_economy_account(connection, user_id)
                daily["claimed"] = True
                daily["reward"] = daily_reward
                daily["base_reward"] = int(daily_base_reward)
                daily["random_multiplier"] = 1.0
                daily["multiplier"] = float(daily_multiplier)

            account = self._select_economy_account(connection, user_id)
            last_hourly_at = account["last_hourly_at"]
            hour_ms = 3_600_000
            current_hour_start = (now_ms // hour_ms) * hour_ms
            if last_hourly_at is None:
                accumulated_hours = 1
            else:
                last_hour_start = (int(last_hourly_at) // hour_ms) * hour_ms
                accumulated_hours = max(
                    0,
                    (current_hour_start - last_hour_start) // hour_ms,
                )

            hourly = dict(account)
            hourly["base_reward"] = int(hourly_base_reward)
            hourly["multiplier"] = float(hourly_multiplier)
            if accumulated_hours < 1:
                hourly["claimed"] = False
                hourly["reward"] = 0
                hourly["accumulated_hours"] = 0
                hourly["next_hourly_at"] = current_hour_start + hour_ms
            else:
                accumulated_hours = min(
                    accumulated_hours,
                    max(1, int(saved_hours)),
                )
                hourly_reward = int(
                    round(hourly_base_reward * accumulated_hours * hourly_multiplier)
                )
                connection.execute(
                    """
                    UPDATE economy_accounts
                    SET fumao_coins = fumao_coins + ?, last_hourly_at = ?
                    WHERE user_id = ?
                    """,
                    (hourly_reward, current_hour_start, user_id),
                )
                self._record_economy_currency_change(
                    connection,
                    user_id,
                    "fumao_coins",
                    hourly_reward,
                    "每小時簽到",
                    now_ms,
                )
                hourly = self._select_economy_account(connection, user_id)
                hourly["claimed"] = True
                hourly["reward"] = hourly_reward
                hourly["base_reward"] = int(hourly_base_reward)
                hourly["multiplier"] = float(hourly_multiplier)
                hourly["accumulated_hours"] = accumulated_hours

            return {
                "daily": daily,
                "hourly": hourly,
                "account": self._select_economy_account(connection, user_id),
            }

    def claim_daily(
        self,
        user_id: str,
        day: str,
        base_reward: int,
        multiplier: float,
        random_multiplier: float = 1.0,
    ) -> dict[str, Any]:
        with self.lock, self._connect() as connection:
            now_ms = int(time.time() * 1000)
            self._purge_economy_currency_logs(connection, now_ms)
            account = self._select_economy_account(connection, str(user_id))
            if account["last_daily_date"] == day:
                account["claimed"] = False
                account["reward"] = 0
                return account

            reward = int(round(base_reward * random_multiplier * multiplier))
            connection.execute(
                """
                UPDATE economy_accounts
                SET fumao_coins = fumao_coins + ?, last_daily_date = ?
                WHERE user_id = ?
                """,
                (reward, day, str(user_id)),
            )
            self._record_economy_currency_change(
                connection,
                str(user_id),
                "fumao_coins",
                reward,
                "每日簽到",
                now_ms,
            )
            account = self._select_economy_account(connection, str(user_id))
            account["claimed"] = True
            account["reward"] = reward
            account["base_reward"] = base_reward
            account["random_multiplier"] = random_multiplier
            account["multiplier"] = multiplier
            return account

    def claim_hourly(
        self,
        user_id: str,
        now_ms: int,
        base_reward: int,
        saved_hours: int,
        multiplier: float,
    ) -> dict[str, Any]:
        with self.lock, self._connect() as connection:
            now_ms = int(time.time() * 1000)
            self._purge_economy_currency_logs(connection, now_ms)
            account = self._select_economy_account(connection, str(user_id))
            last_hourly_at = account["last_hourly_at"]
            hour_ms = 3_600_000
            current_hour_start = (int(now_ms) // hour_ms) * hour_ms
            if last_hourly_at is None:
                accumulated_hours = 1
            else:
                last_hour_start = (int(last_hourly_at) // hour_ms) * hour_ms
                accumulated_hours = max(
                    0,
                    (current_hour_start - last_hour_start) // hour_ms,
                )

            if accumulated_hours < 1:
                account["claimed"] = False
                account["reward"] = 0
                account["accumulated_hours"] = 0
                account["next_hourly_at"] = current_hour_start + hour_ms
                return account

            accumulated_hours = min(accumulated_hours, max(1, int(saved_hours)))
            reward = int(round(base_reward * accumulated_hours * multiplier))
            connection.execute(
                """
                UPDATE economy_accounts
                SET fumao_coins = fumao_coins + ?, last_hourly_at = ?
                WHERE user_id = ?
                """,
                (reward, current_hour_start, str(user_id)),
            )
            self._record_economy_currency_change(
                connection,
                str(user_id),
                "fumao_coins",
                reward,
                "每小時簽到",
                now_ms,
            )
            account = self._select_economy_account(connection, str(user_id))
            account["claimed"] = True
            account["reward"] = reward
            account["base_reward"] = base_reward
            account["multiplier"] = multiplier
            account["accumulated_hours"] = accumulated_hours
            return account

    def upgrade_economy(
        self,
        user_id: str,
        target_level: int,
        coin_cost: int,
        crystal_cost: int,
    ) -> dict[str, Any]:
        with self.lock, self._connect() as connection:
            now_ms = int(time.time() * 1000)
            self._purge_economy_currency_logs(connection, now_ms)
            account = self._select_economy_account(connection, str(user_id))
            if account["level"] + 1 != int(target_level):
                account["upgraded"] = False
                account["upgrade_error"] = "level"
                return account
            if (
                account["fumao_coins"] < int(coin_cost)
                or account["crystals"] < int(crystal_cost)
            ):
                account["upgraded"] = False
                account["upgrade_error"] = "balance"
                return account

            connection.execute(
                """
                UPDATE economy_accounts
                SET fumao_coins = fumao_coins - ?,
                    crystals = crystals - ?,
                    level = ?
                WHERE user_id = ?
                """,
                (int(coin_cost), int(crystal_cost), int(target_level), str(user_id)),
            )
            self._record_economy_currency_change(
                connection,
                str(user_id),
                "fumao_coins",
                -int(coin_cost),
                "簽到等級升級",
                now_ms,
            )
            self._record_economy_currency_change(
                connection,
                str(user_id),
                "crystals",
                -int(crystal_cost),
                "簽到等級升級",
                now_ms,
            )
            account = self._select_economy_account(connection, str(user_id))
            account["upgraded"] = True
            return account

    def grant_economy_currency(
        self,
        user_id: str,
        currency: str,
        amount: int,
    ) -> dict[str, Any]:
        columns = {
            "fumao_coins": "fumao_coins",
            "crystals": "crystals",
            "grace": "grace",
        }
        column = columns.get(currency)
        if column is None:
            raise ValueError(f"未知的貨幣種類：{currency}")
        if int(amount) == 0:
            raise ValueError("數量不可為 0")

        with self.lock, self._connect() as connection:
            now_ms = int(time.time() * 1000)
            self._purge_economy_currency_logs(connection, now_ms)
            account = self._select_economy_account(connection, str(user_id))
            requested = int(amount)
            actual = requested
            if requested < 0:
                actual = -min(int(account[currency]), abs(requested))
            connection.execute(
                f"UPDATE economy_accounts SET {column} = {column} + ? WHERE user_id = ?",
                (actual, str(user_id)),
            )
            self._record_economy_currency_change(
                connection,
                str(user_id),
                currency,
                actual,
                "管理員發放" if actual > 0 else "管理員扣除",
                now_ms,
            )
            account = self._select_economy_account(connection, str(user_id))
            account["changed"] = actual
            return account

    def grant_economy_currency_all(
        self,
        currency: str,
        amount: int,
    ) -> int:
        """Grant a currency to every account already registered in the database."""
        columns = {
            "fumao_coins": "fumao_coins",
            "crystals": "crystals",
            "grace": "grace",
        }
        column = columns.get(currency)
        if column is None:
            raise ValueError(f"未知的貨幣種類：{currency}")
        if int(amount) == 0:
            raise ValueError("數量不可為 0")

        with self.lock, self._connect() as connection:
            now_ms = int(time.time() * 1000)
            self._purge_economy_currency_logs(connection, now_ms)
            users = [
                str(row[0])
                for row in connection.execute(
                    "SELECT user_id FROM economy_accounts"
                ).fetchall()
            ]
            changed = 0
            source = "管理員全體發放" if int(amount) > 0 else "管理員全體扣除"
            for user_id in users:
                account = self._select_economy_account(connection, user_id)
                requested = int(amount)
                actual = requested
                if requested < 0:
                    actual = -min(int(account[currency]), abs(requested))
                connection.execute(
                    f"UPDATE economy_accounts SET {column} = {column} + ? WHERE user_id = ?",
                    (actual, user_id),
                )
                self._record_economy_currency_change(
                    connection, user_id, currency, actual, source, now_ms
                )
                changed += 1
            return changed

    def create_bet(
        self,
        message_id: str,
        guild_id: str,
        channel_id: str,
        title: str,
        content: str,
        created_at: int,
        expires_at: int,
        started_at: int | None,
        options: list[tuple[str, float]],
    ) -> None:
        with self.lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO bets(
                    message_id, guild_id, channel_id, title, content,
                    created_at, expires_at, started_at, currency
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(message_id),
                    str(guild_id),
                    str(channel_id),
                    title,
                    content,
                    int(created_at),
                    int(expires_at),
                    int(started_at) if started_at is not None else None,
                    "multi",
                ),
            )
            connection.executemany(
                """
                INSERT INTO bet_options(bet_message_id, option_name, odds, sort_order)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (str(message_id), option_name, float(odds), index)
                    for index, (option_name, odds) in enumerate(options)
                ],
            )

    def create_interaction_card(
        self,
        message_id: str,
        kind: str,
        guild_id: str,
        target_id: str,
        *,
        actor_id: str | None = None,
        payload: dict[str, Any] | None = None,
        created_at: int | None = None,
        expires_at: int | None = None,
    ) -> None:
        """Persist the data needed by a long-lived interactive card.

        The Discord message ID is the stable key.  This lets the shared
        persistent handler resolve a card without recreating a View for it.
        """
        now_ms = int(time.time() * 1000) if created_at is None else int(created_at)
        with self.lock, self._connect() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO interaction_cards(
                    message_id, kind, guild_id, actor_id, target_id,
                    payload, created_at, expires_at, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    str(message_id),
                    str(kind),
                    str(guild_id),
                    str(actor_id) if actor_id is not None else None,
                    str(target_id),
                    json.dumps(payload or {}, ensure_ascii=False),
                    now_ms,
                    int(expires_at) if expires_at is not None else None,
                ),
            )

    def interaction_card(self, message_id: str) -> dict[str, Any] | None:
        with self.lock, self._connect() as connection:
            row = connection.execute(
                """
                SELECT message_id, kind, guild_id, actor_id, target_id,
                       payload, created_at, expires_at, resolved_at
                FROM interaction_cards
                WHERE message_id = ?
                """,
                (str(message_id),),
            ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(row[5])
        except (TypeError, json.JSONDecodeError):
            payload = {}
        return {
            "message_id": str(row[0]),
            "kind": str(row[1]),
            "guild_id": str(row[2]),
            "actor_id": str(row[3]) if row[3] is not None else None,
            "target_id": str(row[4]),
            "payload": payload if isinstance(payload, dict) else {},
            "created_at": int(row[6]),
            "expires_at": int(row[7]) if row[7] is not None else None,
            "resolved_at": int(row[8]) if row[8] is not None else None,
        }

    def resolve_interaction_card(self, message_id: str, resolved_at: int | None = None) -> bool:
        resolved_at = int(time.time() * 1000) if resolved_at is None else int(resolved_at)
        with self.lock, self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE interaction_cards
                SET resolved_at = ?
                WHERE message_id = ? AND resolved_at IS NULL
                """,
                (resolved_at, str(message_id)),
            )
            return cursor.rowcount == 1

    def bet_details(self, message_id: str) -> dict[str, Any] | None:
        with self.lock, self._connect() as connection:
            bet = connection.execute(
                """
                SELECT message_id, guild_id, channel_id, title, content,
                       created_at, expires_at, started_at, currency,
                       resolved_outcome, closed_at
                FROM bets WHERE message_id = ?
                """,
                (str(message_id),),
            ).fetchone()
            if bet is None:
                return None
            options = connection.execute(
                """
                SELECT option_name, odds
                FROM bet_options
                WHERE bet_message_id = ?
                ORDER BY sort_order
                """,
                (str(message_id),),
            ).fetchall()
            return {
                "message_id": str(bet[0]),
                "guild_id": str(bet[1]),
                "channel_id": str(bet[2]),
                "title": str(bet[3]),
                "content": str(bet[4]),
                "created_at": int(bet[5]),
                "expires_at": int(bet[6]),
                "started_at": int(bet[7]) if bet[7] is not None else None,
                "currency": str(bet[8]),
                "resolved_outcome": bet[9],
                "closed_at": int(bet[10]) if bet[10] is not None else None,
                "options": [(str(row[0]), float(row[1])) for row in options],
            }

    def latest_bet_message_id(self, channel_id: str) -> str | None:
        with self.lock, self._connect() as connection:
            bet = connection.execute(
                """
                SELECT message_id
                FROM bets
                WHERE channel_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1
                """,
                (str(channel_id),),
            ).fetchone()
            return str(bet[0]) if bet is not None else None

    def start_bet(self, message_id: str, now_ms: int) -> dict[str, Any]:
        with self.lock, self._connect() as connection:
            bet = connection.execute(
                """
                SELECT started_at, resolved_outcome, closed_at
                FROM bets WHERE message_id = ?
                """,
                (str(message_id),),
            ).fetchone()
            if bet is None:
                raise ValueError("找不到這個賭盤")
            if bet[1] is not None:
                raise ValueError("這個賭盤已經結算，無法開始下注")
            if bet[2] is not None:
                raise ValueError("這個賭盤已經停止下注，無法開始")
            if bet[0] is not None:
                raise ValueError("這個賭盤已經開始下注")
            connection.execute(
                "UPDATE bets SET started_at = ? WHERE message_id = ?",
                (int(now_ms), str(message_id)),
            )
            return {"started_at": int(now_ms)}

    def stop_bet(self, message_id: str, now_ms: int) -> dict[str, Any]:
        with self.lock, self._connect() as connection:
            bet = connection.execute(
                """
                SELECT resolved_outcome, closed_at
                FROM bets WHERE message_id = ?
                """,
                (str(message_id),),
            ).fetchone()
            if bet is None:
                raise ValueError("找不到這個賭盤")
            if bet[0] is None and bet[1] is None:
                connection.execute(
                    "UPDATE bets SET closed_at = ? WHERE message_id = ?",
                    (int(now_ms), str(message_id)),
                )
                connection.execute(
                    "DELETE FROM bet_prohibitions WHERE bet_message_id = ?",
                    (str(message_id),),
                )
            return {
                "resolved_outcome": bet[0],
                "closed_at": int(bet[1]) if bet[1] is not None else int(now_ms),
            }

    def place_bet(
        self,
        message_id: str,
        user_id: str,
        option_name: str,
        currency: str,
        amount: int,
        now_ms: int,
    ) -> dict[str, Any]:
        if int(amount) < 1:
            raise ValueError("下注數量必須大於 0")

        with self.lock, self._connect() as connection:
            self._purge_economy_currency_logs(connection, int(now_ms))
            bet = connection.execute(
                "SELECT expires_at, resolved_outcome, closed_at, started_at FROM bets WHERE message_id = ?",
                (str(message_id),),
            ).fetchone()
            if bet is None:
                raise ValueError("找不到這個賭盤")
            if bet[1] is not None:
                raise ValueError("這個賭盤已經結算")
            if bet[2] is not None:
                raise ValueError("這個賭盤已經停止下注")
            if bet[3] is None:
                raise ValueError("這個賭盤尚未開始下注")
            if int(now_ms) >= int(bet[0]):
                raise ValueError("這個賭盤已經截止下注")

            option = connection.execute(
                """
                SELECT odds FROM bet_options
                WHERE bet_message_id = ? AND option_name = ?
                """,
                (str(message_id), option_name),
            ).fetchone()
            if option is None:
                raise ValueError("找不到這個下注狀況")

            prohibited = connection.execute(
                """
                SELECT 1 FROM bet_prohibitions
                WHERE bet_message_id = ? AND user_id = ? AND option_name = ?
                """,
                (str(message_id), str(user_id), option_name),
            ).fetchone()
            if prohibited is not None:
                raise ValueError("你無法下注這個賭盤的指定選項")

            currency = str(currency)
            if currency != "fumao_coins":
                raise ValueError("賭盤只能使用芙帽幣下注")
            currency_column = "fumao_coins"
            account = self._select_economy_account(connection, str(user_id))
            if int(account[currency]) < int(amount):
                raise ValueError("下注貨幣餘額不足")
            connection.execute(
                f"UPDATE economy_accounts SET {currency_column} = {currency_column} - ? WHERE user_id = ?",
                (int(amount), str(user_id)),
            )
            self._record_economy_currency_change(
                connection,
                str(user_id),
                currency,
                -int(amount),
                f"下注：{option_name}",
                int(now_ms),
            )
            connection.execute(
                """
                INSERT INTO bet_entries(
                    bet_message_id, user_id, option_name, currency, amount, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(bet_message_id, user_id, option_name, currency)
                DO UPDATE SET amount = amount + excluded.amount
                """,
                (
                    str(message_id),
                    str(user_id),
                    option_name,
                    currency,
                    int(amount),
                    int(now_ms),
                ),
            )
            return {
                "amount": int(amount),
                "option_name": option_name,
                "odds": float(option[0]),
                "balance": int(account[currency]) - int(amount),
                "currency": currency,
            }

    def prohibit_bet_options(
        self,
        message_id: str,
        user_ids: list[str],
        option_names: list[str],
    ) -> int:
        unique_users = list(dict.fromkeys(str(user_id) for user_id in user_ids))
        unique_options = list(dict.fromkeys(option.strip() for option in option_names if option.strip()))
        if not unique_users or not unique_options:
            raise ValueError("至少需要一位使用者與一個賭盤選項")

        with self.lock, self._connect() as connection:
            bet = connection.execute(
                """
                SELECT message_id, resolved_outcome, closed_at, expires_at
                FROM bets WHERE message_id = ?
                """,
                (str(message_id),),
            ).fetchone()
            if bet is None:
                raise ValueError("找不到這個賭盤")
            if bet[1] is not None or bet[2] is not None:
                connection.execute(
                    "DELETE FROM bet_prohibitions WHERE bet_message_id = ?",
                    (str(message_id),),
                )
                raise ValueError("這個賭盤已經結束，無法新增下注限制")
            if int(time.time() * 1000) >= int(bet[3]):
                connection.execute(
                    "DELETE FROM bet_prohibitions WHERE bet_message_id = ?",
                    (str(message_id),),
                )
                raise ValueError("這個賭盤已經截止，無法新增下注限制")

            available_options = {
                str(row[0])
                for row in connection.execute(
                    "SELECT option_name FROM bet_options WHERE bet_message_id = ?",
                    (str(message_id),),
                ).fetchall()
            }
            invalid_options = [
                option for option in unique_options if option not in available_options
            ]
            if invalid_options:
                raise ValueError(
                    "找不到賭盤選項：" + "、".join(invalid_options)
                )

            before = connection.total_changes
            connection.executemany(
                """
                INSERT OR IGNORE INTO bet_prohibitions(
                    bet_message_id, user_id, option_name
                ) VALUES (?, ?, ?)
                """,
                [
                    (str(message_id), user_id, option_name)
                    for user_id in unique_users
                    for option_name in unique_options
                ],
            )
            return max(0, connection.total_changes - before)

    def resolve_bet(self, message_id: str, outcome: str, now_ms: int) -> dict[str, Any]:
        with self.lock, self._connect() as connection:
            self._purge_economy_currency_logs(connection, int(now_ms))
            bet = connection.execute(
                "SELECT resolved_outcome FROM bets WHERE message_id = ?",
                (str(message_id),),
            ).fetchone()
            if bet is None:
                raise ValueError("找不到這個賭盤")
            if bet[0] is not None:
                raise ValueError("這個賭盤已經結算")
            requested_outcomes = [
                item.strip()
                for item in outcome.split(",")
                if item.strip()
            ]
            if not requested_outcomes:
                raise ValueError("請提供至少一個結算狀況")
            if any(item.casefold() == "return" for item in requested_outcomes):
                if len(requested_outcomes) != 1:
                    raise ValueError("return 不能與其他結算狀況一起使用")
                normalized = "return"
                winning_odds: dict[str, float] = {}
            else:
                winning_odds = {}
                for requested in requested_outcomes:
                    if requested in winning_odds:
                        raise ValueError(f"結算狀況 `{requested}` 重複了")
                    option = connection.execute(
                        """
                        SELECT odds FROM bet_options
                        WHERE bet_message_id = ? AND option_name = ?
                        """,
                        (str(message_id), requested),
                    ).fetchone()
                    if option is None:
                        raise ValueError(f"找不到這個結算狀況：{requested}")
                    winning_odds[requested] = float(option[0])
                normalized = ",".join(requested_outcomes)

            entries = connection.execute(
                """
                SELECT user_id, option_name, currency, amount
                FROM bet_entries WHERE bet_message_id = ?
                """,
                (str(message_id),),
            ).fetchall()
            refunded = 0
            paid = 0
            winners = 0
            paid_by_currency: dict[str, int] = {}
            refunded_by_currency: dict[str, int] = {}
            for user_id, option_name, entry_currency, amount in entries:
                amount = int(amount)
                entry_currency = str(entry_currency)
                currency_columns = {
                    "fumao_coins": "fumao_coins",
                    "crystals": "crystals",
                    "grace": "grace",
                }
                currency_column = currency_columns.get(entry_currency)
                if currency_column is None:
                    raise ValueError("下注紀錄使用了未知的貨幣種類")
                if normalized.casefold() == "return":
                    payout = amount
                    refunded += payout
                    refunded_by_currency[entry_currency] = (
                        refunded_by_currency.get(entry_currency, 0) + payout
                    )
                elif str(option_name) in winning_odds:
                    payout = int(round(amount * winning_odds[str(option_name)]))
                    paid += payout
                    winners += 1
                    paid_by_currency[entry_currency] = (
                        paid_by_currency.get(entry_currency, 0) + payout
                    )
                else:
                    payout = 0
                if payout:
                    self._select_economy_account(connection, str(user_id))
                    connection.execute(
                        f"UPDATE economy_accounts SET {currency_column} = {currency_column} + ? WHERE user_id = ?",
                        (payout, str(user_id)),
                    )
                    source = (
                        "賭盤退款"
                        if normalized.casefold() == "return"
                        else f"賭盤結算：{'、'.join(requested_outcomes)}"
                    )
                    self._record_economy_currency_change(
                        connection,
                        str(user_id),
                        entry_currency,
                        payout,
                        source,
                        int(now_ms),
                    )
            connection.execute(
                "UPDATE bets SET resolved_outcome = ? WHERE message_id = ?",
                (normalized, str(message_id)),
            )
            connection.execute(
                "DELETE FROM bet_prohibitions WHERE bet_message_id = ?",
                (str(message_id),),
            )
            total_entries = sum(int(row[3]) for row in entries)
            return {
                "outcome": normalized,
                "entries": len(entries),
                "total_staked": total_entries,
                "refunded": refunded,
                "paid": paid,
                "winners": winners,
                "paid_by_currency": paid_by_currency,
                "refunded_by_currency": refunded_by_currency,
            }

    def change_economy_currency(
        self,
        user_id: str,
        currency: str,
        amount: int,
        source: str = "系統獲得",
    ) -> dict[str, Any]:
        """Apply a currency delta without allowing the wallet to go negative."""
        if currency != "fumao_coins":
            raise ValueError("目前只有芙帽幣支援增減操作")

        with self.lock, self._connect() as connection:
            now_ms = int(time.time() * 1000)
            self._purge_economy_currency_logs(connection, now_ms)
            account = self._select_economy_account(connection, str(user_id))
            requested = int(amount)
            actual = requested
            if requested < 0:
                actual = -min(account["fumao_coins"], abs(requested))
            connection.execute(
                "UPDATE economy_accounts SET fumao_coins = fumao_coins + ? WHERE user_id = ?",
                (actual, str(user_id)),
            )
            self._record_economy_currency_change(
                connection,
                str(user_id),
                currency,
                actual,
                source,
                now_ms,
            )
            account = self._select_economy_account(connection, str(user_id))
            account["changed"] = actual
            return account

    def play_high_low_game(
        self,
        user_id: str,
        wager: int,
        player_total: int,
        dealer_total: int,
    ) -> dict[str, Any]:
        """Settle one dice game atomically using FumaoCoin.

        A win pays 2x the wager including the returned stake.  A tie returns
        the stake, and a loss keeps the wager with the house.
        """
        wager = int(wager)
        player_total = int(player_total)
        dealer_total = int(dealer_total)
        if wager < 1:
            raise ValueError("下注金額必須大於 0")
        if wager > 4_000_000_000_000_000_000:
            raise ValueError("單次下注不可超過 4,000,000,000,000,000,000 芙帽幣")
        if not 2 <= player_total <= 12 or not 2 <= dealer_total <= 12:
            raise ValueError("骰子總點數必須介於 2 到 12 之間")

        if player_total > dealer_total:
            outcome = "win"
            payout = wager * 2
            net_change = wager
            payout_source = "比大小獎金（含本金）"
        elif player_total < dealer_total:
            outcome = "loss"
            payout = 0
            net_change = -wager
            payout_source = ""
        else:
            outcome = "tie"
            payout = wager
            net_change = 0
            payout_source = "比大小平手退還"

        with self.lock, self._connect() as connection:
            now_ms = int(time.time() * 1000)
            self._purge_economy_currency_logs(connection, now_ms)
            account = self._select_economy_account(connection, str(user_id))
            balance = int(account["fumao_coins"])
            if balance < wager:
                account["accepted"] = False
                account["required"] = wager
                return account

            connection.execute(
                """
                UPDATE economy_accounts
                SET fumao_coins = fumao_coins + ?
                WHERE user_id = ?
                """,
                (net_change, str(user_id)),
            )
            self._record_economy_currency_change(
                connection,
                str(user_id),
                "fumao_coins",
                -wager,
                "比大小下注",
                now_ms,
            )
            if payout:
                self._record_economy_currency_change(
                    connection,
                    str(user_id),
                    "fumao_coins",
                    payout,
                    payout_source,
                    now_ms,
                )

            account = self._select_economy_account(connection, str(user_id))
            account.update(
                {
                    "accepted": True,
                    "outcome": outcome,
                    "wager": wager,
                    "payout": payout,
                    "net_change": net_change,
                    "player_total": player_total,
                    "dealer_total": dealer_total,
                }
            )
            return account

    def play_crystal_trial(
        self,
        user_id: str,
        wager: int,
        roll: int,
    ) -> dict[str, Any]:
        """Consume FumaoCoin for a risky chance to obtain crystals.

        ``roll`` is an integer in [0, 99].  The caller supplies it so the
        random result can be shown alongside the response while the wallet
        mutation remains atomic in this method.
        """
        wager = int(wager)
        roll = int(roll)
        if wager < 100_000:
            raise ValueError("水晶試煉最低需要投入 100,000 芙帽幣")
        if not 0 <= roll <= 99:
            raise ValueError("水晶試煉的隨機結果無效")

        if roll < 65:
            outcome = "failure"
            crystals_reward = 0
        elif roll < 90:
            outcome = "success"
            crystals_reward = max(1, wager // 100_000)
        elif roll < 98:
            outcome = "great_success"
            crystals_reward = max(3, wager // 50_000)
        else:
            outcome = "miracle"
            crystals_reward = max(10, wager // 10_000)

        with self.lock, self._connect() as connection:
            now_ms = int(time.time() * 1000)
            self._purge_economy_currency_logs(connection, now_ms)
            account = self._select_economy_account(connection, str(user_id))
            balance = int(account["fumao_coins"])
            if balance < wager:
                account["accepted"] = False
                account["required"] = wager
                return account

            if int(account["crystals"]) > SQLITE_INTEGER_MAX - crystals_reward:
                raise ValueError("水晶餘額已達系統可儲存的數值上限")

            connection.execute(
                """
                UPDATE economy_accounts
                SET fumao_coins = fumao_coins - ?,
                    crystals = crystals + ?
                WHERE user_id = ?
                """,
                (wager, crystals_reward, str(user_id)),
            )
            self._record_economy_currency_change(
                connection,
                str(user_id),
                "fumao_coins",
                -wager,
                "水晶試煉投入",
                now_ms,
            )
            if crystals_reward:
                self._record_economy_currency_change(
                    connection,
                    str(user_id),
                    "crystals",
                    crystals_reward,
                    "水晶試煉獎勵",
                    now_ms,
                )

            account = self._select_economy_account(connection, str(user_id))
            account.update(
                {
                    "accepted": True,
                    "outcome": outcome,
                    "wager": wager,
                    "roll": roll,
                    "crystals_reward": crystals_reward,
                }
            )
            return account

    def transfer_fumao_coins(
        self,
        sender_id: str,
        recipient_id: str,
        amount: int,
        fee_rate: float = 0.05,
    ) -> dict[str, Any]:
        """Transfer FumaoCoin atomically; the fee is taken from the transfer amount."""
        amount = int(amount)
        if amount < 1:
            raise ValueError("轉帳金額必須大於 0")
        fee = int(amount * float(fee_rate))
        received = amount - fee
        if received < 1:
            raise ValueError("轉帳金額扣除手續費後必須至少剩下 1 芙帽幣")
        total = amount

        with self.lock, self._connect() as connection:
            now_ms = int(time.time() * 1000)
            self._purge_economy_currency_logs(connection, now_ms)
            if str(sender_id) == str(recipient_id):
                raise ValueError("不能轉帳給自己")
            sender = self._select_economy_account(connection, str(sender_id))
            if int(sender["fumao_coins"]) < total:
                raise ValueError(
                    f"芙帽幣不足，需要 {total:,} 芙帽幣（含 {fee:,} 手續費）。"
                )
            self._select_economy_account(connection, str(recipient_id))
            connection.execute(
                "UPDATE economy_accounts SET fumao_coins = fumao_coins - ? WHERE user_id = ?",
                (total, str(sender_id)),
            )
            connection.execute(
                "UPDATE economy_accounts SET fumao_coins = fumao_coins + ? WHERE user_id = ?",
                (received, str(recipient_id)),
            )
            self._record_economy_currency_change(
                connection, str(sender_id), "fumao_coins", -total,
                f"轉帳給 {recipient_id}（手續費 {fee}）", now_ms,
            )
            self._record_economy_currency_change(
                connection, str(recipient_id), "fumao_coins", received,
                f"收到 {sender_id} 的轉帳", now_ms,
            )
            return {
                "amount": amount,
                "fee": fee,
                "received": received,
                "total": total,
                "sender_balance": int(sender["fumao_coins"]) - total,
                "recipient_balance": int(
                    self._select_economy_account(connection, str(recipient_id))["fumao_coins"]
                ),
            }

    def add_master(self, guild_id: str, actor_id: str, master_id: str) -> bool:
        """Record one accepted master relationship.

        Returns False when the same relationship already exists.
        """
        with self.lock, self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO master_relationships(
                    guild_id, actor_id, master_id, created_at
                )
                VALUES (?, ?, ?, ?)
                """,
                (guild_id, actor_id, master_id, int(time.time() * 1000)),
            )
            return cursor.rowcount > 0

    def has_master_relationship(self, guild_id: str, actor_id: str, master_id: str) -> bool:
        with self.lock, self._connect() as connection:
            row = connection.execute(
                """
                SELECT 1
                FROM master_relationships
                WHERE guild_id = ? AND actor_id = ? AND master_id = ?
                """,
                (guild_id, actor_id, master_id),
            ).fetchone()
            return row is not None

    def remove_master(self, guild_id: str, actor_id: str, master_id: str) -> bool:
        with self.lock, self._connect() as connection:
            cursor = connection.execute(
                """
                DELETE FROM master_relationships
                WHERE guild_id = ? AND actor_id = ? AND master_id = ?
                """,
                (guild_id, actor_id, master_id),
            )
            return cursor.rowcount > 0

    def list_masters(self, guild_id: str, actor_id: str) -> list[str]:
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                """
                SELECT master_id
                FROM master_relationships
                WHERE guild_id = ? AND actor_id = ?
                ORDER BY created_at ASC, master_id ASC
                """,
                (guild_id, actor_id),
            ).fetchall()
            return [str(row[0]) for row in rows]

    def list_slaves(self, guild_id: str, master_id: str) -> list[str]:
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                """
                SELECT actor_id
                FROM master_relationships
                WHERE guild_id = ? AND master_id = ?
                ORDER BY created_at ASC, actor_id ASC
                """,
                (guild_id, master_id),
            ).fetchall()
            return [str(row[0]) for row in rows]


    def grant_prefix_command(self, user_id: str, command: str) -> bool:
        with self.lock, self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO prefix_command_permissions(user_id, command, granted_at)
                VALUES (?, ?, ?)
                """,
                (str(user_id), command.lower(), int(time.time() * 1000)),
            )
            return cursor.rowcount > 0

    def set_forced_nickname(self, guild_id: str, user_id: str, nickname: str) -> None:
        nickname = str(nickname).strip()
        if not 1 <= len(nickname) <= 32:
            raise ValueError("伺服器暱稱必須介於 1 到 32 個字元")
        with self.lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO forced_nicknames(guild_id, user_id, nickname, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(guild_id, user_id) DO UPDATE SET
                    nickname = excluded.nickname,
                    updated_at = excluded.updated_at
                """,
                (
                    str(guild_id),
                    str(user_id),
                    nickname,
                    int(time.time() * 1000),
                ),
            )

    def forced_nickname(self, guild_id: str, user_id: str) -> str | None:
        with self.lock, self._connect() as connection:
            row = connection.execute(
                """
                SELECT nickname
                FROM forced_nicknames
                WHERE guild_id = ? AND user_id = ?
                """,
                (str(guild_id), str(user_id)),
            ).fetchone()
        return str(row[0]) if row else None

    def clear_forced_nickname(self, guild_id: str, user_id: str) -> bool:
        with self.lock, self._connect() as connection:
            cursor = connection.execute(
                """
                DELETE FROM forced_nicknames
                WHERE guild_id = ? AND user_id = ?
                """,
                (str(guild_id), str(user_id)),
            )
            return cursor.rowcount > 0

    def create_scheduled_mutes(
        self,
        guild_id: str,
        user_ids: tuple[str, ...] | list[str],
        start_at: int,
        end_at: int,
        created_by: str,
    ) -> list[int]:
        if end_at <= start_at:
            raise ValueError("禁言結束時間必須晚於開始時間")
        created_at = int(time.time() * 1000)
        mute_ids: list[int] = []
        with self.lock, self._connect() as connection:
            for user_id in dict.fromkeys(str(item) for item in user_ids):
                cursor = connection.execute(
                    """
                    INSERT INTO scheduled_mutes(
                        guild_id, user_id, start_at, end_at, created_by, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(guild_id),
                        user_id,
                        int(start_at),
                        int(end_at),
                        str(created_by),
                        created_at,
                    ),
                )
                mute_ids.append(int(cursor.lastrowid))
        return mute_ids

    def list_due_scheduled_mutes(self, now: int) -> list[dict[str, Any]]:
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, guild_id, user_id, start_at, end_at, created_by
                FROM scheduled_mutes
                WHERE completed_at IS NULL
                  AND start_at <= ?
                  AND end_at > ?
                ORDER BY start_at ASC, id ASC
                """,
                (int(now), int(now)),
            ).fetchall()
        return [
            {
                "id": int(row[0]),
                "guild_id": str(row[1]),
                "user_id": str(row[2]),
                "start_at": int(row[3]),
                "end_at": int(row[4]),
                "created_by": str(row[5]),
            }
            for row in rows
        ]

    def mark_scheduled_mute_applied(self, mute_id: int, applied_at: int) -> None:
        with self.lock, self._connect() as connection:
            connection.execute(
                """
                UPDATE scheduled_mutes
                SET applied_at = COALESCE(applied_at, ?)
                WHERE id = ? AND completed_at IS NULL
                """,
                (int(applied_at), int(mute_id)),
            )

    def complete_expired_scheduled_mutes(self, now: int) -> int:
        with self.lock, self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE scheduled_mutes
                SET completed_at = ?
                WHERE completed_at IS NULL AND end_at <= ?
                """,
                (int(now), int(now)),
            )
            return cursor.rowcount

    def record_entertainment_draw(
        self,
        guild_id: str,
        channel_id: str,
        registration_message_id: str,
        created_by: str,
        participant_data: list[dict[str, str]],
        hunter_id: str | None,
        survivor_ids: list[str],
        status: str,
        created_at: int,
    ) -> int:
        if status not in {"completed", "no_valid_match"}:
            raise ValueError("無效的娛樂抽籤結果狀態")
        with self.lock, self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO entertainment_draw_logs(
                    guild_id, channel_id, registration_message_id, created_by,
                    participant_data, hunter_id, survivor_ids, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(guild_id),
                    str(channel_id),
                    str(registration_message_id),
                    str(created_by),
                    json.dumps(participant_data, ensure_ascii=False, separators=(",", ":")),
                    str(hunter_id) if hunter_id is not None else None,
                    json.dumps([str(user_id) for user_id in survivor_ids]),
                    status,
                    int(created_at),
                ),
            )
            return int(cursor.lastrowid)

    def recent_entertainment_draws(
        self,
        guild_id: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, channel_id, registration_message_id, created_by,
                       participant_data, hunter_id, survivor_ids, status, created_at
                FROM entertainment_draw_logs
                WHERE guild_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (str(guild_id), max(1, min(int(limit), 50))),
            ).fetchall()

        result: list[dict[str, Any]] = []
        for row in rows:
            try:
                participant_data = json.loads(row[4])
            except (TypeError, json.JSONDecodeError):
                participant_data = []
            try:
                survivor_ids = json.loads(row[6])
            except (TypeError, json.JSONDecodeError):
                survivor_ids = []
            result.append(
                {
                    "id": int(row[0]),
                    "channel_id": str(row[1]),
                    "registration_message_id": str(row[2]),
                    "created_by": str(row[3]),
                    "participant_data": participant_data,
                    "hunter_id": str(row[5]) if row[5] is not None else None,
                    "survivor_ids": [str(user_id) for user_id in survivor_ids],
                    "status": str(row[7]),
                    "created_at": int(row[8]),
                }
            )
        return result

    def revoke_prefix_command(self, user_id: str, command: str) -> bool:
        with self.lock, self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM prefix_command_permissions WHERE user_id = ? AND command = ?",
                (str(user_id), command.lower()),
            )
            return cursor.rowcount > 0

    def clear_prefix_commands(self, user_id: str) -> None:
        with self.lock, self._connect() as connection:
            connection.execute(
                "DELETE FROM prefix_command_permissions WHERE user_id = ?",
                (str(user_id),),
            )

    def has_prefix_command(self, user_id: str, command: str) -> bool:
        with self.lock, self._connect() as connection:
            row = connection.execute(
                """
                SELECT 1
                FROM prefix_command_permissions
                WHERE user_id = ? AND command = ?
                """,
                (str(user_id), command.lower()),
            ).fetchone()
            return row is not None

    def list_prefix_commands(self, user_id: str) -> list[str]:
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                """
                SELECT command
                FROM prefix_command_permissions
                WHERE user_id = ?
                ORDER BY command ASC
                """,
                (str(user_id),),
            ).fetchall()
            return [str(row[0]) for row in rows]

    def record_deleted_message(
        self,
        message_id: str,
        guild_id: str,
        channel_id: str,
        author_id: str,
        author_name: str,
        content: str,
        attachments: list[str],
        created_at: int,
    ) -> None:
        with self.lock, self._connect() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO deleted_messages(
                    message_id, guild_id, channel_id, author_id, author_name,
                    content, attachments, created_at, deleted_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(message_id),
                    str(guild_id),
                    str(channel_id),
                    str(author_id),
                    str(author_name),
                    content,
                    json.dumps(attachments, ensure_ascii=False),
                    int(created_at),
                    int(time.time() * 1000),
                ),
            )
            connection.execute(
                """
                DELETE FROM deleted_messages
                WHERE message_id NOT IN (
                    SELECT message_id
                    FROM deleted_messages
                    ORDER BY deleted_at DESC, rowid DESC
                    LIMIT 500
                )
                """
            )

    def latest_deleted_messages(self, channel_id: str, limit: int = 1) -> list[dict[str, Any]]:
        with self.lock, self._connect() as connection:
            rows = connection.execute(
                """
                SELECT author_id, author_name, content, attachments, created_at, deleted_at
                FROM deleted_messages
                WHERE channel_id = ?
                ORDER BY deleted_at DESC, rowid DESC
                LIMIT ?
                """,
                (str(channel_id), max(1, min(int(limit), 10))),
            ).fetchall()

            result = []
            for row in rows:
                try:
                    attachments = json.loads(row[3])
                except (TypeError, json.JSONDecodeError):
                    attachments = []
                if not isinstance(attachments, list):
                    attachments = []

                result.append(
                    {
                        "author_id": str(row[0]),
                        "author_name": str(row[1]),
                        "content": str(row[2]),
                        "attachments": [str(item) for item in attachments],
                        "created_at": int(row[4]),
                        "deleted_at": int(row[5]),
                    }
                )
            return result

    def execute_sql(self, statement: str) -> dict[str, Any]:
        """Execute one administrator-approved SQL statement."""
        with self.lock, self._connect() as connection:
            cursor = connection.execute(statement)
            if cursor.description:
                columns = [str(column[0]) for column in cursor.description]
                rows = cursor.fetchmany(50)
                return {
                    "type": "rows",
                    "columns": columns,
                    "rows": [tuple(row) for row in rows],
                    "has_more": cursor.fetchone() is not None,
                }
            return {
                "type": "affected",
                "rowcount": cursor.rowcount,
                "lastrowid": cursor.lastrowid,
            }
