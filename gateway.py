"""Discord Gateway runtime and slash-command synchronization."""

from __future__ import annotations

import asyncio
import logging

from commands import register_all
from commands.context import CommandContext
from commands.persistent import register_persistent_handlers
from config import Config
from discord_api import DiscordApi
from google_drive_backup import GoogleDriveBackup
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
    from commands.admin.mute import MuteScheduler

    store = WorshipStore(config.data_file)
    backup = GoogleDriveBackup(config)
    context = CommandContext(config, store, DiscordApi(config, store))
    intents = discord.Intents.default()
    intents.message_content = True
    intents.members = True

    class GatewayClient(discord.Client):
        def __init__(self) -> None:
            super().__init__(intents=intents, activity=discord.CustomActivity(name=PRESENCE_TEXT))
            self.tree = app_commands.CommandTree(self)
            self.commands_synced = False
            self.backup_task: asyncio.Task | None = None
            self.mute_task: asyncio.Task | None = None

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
    mute_scheduler = MuteScheduler(client, store)
    register_all(client.tree, discord, app_commands, context)

    async def notify_backup_failure(error: Exception) -> None:
        """Send the configured administrator a DM for each backup failure."""
        admin_id = config.backup_admin_user_id
        if not admin_id:
            LOGGER.error("backup failed but BACKUP_ADMIN_USER_ID is empty: %s", error)
            return
        try:
            admin = client.get_user(int(admin_id)) or await client.fetch_user(int(admin_id))
            await admin.send(
                "⚠️ Google Drive 資料庫備份失敗\n"
                f"錯誤：{str(error)[:1500]}\n\n"
                "若是 OAuth 授權失效，請重新執行 `python google_drive_auth.py`，"
                "再重新啟動 Bot。"
            )
            LOGGER.warning("notified backup administrator %s", admin_id)
        except Exception:
            LOGGER.exception("could not DM backup administrator %s", admin_id)

    async def handle_google_drive_token(message) -> bool:
        """Accept a replacement OAuth token only through the admin's DM."""
        if message.author.bot or message.guild is not None:
            return False
        if str(message.author.id) != config.backup_admin_user_id:
            return False

        token_attachments = [
            attachment
            for attachment in message.attachments
            if attachment.filename.casefold() == "google_drive_token.json"
        ]
        if not token_attachments:
            return False
        if len(token_attachments) != 1:
            await message.channel.send("❌ 請一次只附加一個 `google_drive_token.json`。")
            return True

        attachment = token_attachments[0]
        if attachment.size > 1_048_576:
            await message.channel.send("❌ token 檔案不可超過 1 MB。")
            return True
        try:
            backup.install_token(await attachment.read())
        except (ValueError, OSError, discord.HTTPException) as error:
            await message.channel.send(f"❌ token 替換失敗：{str(error)[:500]}")
            return True

        await message.channel.send(
            "✅ Google Drive OAuth token 已替換成功。"
            "下次備份會直接使用新 token，不需要重啟 Bot。"
        )
        LOGGER.info("Google Drive OAuth token replaced through administrator DM")
        return True

    @client.event
    async def on_ready() -> None:
        LOGGER.info("logged in as %s", client.user)
        if not backup.configured and (
            backup.client_file.is_file() or backup.token_file.is_file()
        ):
            LOGGER.warning(
                "Google Drive backup is disabled; configure OAuth client JSON, token JSON, "
                "and GOOGLE_DRIVE_FOLDER_ID"
            )
        if client.backup_task is None and backup.enabled:
            client.backup_task = asyncio.create_task(
                backup.run_periodically(store.path, on_error=notify_backup_failure),
                name="google-drive-database-backup",
            )
        if client.mute_task is None:
            client.mute_task = asyncio.create_task(
                mute_scheduler.run_periodically(),
                name="scheduled-discord-mutes",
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
    async def on_member_update(before, after) -> None:
        if before.nick == after.nick:
            return
        forced_nickname = await asyncio.to_thread(
            store.forced_nickname,
            str(after.guild.id),
            str(after.id),
        )
        if not forced_nickname or after.nick == forced_nickname:
            return
        try:
            await after.edit(
                nick=forced_nickname,
                reason="Restore administrator-enforced nickname",
            )
        except discord.Forbidden:
            LOGGER.warning(
                "could not restore forced nickname for %s in guild %s: "
                "missing Manage Nicknames permission or hierarchy",
                after.id,
                after.guild.id,
            )
        except discord.HTTPException:
            LOGGER.exception(
                "Discord API failed while restoring forced nickname for %s in guild %s",
                after.id,
                after.guild.id,
            )

    @client.event
    async def on_member_join(member) -> None:
        forced_nickname = await asyncio.to_thread(
            store.forced_nickname,
            str(member.guild.id),
            str(member.id),
        )
        if not forced_nickname:
            return
        try:
            await member.edit(
                nick=forced_nickname,
                reason="Restore administrator-enforced nickname after rejoin",
            )
        except discord.Forbidden:
            LOGGER.warning(
                "could not apply forced nickname for joining member %s in guild %s",
                member.id,
                member.guild.id,
            )
        except discord.HTTPException:
            LOGGER.exception(
                "Discord API failed while applying forced nickname for %s in guild %s",
                member.id,
                member.guild.id,
            )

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

        if await handle_google_drive_token(message):
            return
        await handle_quick_checkin(message, context)
        await handle_admin_message(message, store, mute_scheduler)

    client.run(config.bot_token)
