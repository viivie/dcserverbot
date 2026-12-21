"""Command registry. Add new command modules here."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from commands.context import CommandContext


def register_all(tree, discord, app_commands, context: CommandContext) -> None:
    from commands.economy import register_economy
    from commands.entertainment import register_entertainment
    from commands.game import register_game
    from commands.master import register_master
    from commands.redeem import register_redeem
    from commands.ritual import register_ritual
    from commands.worship_someone import register_worship_someone
    from commands.worship import register_worship

    register_worship(tree, discord, app_commands, context)
    register_worship_someone(tree, discord, app_commands, context)
    register_master(tree, discord, app_commands, context)
    register_economy(tree, discord, app_commands, context)
    register_redeem(tree, discord, app_commands, context)
    register_game(tree, discord, app_commands, context)
    register_entertainment(tree, discord, app_commands, context)
    register_ritual(tree, discord, app_commands, context)
