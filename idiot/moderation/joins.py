"""What happens when a raid of new accounts joins: lock the server, ban
them in batches, and keep a list so a mod can unban anyone caught by mistake.

Needs the Server Members intent (MEMBERS_INTENT=true in .env, and the
switch in the Discord Developer Portal), or Discord never says who joined.
"""

import asyncio
import logging
import time

import discord

from idiot import notify, settings
from idiot.moderation import engine, joinraid
from idiot.moderation.lockdown import set_locked

log = logging.getLogger("claude-bot")

BAN_DELAY_SECONDS = 3  # wait a moment so joins arriving together are banned together
BULK_BAN_LIMIT = 200
BAN_REASON = "Joined in a raid of farmed accounts"

_waiting: dict[int, list[joinraid.Join]] = {}
_tasks: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def on_member_join(client: discord.Client, member: discord.Member) -> None:
    guild = member.guild
    if member.bot or not settings.guild_get(guild.id, "moderation_enabled"):
        return
    if not settings.guild_get(guild.id, "join_raid_enabled"):
        return
    join = joinraid.Join(member.id, member.name, member.avatar is None, time.time())
    outcome = joinraid.tracker.add(
        guild.id, join, settings.guild_get(guild.id, "join_raid_count"), settings.guild_get(guild.id, "join_raid_seconds"),
    )
    if outcome.started:
        _spawn(_raid_started(client, guild, len(outcome.raiders)))
    if outcome.raiders:
        first = guild.id not in _waiting
        _waiting.setdefault(guild.id, []).extend(outcome.raiders)
        if first:
            _spawn(_handle_batch(client, guild))


async def _raid_started(client: discord.Client, guild: discord.Guild, count: int) -> None:
    changed, failed = await set_locked(guild, True, "Raid detected")
    text = (
        f"🚨 **Raid in {guild.name}**: {count} accounts that look farmed joined within seconds. "
        f"Locked {changed} channel(s)" + (f" ({failed} failed)" if failed else "")
        + ". Unlock with /lockdown or from the dashboard once it's over."
    )
    await engine.post_mod_alert(client, text)
    notify.send("raid", f"Raid in {guild.name}: {count} farmed accounts joined, server locked")


async def _handle_batch(client: discord.Client, guild: discord.Guild) -> None:
    await asyncio.sleep(BAN_DELAY_SECONDS)
    raiders = _waiting.pop(guild.id, [])
    if not raiders:
        return
    names = ", ".join(j.name for j in raiders[:20]) + (f" and {len(raiders) - 20} more" if len(raiders) > 20 else "")
    if not settings.guild_get(guild.id, "raid_auto_ban"):
        await engine.post_mod_alert(client, f"Raid accounts in {guild.name} (not banned, auto-ban is off): {names}")
        return
    banned = await ban(guild, [j.user_id for j in raiders])
    by_id = {j.user_id: j.name for j in raiders}
    redis_client = await engine._get_redis()
    if redis_client is not None and banned:
        try:
            await joinraid.save_batch(redis_client, guild.id, [(user_id, by_id[user_id]) for user_id in banned])
        except Exception as exc:
            engine._warn_redis_unavailable(exc)
    missed = len(raiders) - len(banned)
    await engine.post_mod_alert(
        client,
        f"🔨 Banned {len(banned)} raid account(s) in {guild.name}" + (f", couldn't ban {missed}" if missed else "")
        + f": {names}. Anyone real can be unbanned from the dashboard's Moderation page.",
    )


async def ban(guild: discord.Guild, user_ids: list[int]) -> list[int]:
    """Bans in as few requests as possible. Returns who was actually banned."""
    banned: list[int] = []
    for start in range(0, len(user_ids), BULK_BAN_LIMIT):
        chunk = [discord.Object(user_id) for user_id in user_ids[start:start + BULK_BAN_LIMIT]]
        try:
            result = await guild.bulk_ban(chunk, reason=BAN_REASON, delete_message_seconds=3600)
            banned += [user.id for user in result.banned]
            continue
        except discord.HTTPException as exc:
            # Bulk ban also needs Manage Server, so fall back to one at a time.
            log.info("[moderation] Bulk ban failed in %s (%s), banning one by one", guild.name, exc.status)
        for user in chunk:
            try:
                await guild.ban(user, reason=BAN_REASON, delete_message_seconds=3600)
                banned.append(user.id)
            except discord.HTTPException as exc:
                log.warning("[moderation] Couldn't ban raid account %s: %s", user.id, exc)
    return banned
