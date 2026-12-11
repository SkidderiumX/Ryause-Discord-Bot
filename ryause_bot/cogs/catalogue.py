"""``/profiles`` — browse the official and community catalogues from Discord."""

from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

from .. import embeds
from ..catalogue import CatalogueError, normalise_query
from ..ui import CatalogueView

log = logging.getLogger(__name__)

PER_PAGE = 6
SOURCES = {"official": "Official profiles", "community": "Community profiles"}


class CatalogueCog(commands.Cog):
    group = app_commands.Group(
        name="profiles",
        description="Browse the Ryause profile catalogues",
    )

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @group.command(name="official", description="Browse the official Ryause profiles")
    @app_commands.describe(query="Text to search for, or 'all' to show every profile")
    async def official(self, interaction: discord.Interaction, query: str | None = None) -> None:
        await self._browse(interaction, "official", query, force=False)

    @group.command(name="community", description="Browse profiles uploaded by the community")
    @app_commands.describe(query="Text to search for, or 'all' to show every profile")
    async def community(self, interaction: discord.Interaction, query: str | None = None) -> None:
        await self._browse(interaction, "community", query, force=False)

    @group.command(name="refresh", description="Re-download a catalogue index from GitHub")
    @app_commands.describe(
        source="Which catalogue to refresh",
        query="Optional text search applied afterwards",
    )
    @app_commands.choices(
        source=[
            app_commands.Choice(name="Official", value="official"),
            app_commands.Choice(name="Community", value="community"),
        ]
    )
    async def refresh(
        self,
        interaction: discord.Interaction,
        source: app_commands.Choice[str] | None = None,
        query: str | None = None,
    ) -> None:
        await self._browse(interaction, source.value if source else "official", query, force=True)

    # ------------------------------------------------------------------- helpers
    async def _browse(
        self,
        interaction: discord.Interaction,
        key: str,
        query: str | None,
        *,
        force: bool,
    ) -> None:
        await interaction.response.defer()
        catalogue = self.bot.catalogues[key]  # type: ignore[attr-defined]
        query = normalise_query(query)

        try:
            index = await catalogue.index(force=force)
        except CatalogueError as exc:
            await interaction.followup.send(f"Could not read the {key} catalogue: {exc}")
            return

        matches = catalogue.search(query)
        pages = max(1, (len(matches) + PER_PAGE - 1) // PER_PAGE)

        async def render(page: int):
            start = max(0, min(page, pages - 1)) * PER_PAGE
            chunk = matches[start : start + PER_PAGE]
            embed = embeds.catalogue_embed(
                source_name=SOURCES.get(key, key),
                repo_url=catalogue.page_url(),
                entries=chunk,
                page=start // PER_PAGE + 1,
                pages=pages,
                total=len(matches),
                query=query,
                updated=index.updated,
                stale=index.stale,
            )
            return embed, pages, len(matches)

        def entries_for_page(page: int):
            start = max(0, min(page, pages - 1)) * PER_PAGE
            return matches[start : start + PER_PAGE]

        embed, _, _ = await render(0)
        view = CatalogueView(
            interaction.user.id,
            render,
            entries_for_page,
            catalogue.profile_bytes,
        )
        view.pages = pages
        view.total = len(matches)
        view.sync_state()
        await interaction.followup.send(embed=embed, view=view)

        if index.stale:
            log.debug("Serving cached %s catalogue", key)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(CatalogueCog(bot))
