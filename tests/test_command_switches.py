"""Per-server switches for command groups.

Run from the repo root: python -m unittest
"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from idiot import command_switches, settings


def make_interaction(guild_id, name, root=None, kind=discord.InteractionType.application_command):
    parent = SimpleNamespace(name=root, root_parent=None) if root else None
    return SimpleNamespace(
        guild_id=guild_id,
        type=kind,
        command=SimpleNamespace(name=name, root_parent=parent),
        response=SimpleNamespace(send_message=AsyncMock()),
    )


class CommandSwitchTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        settings._guild_values.clear()
        command_switches._groups.clear()
        self.addCleanup(settings._guild_values.clear)
        self.addCleanup(command_switches._groups.clear)

    async def test_disabled_group_blocked_with_private_reply(self):
        command_switches.remember("gambling", ["slots"])
        settings._guild_values[5] = {"group_gambling": False}
        interaction = make_interaction(5, "slots")
        self.assertFalse(await command_switches.check(interaction))
        interaction.response.send_message.assert_awaited_once_with(
            "That's turned off on this server.", ephemeral=True,
        )

    async def test_subcommand_uses_root_group(self):
        command_switches.remember("economy", ["shop"])
        settings._guild_values[5] = {"group_economy": False}
        self.assertFalse(await command_switches.check(make_interaction(5, "buy", root="shop")))

    async def test_ungrouped_command_allowed(self):
        settings._guild_values[5] = {f"group_{group}": False for group in settings.GROUPS}
        self.assertTrue(await command_switches.check(make_interaction(5, "lockdown")))

    async def test_unknown_command_allowed(self):
        interaction = make_interaction(5, "x")
        interaction.command = None
        self.assertTrue(await command_switches.check(interaction))

    async def test_other_server_unaffected(self):
        command_switches.remember("gambling", ["slots"])
        settings._guild_values[5] = {"group_gambling": False}
        self.assertTrue(await command_switches.check(make_interaction(6, "slots")))

    async def test_autocomplete_blocked_without_reply(self):
        command_switches.remember("crypto", ["crypto"])
        settings._guild_values[5] = {"group_crypto": False}
        interaction = make_interaction(5, "buy", root="crypto", kind=discord.InteractionType.autocomplete)
        self.assertFalse(await command_switches.check(interaction))
        interaction.response.send_message.assert_not_awaited()
