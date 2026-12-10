"""The slash-command tree must build offline (no network, no token)."""

from __future__ import annotations

import asyncio
import unittest

from ryause_bot.bot import EXTENSIONS, RyauseBot
from ryause_bot.config import Config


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


if __name__ == "__main__":
    unittest.main()
