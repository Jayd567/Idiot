"""Mod-only commands. Moderation runs on its own; these just control it."""

import logging
import time
from typing import Optional

import discord
from discord import app_commands

from idiot import rowdy
from idiot.client import client
from idiot.moderation import cases, engine
from idiot.moderation.lockdown import set_locked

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
    """Message-based raid signals only suggest a lockdown. A raid of farmed
    accounts joining at once locks the server by itself (see joins.py)."""
    if await _deny_non_mods(interaction):
        return
    await interaction.response.defer(ephemeral=True)

    locking = action.value == "lock"
    changed, failed = await set_locked(
        interaction.guild, locking, f"/lockdown {action.value} by {interaction.user}",
    )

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


ACTIONS = {
    "flag": "Flagged", "delete": "Deleted", "quarantine": "Quarantined",
    "missed": "Reported as missed", "escalation_warning": "Early warning",
}
NO_REDIS = "Couldn't reach Redis right now, so cases can't be looked up. Try again once it's back."


async def _find_case(interaction: discord.Interaction, number: int) -> dict | None:
    """The case's stored record, or None after replying why there isn't one."""
    redis_client = await engine._get_redis()
    if redis_client is None:
        await interaction.followup.send(NO_REDIS, ephemeral=True)
        return None
    try:
        decision_id = await cases.decision_id(redis_client, interaction.guild.id, number)
    except Exception:
        log.exception("Couldn't look up case %s", number)
        await interaction.followup.send(NO_REDIS, ephemeral=True)
        return None
    record = await engine._get_decision(decision_id) if decision_id else None
    if record is None:
        await interaction.followup.send(
            f"There's no case #{number} here. Cases are kept for 30 days.", ephemeral=True,
        )
    return record


def _case_text(number: int, record: dict) -> str:
    action = ACTIONS.get(record.get("action"), record.get("action", "?"))
    when = int(record.get("created_at") or 0)
    lines = [f"**Case #{number}** · {action} · <t:{when}:f>"]
    who = f"<@{record['author_id']}> ({record.get('author_name', 'unknown')})" if record.get("author_id") else "unknown"
    where = f" in <#{record['channel_id']}>" if record.get("channel_id") else ""
    lines.append(f"Member: {who}{where}")
    score = record.get("confidence")
    score_text = f" · score {score:.0f}%" if isinstance(score, (int, float)) else ""
    lines.append(f"Category: {record.get('category') or 'unknown'}{score_text}")
    if record.get("edited"):
        lines.append("This was an edited message.")
    if record.get("punishment"):
        lines.append(f"Punishment: {record['punishment']}")
    if record.get("outcome"):
        by = record.get("labeled_by_name") or record.get("reported_by_name")
        lines.append(f"Mod's verdict: {record['outcome'].replace('_', ' ')}" + (f" ({by})" if by else ""))
    if record.get("content"):
        lines.append("> " + record["content"][:800].replace("\n", "\n> "))
    lines.append(f"-# /reasoning {number} explains the score.")
    return "\n".join(lines)


@app_commands.command(name="case", description="[Mods only] Show what happened in a moderation case")
@app_commands.describe(number="The case number, like 12 for case #12")
@app_commands.default_permissions(manage_guild=True)
async def case(interaction: discord.Interaction, number: app_commands.Range[int, 1]):
    if await _deny_non_mods(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    record = await _find_case(interaction, number)
    if record is not None:
        await interaction.followup.send(_case_text(number, record), ephemeral=True)


@app_commands.command(name="reasoning", description="[Mods only] Explain why a moderation case happened")
@app_commands.describe(number="The case number, like 12 for case #12")
@app_commands.default_permissions(manage_guild=True)
async def reasoning(interaction: discord.Interaction, number: app_commands.Range[int, 1]):
    if await _deny_non_mods(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    record = await _find_case(interaction, number)
    if record is not None:
        text = f"**Case #{number}**\n" + engine._format_explanation(record)
        await interaction.followup.send(text[:2000], ephemeral=True)


@app_commands.command(name="history", description="[Mods only] A member's cases and rowdiness score from the last 30 days")
@app_commands.describe(user="Whose history to show")
@app_commands.default_permissions(manage_guild=True)
async def history(interaction: discord.Interaction, user: discord.User):
    if await _deny_non_mods(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    redis_client = await engine._get_redis()
    if redis_client is None:
        await interaction.followup.send(NO_REDIS, ephemeral=True)
        return
    guild_id, now = interaction.guild.id, time.time()
    try:
        numbers = await cases.user_cases(redis_client, guild_id, user.id, now - cases.KEEP_SECONDS)
        score = await rowdy.user_score(redis_client, guild_id, user.id, now)
    except Exception:
        log.exception("Couldn't read %s's history", user.id)
        await interaction.followup.send(NO_REDIS, ephemeral=True)
        return

    lines = [f"**{user.display_name}** · last 30 days · rowdiness score {score:.0f}"]
    if not numbers:
        lines.append("No cases. Clean record.")
    for number in reversed(numbers[-15:]):
        decision_id = await cases.decision_id(redis_client, guild_id, number)
        record = await engine._get_decision(decision_id) if decision_id else None
        if record is None:
            continue
        action = ACTIONS.get(record.get("action"), record.get("action", "?"))
        when = int(record.get("created_at") or 0)
        line = f"#{number} · <t:{when}:d> · {action} · {record.get('category') or 'unknown'}"
        if record.get("punishment"):
            line += f" · {record['punishment'].split(' was ', 1)[-1]}"
        lines.append(line)
    if len(numbers) > 15:
        lines.append(f"-# and {len(numbers) - 15} older case(s)")
    await interaction.followup.send("\n".join(lines)[:2000], ephemeral=True)


def register(tree: app_commands.CommandTree) -> None:
    for command in (modlogchannel, resethistory, modstats, modsuggestions, report_missed_violation, lockdown,
                    case, reasoning, history):
        tree.add_command(command)
