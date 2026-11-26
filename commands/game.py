"""Small games that use the bot's FumaoCoin economy."""

from __future__ import annotations

import asyncio
import secrets
from typing import TYPE_CHECKING, Any

import discord

from commands.economy import CURRENCY_EMOJIS

if TYPE_CHECKING:
    from commands.context import CommandContext


MAX_WAGER = 4_000_000_000_000_000_000


def _roll_dice() -> tuple[int, int, int]:
    first = secrets.randbelow(6) + 1
    second = secrets.randbelow(6) + 1
    return first, second, first + second


def _dice_line(label: str, dice: tuple[int, int], total: int) -> str:
    return f"{label}：🎲 {dice[0]} + {dice[1]} = **{total}**"


def register_game(
    tree: Any,
    discord_module: Any,
    app_commands: Any,
    context: CommandContext,
) -> None:
    """Register the ``/game`` command group."""
    game = app_commands.Group(name="game", description="芙帽幣小遊戲")

    @game.command(name="比大小", description="與莊家比兩顆骰子的總點數")
    @app_commands.guild_only()
    @app_commands.describe(amount="下注芙帽幣金額")
    async def high_low(interaction: Any, amount: int) -> None:
        if amount < 1 or amount > MAX_WAGER:
            await interaction.response.send_message(
                f"下注金額必須介於 1 到 {MAX_WAGER:,} 芙帽幣。",
                ephemeral=True,
            )
            return

        # Dice settlement touches SQLite before the response is rendered.  A
        # slash interaction must be acknowledged within Discord's short
        # response window, so acknowledge it before doing any work.
        try:
            await interaction.response.defer()
        except (discord.NotFound, discord.InteractionResponded):
            return

        player_dice = _roll_dice()
        dealer_dice = _roll_dice()
        result = await asyncio.to_thread(
            context.store.play_high_low_game,
            str(interaction.user.id),
            amount,
            player_dice[2],
            dealer_dice[2],
        )
        if not result["accepted"]:
            coin = CURRENCY_EMOJIS["FumaoCoin"]
            try:
                await interaction.edit_original_response(
                    content=(
                        f"芙帽幣不足：需要 **{amount:,}** {coin}，"
                        f"目前只有 **{result['fumao_coins']:,}** {coin}。"
                    )
                )
            except discord.NotFound:
                pass
            return

        outcome = result["outcome"]
        if outcome == "win":
            title = "🎉 玩家獲勝！"
            description = (
                f"獲得 **{result['payout']:,}** 芙帽幣（含返還本金）。\n"
                f"淨賺 **{result['net_change']:,}** 芙帽幣。"
            )
            color = 0x2ECC71
        elif outcome == "loss":
            title = "😢 玩家落敗"
            description = f"失去下注金額 **{amount:,}** 芙帽幣。"
            color = 0xE74C3C
        else:
            title = "🤝 平手"
            description = f"退還下注金額 **{amount:,}** 芙帽幣。"
            color = 0xF1C40F

        coin = CURRENCY_EMOJIS["FumaoCoin"]
        embed = discord_module.Embed(
            title=title,
            description=(
                f"下注：**{amount:,}** {coin} 芙帽幣\n\n"
                f"{_dice_line('玩家', player_dice[:2], player_dice[2])}\n"
                f"{_dice_line('莊家', dealer_dice[:2], dealer_dice[2])}\n\n"
                f"目前餘額：**{result['fumao_coins']:,}** {coin} 芙帽幣"
            )
            + f"\n\n{description}",
            color=color,
        )
        try:
            await interaction.edit_original_response(
                embed=embed,
                allowed_mentions=discord_module.AllowedMentions.none(),
            )
        except discord.NotFound:
            pass

    tree.add_command(game)
