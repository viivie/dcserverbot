"""Redeem-code parsing and validation helpers."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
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
    r"(?P<value>-?\d+)$"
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
        return f"{self.field}{self.operator}{self.value}"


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
            "用法：&code-add CODE 幣別 數量 [```條件```] [可兌換次數]，例如 "
            "`&code-add WELCOME100 coin 100 ```coin<100000``` 5`。"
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

    raw_condition = match.group("condition")
    condition = parse_condition(raw_condition) if raw_condition is not None else None
    raw_max_redemptions = match.group("max_redemptions")
    max_redemptions = 1 if raw_max_redemptions is None else int(raw_max_redemptions)
    if max_redemptions == 0 or max_redemptions < -1 or max_redemptions > MAX_REDEEM_COUNT:
        raise ValueError(
            f"可兌換次數只能是 -1（不限次數）或 1 到 {MAX_REDEEM_COUNT:,}。"
        )
    return RedeemCodeDefinition(code, currency, amount, condition, max_redemptions)


def parse_redeem_code(arguments: str) -> str:
    code = arguments.strip().upper()
    if CODE_PATTERN.fullmatch(code) is None:
        raise ValueError("兌換格式：&redeem CODE，CODE 必須是 3 到 64 個英文字母、數字、底線或連字號。")
    return code


def parse_condition(value: str) -> RedeemCondition:
    normalized = "".join(value.strip().split())
    match = CONDITION_PATTERN.fullmatch(normalized)
    if match is None:
        raise ValueError(
            "條件格式錯誤，請使用例如 `coin<100000`、`crystal>=10` 或 `level>=5`。"
        )
    field = CONDITION_FIELDS.get(match.group("field").casefold())
    if field is None:
        raise ValueError("條件欄位只能是 coin、crystal、grace 或 level。")
    value = int(match.group("value"))
    if abs(value) > MAX_REDEEM_AMOUNT:
        raise ValueError("條件數值超出允許範圍。")
    operator = match.group("operator")
    if operator == "=":
        operator = "=="
    return RedeemCondition(field, operator, value)


def currency_label(currency: str) -> str:
    return CURRENCY_LABELS.get(currency, currency)


def _condition_text(result: dict[str, Any]) -> str:
    field_labels = {
        "fumao_coins": "coin",
        "crystals": "crystal",
        "grace": "grace",
        "level": "level",
    }
    field = result.get("condition_field")
    operator = result.get("condition_operator")
    value = result.get("condition_value")
    if field is None or operator is None or value is None:
        return "未知條件"
    return f"{field_labels.get(str(field), field)}{operator}{int(value)}"


def redeem_result_text(result: dict[str, Any]) -> str:
    status = result.get("status")
    if status == "redeemed":
        currency = currency_label(str(result["currency"]))
        return (
            f"✅ 兌換成功！獲得 **{int(result['amount']):,}** {currency}\n"
            f"目前餘額：**{int(result['balance']):,}** {currency}"
        )
    if status == "already_redeemed":
        return "你已經兌換過這個兌換碼。每個使用者每個兌換碼只能兌換一次。"
    if status == "not_found":
        return "找不到這個兌換碼。"
    if status == "disabled":
        return "這個兌換碼已停用。"
    if status == "exhausted":
        return "這個兌換碼的可兌換次數已用完。"
    if status == "condition_failed":
        return (
            f"不符合兌換條件：`{_condition_text(result)}`"
            f"（你目前的數值是 {int(result['current_value']):,}）。"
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
            await interaction.response.send_message(str(error), ephemeral=True)
            return

        result = await asyncio.to_thread(
            context.store.redeem_code,
            normalized_code,
            str(interaction.user.id),
        )
        await interaction.response.send_message(
            redeem_result_text(result),
            ephemeral=True,
        )
