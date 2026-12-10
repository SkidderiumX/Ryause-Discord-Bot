"""The bot itself: shared services, slash-command sync and error reporting."""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from .catalogue import Catalogue
from .config import PROJECT_ROOT, Config
from .github import GitHub
from .store import ConfigStore
from .supabase import Supabase

log = logging.getLogger(__name__)

EXTENSIONS = (
    "ryause_bot.cogs.catalogue",
    "ryause_bot.cogs.userconfigs",
)


class RyauseBot(commands.Bot):
    def __init__(self, config: Config):
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=discord.Intents.default(),
            help_command=None,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.config = config
        self.db = Supabase(config.supabase_url, config.supabase_key)
        self.store = ConfigStore(self.db, config.bucket)
        cache_dir = PROJECT_ROOT / "data" / "cache"
        self.catalogues = {
            "official": Catalogue(
                config.official_repo,
                branch=config.repo_branch,
                ttl=config.index_ttl,
                cache_dir=cache_dir,
            ),
            "community": Catalogue(
                config.community_repo,
                branch=config.repo_branch,
                ttl=config.index_ttl,
                cache_dir=cache_dir,
            ),
        }
        self.github = (
            GitHub(
                config.github_token,
                config.community_repo,
                branch=config.repo_branch,
                api=config.github_api,
            )
            if config.github_token
            else None
        )
        # `CommandTree.on_error`, not `Bot.on_error`, receives slash-command errors.
        self.tree.on_error = self.on_tree_error

    # ------------------------------------------------------------------- startup
    async def setup_hook(self) -> None:
        for extension in EXTENSIONS:
            await self.load_extension(extension)

        if self.config.guild_id:
            guild = discord.Object(id=self.config.guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            log.info("Synced %d slash commands to guild %s", len(synced), self.config.guild_id)
        else:
            synced = await self.tree.sync()
            log.info("Synced %d global slash commands (may take up to an hour)", len(synced))

    async def on_ready(self) -> None:
        log.info("Logged in as %s (%s) in %d guilds", self.user, self.user.id, len(self.guilds))

    # -------------------------------------------------------------------- helpers
    def is_staff(self, member: discord.abc.User | None) -> bool:
        if not isinstance(member, discord.Member):
            return False
        if member.guild_permissions.administrator:
            return True
        return bool({role.id for role in member.roles} & self.config.staff_roles)

    async def notify_log(self, embed: discord.Embed, *, content: str | None = None) -> None:
        channel_id = self.config.log_channel_id
        if not channel_id:
            return
        channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
        if isinstance(channel, discord.abc.Messageable):
            try:
                await channel.send(content=content, embed=embed)
            except discord.HTTPException:
                log.warning("Could not post to the log channel %s", channel_id)

    # ---------------------------------------------------------------- error handling
    async def on_tree_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.CommandOnCooldown):
            message = f"Slow down — try again in {error.retry_after:.0f}s."
        elif isinstance(error, app_commands.CheckFailure):
            message = str(error) or "You are not allowed to run that command."
        elif isinstance(error, app_commands.MissingPermissions):
            message = "You need the **Manage Server** permission for that."
        else:
            log.exception("Slash command failed", exc_info=error)
            message = "Something went wrong. The error has been logged."
            await self.notify_log(
                discord.Embed(
                    title="Command error",
                    colour=0xED4245,
                    description=f"`/{getattr(interaction.command, 'qualified_name', '?')}`\n```{error}```"[:1900],
                )
            )
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            pass
