"""The slash-command tree must build offline (no network, no token)."""

from __future__ import annotations

import asyncio
import unittest

import discord

from ryause_bot.bot import EXTENSIONS, RyauseBot
from ryause_bot.config import Config
from ryause_bot.ui import CatalogueView, ConfigActionsView, PagedView


def build_bot() -> RyauseBot:
    config = Config(
        token="test-token",
        supabase_url="https://example.supabase.co",
        supabase_key="service-key",
        guild_id=None,
    )
    bot = RyauseBot(config)

    async def load() -> None:
        for extension in EXTENSIONS:
            await bot.load_extension(extension)

    asyncio.run(load())
    return bot


class CommandTree(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bot = build_bot()

    @classmethod
    def tearDownClass(cls):
        asyncio.run(cls.bot.close())

    def test_top_level_groups(self):
        names = {command.name for command in self.bot.tree.get_commands()}
        self.assertIn("usercontent", names)
        self.assertIn("profiles", names)

    def test_userconfig_subcommands(self):
        group = self.bot.tree.get_command("usercontent")
        self.assertIsNotNone(group)
        names = {child.name for child in group.commands}
        self.assertEqual(
            names,
            {"upload", "list", "info", "refresh", "delete", "approve", "reject"},
        )

    def test_catalogue_subcommands(self):
        group = self.bot.tree.get_command("profiles")
        self.assertIsNotNone(group)
        names = {child.name for child in group.commands}
        self.assertEqual(names, {"official", "community", "refresh"})

    def test_staff_roles_and_helpers(self):
        bot = self.bot
        self.assertFalse(bot.is_staff(None))
        self.assertIsNone(bot.github)


class ComponentEmoji(unittest.TestCase):
    """Discord rejects glyphs that are not emoji (``⟳`` broke every list view once)."""

    ALLOWED = {"◀", "▶", "🔄", "⬇", "🗑", "🗑️", "📥", "❌", "✅", "⏳"}

    def test_paged_view_emoji(self):
        async def render(page: int):
            return discord.Embed(title="x"), 1, 0

        view = PagedView(1, render)
        self._assert_allowed(view)

    def test_catalogue_view_emoji(self):
        async def render(page: int):
            return discord.Embed(title="x"), 1, 0

        async def fetch(entry):
            return b"{}"

        view = CatalogueView(1, render, lambda page: [], fetch)
        self._assert_allowed(view)

    def test_config_actions_emoji(self):
        async def noop(interaction, row):
            return None

        view = ConfigActionsView(
            row={}, can_delete=True, on_download=noop, on_delete=noop
        )
        self._assert_allowed(view)

    def _assert_allowed(self, view: discord.ui.View) -> None:
        for child in view.children:
            emoji = getattr(child, "emoji", None)
            if emoji is None:
                continue
            self.assertIn(str(emoji), self.ALLOWED, f"{child!r} uses a non-emoji glyph")


if __name__ == "__main__":
    unittest.main()
