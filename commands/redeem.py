"""Redeem-code parsing and validation helpers."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any


MAX_REDEEM_AMOUNT = 9_000_000_000_000_000_000
MAX_REDEEM_COUNT = 9_000_000_000_000_000_000
CODE_PATTERN = re.compile(r"^[A-Z0-9_-]{3,64}$")
CODE_ARGUMENT_PATTERN = re.compile(
    r"^(?P<code>\S+)\s+(?P<currency>\S+)\s+(?P<amount>[+-]?\d+)"
    r"(?:\s+```(?P<condition>.*?)```)?"
    r"(?:\s+(?P<max_redemptions>-?\d+))?\s*$",
    re.DOTALL,
)
CONDITION_PATTERN = re.compile(
    r"^(?P<field>[a-zA-Z_一-龥]+)\s*(?P<operator>==|=|>=|<=|>|<)\s*"
    r"(?P<value>\S+)$"
)
DATE_VALUE_PATTERN = re.compile(r"^(?P<year>\d{4})-(?P<month>\d{1,2})-(?P<day>\d{1,2})$")
TIMES_PATTERN = re.compile(
    r"(?:^|\s)(?:times|count|limit|per_user|peruser|每人次數|單人次數)"
    r"\s*=\s*(?P<value>-?\d+)(?=\s|$)",
    re.IGNORECASE,
)

CURRENCY_ALIASES = {
    "coin": "fumao_coins",
    "coins": "fumao_coins",
    "fumao": "fumao_coins",
    "fumaocoin": "fumao_coins",
    "fumao_coin": "fumao_coins",
    "fumao_coins": "fumao_coins",
    "芙帽幣": "fumao_coins",
    "crystal": "crystals",
    "crystals": "crystals",
    "水晶": "crystals",
    "grace": "grace",
    "神恩": "grace",
}
CONDITION_FIELDS = {
    "coin": "fumao_coins",
    "coins": "fumao_coins",
    "fumao": "fumao_coins",
    "fumaocoin": "fumao_coins",
    "fumao_coin": "fumao_coins",
    "fumao_coins": "fumao_coins",
    "芙帽幣": "fumao_coins",
    "crystal": "crystals",
    "crystals": "crystals",
    "水晶": "crystals",
    "grace": "grace",
    "神恩": "grace",
    "level": "level",
    "lv": "level",
    "等級": "level",
    "users": "redeem_users",
    "user": "redeem_users",
    "people": "redeem_users",
    "user_count": "redeem_users",
    "人數": "redeem_users",
    "總人數": "redeem_users",
    "uses": "redeem_uses",
    "use": "redeem_uses",
    "redemptions": "redeem_uses",
    "redeemed": "redeem_uses",
    "redeem_count": "redeem_uses",
    "total_uses": "redeem_uses",
    "兌換次數": "redeem_uses",
    "總兌換次數": "redeem_uses",
    "date": "redeem_date",
    "day": "redeem_date",
    "日期": "redeem_date",
    "限定日期": "redeem_date",
}
CONDITION_LABELS = {
    "fumao_coins": "coin",
    "crystals": "crystal",
    "grace": "grace",
    "level": "level",
    "redeem_users": "users",
    "redeem_uses": "uses",
    "redeem_date": "date",
}
CURRENCY_LABELS = {
    "fumao_coins": "芙帽幣",
    "crystals": "水晶",
    "grace": "神恩",
}


@dataclass(frozen=True)
class RedeemCondition:
    field: str
    operator: str
    value: int

    @property
    def text(self) -> str:
        if self.field == "redeem_date":
            raw_date = f"{self.value:08d}"
            value_text = (
                f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}"
            )
        else:
            value_text = str(self.value)
        return f"{CONDITION_LABELS.get(self.field, self.field)}{self.operator}{value_text}"


@dataclass(frozen=True)
class RedeemCodeDefinition:
    code: str
    currency: str
    amount: int
    condition: RedeemCondition | None
    max_redemptions: int = 1


def parse_code_add_arguments(arguments: str) -> RedeemCodeDefinition:
    match = CODE_ARGUMENT_PATTERN.fullmatch(arguments.strip())
    if match is None:
        raise ValueError(
            "用法：&code create CODE 幣別 數量 ```條件（可含 times=每人次數）```，例如 "
            "`&code create WELCOME100 coin 100 ```coin<100000 times=3````。"
        )

    code = match.group("code").upper()
    if CODE_PATTERN.fullmatch(code) is None:
        raise ValueError("CODE 只能使用 3 到 64 個英文字母、數字、底線或連字號。")

    currency = CURRENCY_ALIASES.get(match.group("currency").casefold())
    if currency is None:
        raise ValueError("幣別只能是 coin、crystal 或 grace。")

    amount = int(match.group("amount"))
    if amount < 1 or amount > MAX_REDEEM_AMOUNT:
        raise ValueError(f"發放數量必須介於 1 到 {MAX_REDEEM_AMOUNT:,}。")

    condition, max_redemptions = parse_condition_block(
        match.group("condition"),
        match.group("max_redemptions"),
    )
    return RedeemCodeDefinition(code, currency, amount, condition, max_redemptions)


def parse_redeem_code(arguments: str) -> str:
    code = arguments.strip().upper()
    if CODE_PATTERN.fullmatch(code) is None:
        raise ValueError("兌換格式：/兌換 code，code 必須是 3 到 64 個英文字母、數字、底線或連字號。")
    return code


def parse_condition(value: str) -> RedeemCondition:
    normalized = "".join(value.strip().split())
    match = CONDITION_PATTERN.fullmatch(normalized)
    if match is None:
        raise ValueError(
            "條件格式錯誤，請使用例如 `coin<100000`、`crystal>=10`、"
            "`level>=5` 或 `users<100`。"
        )
    field = CONDITION_FIELDS.get(match.group("field").casefold())
    if field is None:
        raise ValueError(
            "條件欄位只能是 coin、crystal、grace、level、users、uses 或 date。"
        )
    raw_value = match.group("value")
    if field == "redeem_date":
        date_match = DATE_VALUE_PATTERN.fullmatch(raw_value)
        if date_match is None:
            raise ValueError("日期條件請使用 `date<=2026-12-31` 這種 YYYY-MM-DD 格式。")
        try:
            parsed_date = datetime(
                int(date_match.group("year")),
                int(date_match.group("month")),
                int(date_match.group("day")),
            )
        except ValueError as error:
            raise ValueError("日期條件不是有效日期，請使用 YYYY-MM-DD 格式。") from error
        value = int(parsed_date.strftime("%Y%m%d"))
    else:
        if re.fullmatch(r"-?\d+", raw_value) is None:
            raise ValueError("數值條件必須使用整數；日期請使用 `date<=YYYY-MM-DD`。")
        value = int(raw_value)
        if abs(value) > MAX_REDEEM_AMOUNT:
            raise ValueError("條件數值超出允許範圍。")
    operator = match.group("operator")
    if operator == "=":
        operator = "=="
    return RedeemCondition(field, operator, value)


def parse_condition_block(
    raw_condition: str | None,
    legacy_max_redemptions: str | None = None,
) -> tuple[RedeemCondition | None, int]:
    """Parse an optional account condition and per-user ``times=`` value."""
    condition_text = raw_condition.strip() if raw_condition is not None else ""
    times_matches = list(TIMES_PATTERN.finditer(condition_text)) if condition_text else []
    if len(times_matches) > 1:
        raise ValueError("每個條件區塊只能設定一個 `times=數字`。")
    if times_matches:
        times_match = times_matches[0]
        max_redemptions = int(times_match.group("value"))
        condition_text = (
            condition_text[: times_match.start()]
            + condition_text[times_match.end() :]
        ).strip()
        if legacy_max_redemptions is not None:
            raise ValueError("每人次數請放在條件區塊最後的 `times=數字`，不要重複設定。")
    elif legacy_max_redemptions is not None:
        max_redemptions = int(legacy_max_redemptions)
    else:
        max_redemptions = 1

    if max_redemptions == 0 or max_redemptions < -1 or max_redemptions > MAX_REDEEM_COUNT:
        raise ValueError(
            f"每人次數只能是 -1（不限次數）或 1 到 {MAX_REDEEM_COUNT:,}。"
        )
    condition = parse_condition(condition_text) if condition_text else None
    return condition, max_redemptions


def currency_label(currency: str) -> str:
    return CURRENCY_LABELS.get(currency, currency)


def _condition_text(result: dict[str, Any]) -> str:
    field_labels = {
        "fumao_coins": "coin",
        "crystals": "crystal",
        "grace": "grace",
        "level": "level",
        "redeem_users": "users",
        "redeem_uses": "uses",
        "redeem_date": "date",
    }
    field = result.get("condition_field")
    operator = result.get("condition_operator")
    value = result.get("condition_value")
    if field is None or operator is None or value is None:
        return "未知條件"
    numeric_value = int(value)
    if field == "redeem_date":
        raw_date = f"{numeric_value:08d}"
        value_text = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}"
    else:
        value_text = f"{numeric_value}"
    return f"{field_labels.get(str(field), field)}{operator}{value_text}"


def _condition_value_text(field: str | None, value: Any) -> str:
    numeric_value = int(value)
    if field == "redeem_date":
        raw_date = f"{numeric_value:08d}"
        return f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}"
    return f"{numeric_value:,}"


def redeem_result_text(result: dict[str, Any]) -> str:
    status = result.get("status")
    if status == "redeemed":
        currency = currency_label(str(result["currency"]))
        return (
            f"✅ 兌換成功！獲得 **{int(result['amount']):,}** {currency}\n"
            f"目前餘額：**{int(result['balance']):,}** {currency}"
        )
    if status == "user_limit":
        return (
            "你已達到這個兌換碼的個人使用次數上限："
            f"{int(result['max_redemptions']):,} 次。"
        )
    if status == "not_found":
        return "找不到這個兌換碼。"
    if status == "disabled":
        return "這個兌換碼已停用。"
    if status == "exhausted":
        return "這個兌換碼的可兌換次數已用完。"
    if status == "condition_failed":
        return (
            f"不符合兌換條件：`{_condition_text(result)}`"
            f"（你目前的數值是 {_condition_value_text(result.get('condition_field'), result['current_value'])}）。"
        )
    if status == "balance_overflow":
        return "兌換失敗：你的帳戶餘額已達上限，無法再發放。"
    return "兌換碼資料無效，請通知管理員。"


def register_redeem(
    tree: Any,
    discord_module: Any,
    app_commands: Any,
    context: Any,
) -> None:
    """Register the /兌換 slash command."""

    @tree.command(name="兌換", description="使用兌換碼領取貨幣")
    @app_commands.guild_only()
    @app_commands.describe(code="要使用的兌換碼")
    async def redeem(interaction: Any, code: str) -> None:
        try:
            normalized_code = parse_redeem_code(code)
        except ValueError as error:
            await interaction.response.send_message(str(error))
            return

        result = await asyncio.to_thread(
            context.store.redeem_code,
            normalized_code,
            str(interaction.user.id),
        )
        await interaction.response.send_message(
            redeem_result_text(result),
        )
