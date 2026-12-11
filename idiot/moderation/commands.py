"""Mod-only commands. Moderation runs on its own; these just control it."""

import logging
from typing import Optional

import discord
from discord import app_commands

from idiot.client import client
from idiot.moderation import engine

log = logging.getLogger("claude-bot")


async def _deny_non_mods(interaction: discord.Interaction) -> bool:
    """Replies and returns True if this person isn't allowed to run a mod command.

    default_permissions() already hides these commands, but an admin can loosen
    that in Server Settings. This check can't be changed from Discord."""
    if interaction.guild is None:
        reason = "This only works in a server."
    elif not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.manage_guild:
        reason = "You need the Manage Server permission to do this."
    else:
        return False
    await interaction.response.send_message(reason, ephemeral=True)
    return True


@app_commands.command(
    name="modlogchannel",
    description="[Mods only] View or set the channel where moderation deletions/flags get posted",
)
@app_commands.describe(channel="Set the moderation log channel (leave blank to just view the current one)")
@app_commands.default_permissions(manage_guild=True)
async def modlogchannel(interaction: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    if await _deny_non_mods(interaction):
        return

    if channel is not None:
        engine.set_log_channel(channel.id)
        reply = f"Moderation log channel set to {channel.mention}. This is saved and will survive a restart."
    elif engine.MODERATION_LOG_CHANNEL_ID:
        reply = f"Moderation log channel is currently <#{engine.MODERATION_LOG_CHANNEL_ID}>."
    else:
        reply = (
            "No moderation log channel is set yet -- deletions/flags are only "
            "written to bot.log right now. Run this command again with a "
            "channel to set one."
        )
    await interaction.response.send_message(reply, ephemeral=True)


# The commands below defer before touching Redis: if it's slow, replying can
# miss Discord's 3-second deadline.


@app_commands.command(
    name="resethistory",
    description="[Mods only] Clear a user's moderation history so old flags stop counting against them",
)
@app_commands.describe(user="The user whose moderation history should be cleared")
@app_commands.default_permissions(manage_guild=True)
async def resethistory(interaction: discord.Interaction, user: discord.Member):
    if await _deny_non_mods(interaction):
        return
    await interaction.response.defer(ephemeral=True)

    result = await engine.reset_user_history(user.id)
    if result is None:
        reply = "Couldn't reach Redis right now, so nothing was cleared -- try again once it's back up."
    elif result:
        reply = (
            f"Cleared {user.mention}'s moderation history. Their next message will "
            f"be scored on its own merits, with no escalation from anything before "
            f"this point."
        )
    else:
        reply = f"{user.mention} had no moderation history to clear."
    await interaction.followup.send(reply, ephemeral=True)


@app_commands.command(
    name="modstats",
    description="[Mods only] Show moderation accuracy stats (confirmed calls, false positives, missed violations)",
)
@app_commands.default_permissions(manage_guild=True)
async def modstats(interaction: discord.Interaction):
    if await _deny_non_mods(interaction):
        return
    await interaction.response.defer(ephemeral=True)

    stats = await engine.get_moderation_stats()
    if stats is None:
        reply = "Couldn't reach Redis right now, so no stats are available -- try again once it's back up."
    else:
        reply = engine.format_stats_summary(stats)
    await interaction.followup.send(reply, ephemeral=True)


@app_commands.command(
    name="modsuggestions",
    description="[Mods only] Suggest-only: threshold/weight tuning ideas based on labeled mod-log decisions",
)
@app_commands.default_permissions(manage_guild=True)
async def modsuggestions(interaction: discord.Interaction):
    if await _deny_non_mods(interaction):
        return
    await interaction.response.defer(ephemeral=True)

    suggestions = await engine.generate_override_suggestions()
    await interaction.followup.send(engine.format_override_suggestions(suggestions), ephemeral=True)


@app_commands.context_menu(name="Report Missed Violation")
@app_commands.default_permissions(manage_guild=True)
async def report_missed_violation(interaction: discord.Interaction, message: discord.Message):
    if await _deny_non_mods(interaction):
        return
    if message.author.bot:
        await interaction.response.send_message(
            "That message is from a bot, not something moderation would ever act on.", ephemeral=True,
        )
        return
    # A modal has to be the first response, so this one can't defer.
    await interaction.response.send_modal(engine.ReportMissedModal(message))


@app_commands.command(
    name="lockdown",
    description="[Mods only] Lock or unlock @everyone's Send Messages across every text channel",
)
@app_commands.describe(action="Lock the server (stop @everyone from sending) or unlock it again")
@app_commands.choices(action=[
    app_commands.Choice(name="Lock the server", value="lock"),
    app_commands.Choice(name="Unlock the server", value="unlock"),
])
@app_commands.default_permissions(manage_guild=True)
async def lockdown(interaction: discord.Interaction, action: app_commands.Choice[str]):
    """Always manual. Raid detection may suggest it but never triggers it,
    since a false positive would silence the whole server."""
    if await _deny_non_mods(interaction):
        return
    await interaction.response.defer(ephemeral=True)

    everyone = interaction.guild.default_role
    locking = action.value == "lock"
    changed = 0
    failed = 0
    for channel in interaction.guild.text_channels:
        try:
            overwrite = channel.overwrites_for(everyone)
            # None clears the override rather than forcing an "allow" that
            # may not have been there before.
            overwrite.send_messages = False if locking else None
            await channel.set_permissions(
                everyone, overwrite=overwrite,
                reason=f"/lockdown {action.value} by {interaction.user}",
            )
            changed += 1
        except discord.HTTPException:
            log.exception("[lockdown] Failed to update permissions on #%s", channel.name)
            failed += 1

    verb = "Locked" if locking else "Unlocked"
    summary = f"{verb} {changed} channel(s)" + (f", failed on {failed}" if failed else "") + "."
    await interaction.followup.send(summary, ephemeral=True)

    try:
        await engine.post_mod_alert(
            client,
            f"🔒 Server **{verb.lower()}** by {interaction.user.mention} ({changed} channel(s) affected).",
        )
    except Exception:
        log.exception("Failed to post /lockdown notice to the mod-log channel")


def register(tree: app_commands.CommandTree) -> None:
    for command in (modlogchannel, resethistory, modstats, modsuggestions, report_missed_violation, lockdown):
        tree.add_command(command)
