"""The Discord client and command tree everything else hangs off."""

import discord
from discord import app_commands

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True

client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)
