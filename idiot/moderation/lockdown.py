"""Stops or allows @everyone sending messages in every text channel. Used by /lockdown and the dashboard."""

import logging

import discord

log = logging.getLogger("claude-bot")


async def set_locked(guild: discord.Guild, locking: bool, reason: str) -> tuple[int, int]:
    everyone = guild.default_role
    changed = failed = 0
    for channel in guild.text_channels:
        overwrite = channel.overwrites_for(everyone)
        # None clears the override rather than forcing an "allow" that may not have been there before.
        overwrite.send_messages = False if locking else None
        try:
            await channel.set_permissions(everyone, overwrite=overwrite, reason=reason)
            changed += 1
        except discord.HTTPException:
            log.exception("[lockdown] Failed to update permissions on #%s", channel.name)
            failed += 1
    return changed, failed


def locked_channels(guild: discord.Guild) -> int:
    everyone = guild.default_role
    return sum(channel.overwrites_for(everyone).send_messages is False for channel in guild.text_channels)
