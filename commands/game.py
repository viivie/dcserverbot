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
MIN_CRYSTAL_TRIAL_WAGER = 100_000


def _roll_dice() -> tuple[int, int, int]:
    first = secrets.randbelow(6) + 1
    second = secrets.randbelow(6) + 1
    return first, second, first + second


def _dice_line(label: str, dice: tuple[int, int], total: int) -> str:
    return f"{label}：🎲 {dice[0]} + {dice[1]} = **{total}**"


def _crystal_trial_result(outcome: str, reward: int) -> tuple[str, str, int]:
    if outcome == "failure":
        return (
            "💥 試煉失敗",
            "芙帽沒有回應你的奉獻，本次沒有獲得水晶。",
            0xE74C3C,
        )
    if outcome == "success":
        return (
            "✨ 試煉成功",
            f"你獲得了 **{reward:,}** 水晶。",
            0x2ECC71,
        )
    if outcome == "great_success":
        return (
            "🌟 試煉大成功",
            f"能量爆發！你獲得了 **{reward:,}** 水晶。",
            0x3498DB,
        )
    return (
        "👑 奇蹟降臨",
        f"芙帽賜予你 **{reward:,}** 水晶。",
        0xF1C40F,
    )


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

    @game.command(name="水晶試煉", description="消耗芙帽幣，冒險取得水晶")
    @app_commands.guild_only()
    @app_commands.describe(amount="投入芙帽幣金額，最低 100,000，無最高上限")
    async def crystal_trial(interaction: Any, amount: int) -> None:
        if amount < MIN_CRYSTAL_TRIAL_WAGER:
            await interaction.response.send_message(
                f"水晶試煉最低需要投入 {MIN_CRYSTAL_TRIAL_WAGER:,} 芙帽幣。",
                ephemeral=True,
            )
            return

        try:
            await interaction.response.defer()
        except (discord.NotFound, discord.InteractionResponded):
            return

        roll = secrets.randbelow(100)
        try:
            result = await asyncio.to_thread(
                context.store.play_crystal_trial,
                str(interaction.user.id),
                amount,
                roll,
            )
        except ValueError as error:
            try:
                await interaction.edit_original_response(content=str(error))
            except discord.NotFound:
                pass
            return

        coin = CURRENCY_EMOJIS["FumaoCoin"]
        crystal = CURRENCY_EMOJIS["Crystal"]
        if not result["accepted"]:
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

        title, outcome_text, color = _crystal_trial_result(
            result["outcome"],
            result["crystals_reward"],
        )
        embed = discord_module.Embed(
            title=title,
            description=(
                f"投入：**{amount:,}** {coin} 芙帽幣\n"
                f"{outcome_text}\n\n"
                f"目前芙帽幣：**{result['fumao_coins']:,}** {coin}\n"
                f"目前水晶：**{result['crystals']:,}** {crystal}"
            ),
            color=color,
        )
        embed.set_footer(text="水晶試煉：失敗 65%｜成功 25%｜大成功 8%｜奇蹟 2%")
        try:
            await interaction.edit_original_response(
                embed=embed,
                allowed_mentions=discord_module.AllowedMentions.none(),
            )
        except discord.NotFound:
            pass

    tree.add_command(game)
