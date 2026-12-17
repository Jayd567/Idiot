"""The Discord client and command tree everything else hangs off."""

import discord
from discord import app_commands

from idiot import command_switches
from idiot.config import MEMBERS_INTENT

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
intents.members = MEMBERS_INTENT


# More checks every slash command has to pass, added by features as they load
# (houses add one that stops you using commands while you're asleep).
extra_checks: list = []
# Called with (interaction, command) after a slash command finishes without an
# error (the tutorial uses this to notice what you've done).
completion_hooks: list = []


class SwitchableTree(app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not await command_switches.check(interaction):
            return False
        for check in extra_checks:
            if not await check(interaction):
                return False
        return True


client = discord.Client(intents=intents)
tree = SwitchableTree(client)
