"""The Discord client and command tree everything else hangs off."""

import discord
from discord import app_commands

from idiot import command_switches

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True



class SwitchableTree(app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await command_switches.check(interaction)


client = discord.Client(intents=intents)
tree = SwitchableTree(client)
