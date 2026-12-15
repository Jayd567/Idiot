"""Blocks slash commands whose group is turned off on the dashboard for that server."""

from collections.abc import Iterable

import discord

from idiot import settings

# Top-level command name -> group, e.g. "slots" -> "gambling".
_groups: dict[str, str] = {}


def remember(group: str, names: Iterable[str]) -> None:
    for name in names:
        _groups[name] = group


def group_for(interaction: discord.Interaction) -> str | None:
    command = interaction.command
    if command is None:
        return None
    root = getattr(command, "root_parent", None) or command
    return _groups.get(root.name)


async def check(interaction: discord.Interaction) -> bool:
    group = group_for(interaction)
    # A feature without a dashboard switch (/tutorial) is always on.
    if group is None or f"group_{group}" not in settings.GUILD_FIELDS:
        return True
    if settings.guild_get(interaction.guild_id, f"group_{group}"):
        return True
    # Autocomplete can't be answered with a message.
    if interaction.type is discord.InteractionType.application_command:
        await interaction.response.send_message("That's turned off on this server.", ephemeral=True)
    return False
