"""Discord Gateway runtime and slash-command synchronization."""

from __future__ import annotations

import asyncio
import logging

from commands import register_all
from commands.context import CommandContext
from commands.persistent import register_persistent_handlers
from config import Config
from discord_api import DiscordApi
from r2_backup import R2Backup
from storage import WorshipStore

LOGGER = logging.getLogger("fumao-worship-bot")
PRESENCE_TEXT = "正在膜拜芙帽🛐🛐🛐"


def run_gateway(config: Config) -> None:
    if not config.bot_token:
        raise RuntimeError("Gateway 模式需要設定 Discord Bot Token")
    try:
        import discord
        from discord import app_commands
    except ImportError as exc:
        raise RuntimeError("Gateway 模式需要安裝 discord.py：pip install -r requirements.txt") from exc

    store = WorshipStore(config.data_file)
    backup = R2Backup(config)
    context = CommandContext(config, store, DiscordApi(config, store))
    intents = discord.Intents.default()
    intents.message_content = True

    class GatewayClient(discord.Client):
        def __init__(self) -> None:
            super().__init__(intents=intents, activity=discord.CustomActivity(name=PRESENCE_TEXT))
            self.tree = app_commands.CommandTree(self)
            self.commands_synced = False
            self.backup_task: asyncio.Task | None = None

        async def setup_hook(self) -> None:
            # Open bet cards are long-lived.  Register one shared persistent
            # dispatcher keyed by interaction.message.id, plus a narrow
            # DynamicItem fallback for cards created before stable custom IDs
            # were introduced.  No historical messages are scanned and no
            # per-card View instances are created here.
            register_persistent_handlers(self, store)

            # Remove the old global command. The bot only publishes guild commands,
            # so Discord will show one /worship per server instead of two entries.
            try:
                for command in await self.tree.fetch_commands():
                    if command.name == "worship":
                        await command.delete()
                        LOGGER.info("removed stale global /worship command")
            except discord.HTTPException as error:
                LOGGER.warning("could not remove stale global /worship: %s", error)

            LOGGER.info("guild sync will run after login")

    client = GatewayClient()
    register_all(client.tree, discord, app_commands, context)

    @client.event
    async def on_ready() -> None:
        LOGGER.info("logged in as %s", client.user)
        if not backup.configured and any(
            (
                config.r2_endpoint_url,
                config.r2_access_key_id,
                config.r2_secret_access_key,
                config.r2_bucket,
            )
        ):
            LOGGER.warning(
                "R2 backup is disabled; configure R2_ENDPOINT_URL, R2_ACCESS_KEY_ID, "
                "R2_SECRET_ACCESS_KEY, and R2_BUCKET"
            )
        if client.backup_task is None and backup.enabled:
            client.backup_task = asyncio.create_task(
                backup.run_periodically(store.path),
                name="r2-database-backup",
            )
        if client.commands_synced:
            return
        for guild in client.guilds:
            try:
                client.tree.copy_global_to(guild=guild)
                synced_commands = await client.tree.sync(guild=guild)
                LOGGER.info(
                    "synced %d slash commands to guild %s (%s)",
                    len(synced_commands),
                    guild.id,
                    guild.name,
                )
            except discord.HTTPException as error:
                LOGGER.warning("could not sync slash commands to guild %s: %s", guild.id, error)
        client.commands_synced = True

    @client.event
    async def on_message_delete(message) -> None:
        if (
            message.guild is None
            or message.author.bot
            or message.content.strip().startswith("&!")
        ):
            return

        await asyncio.to_thread(
            store.record_deleted_message,
            str(message.id),
            str(message.guild.id),
            str(message.channel.id),
            str(message.author.id),
            message.author.display_name,
            message.content,
            [attachment.url for attachment in message.attachments],
            int(message.created_at.timestamp() * 1000),
        )

    @client.event
    async def on_message(message) -> None:
        from commands.economy import handle_quick_checkin
        from commands.admin import handle_admin_message

        await handle_quick_checkin(message, context)
        await handle_admin_message(message, store)

    client.run(config.bot_token)
