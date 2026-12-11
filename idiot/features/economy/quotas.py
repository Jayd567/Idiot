"""Regional daily quotas: caps how many coins a single Discord server's
members can collectively pull out of GLOBAL_TREASURY per (UTC) day via
faucets, so one huge server can't drain the whole network's treasury by
itself. Resets automatically at UTC midnight -- each day gets its own
Redis key with a TTL, so old days clean themselves up instead of piling
up forever.

The cap itself scales with server size (see config.py's
REGIONAL_DAILY_QUOTA* docstring) instead of being one flat number for
every server -- a 500-member server and a 10-member server used to share
the exact same daily allowance, so the big one hit its cap in minutes
while the small one barely felt it. This module has no Discord client of
its own to ask how big a guild is, so it relies on remember_guild_size()
below, called opportunistically by economy/commands.py whenever a
command already has `interaction.guild` in hand.
"""
import datetime

from . import atomic
from .config import (
    REGIONAL_DAILY_QUOTA,
    REGIONAL_DAILY_QUOTA_PER_MEMBER,
    REGIONAL_DAILY_QUOTA_MAX,
    REGIONAL_DAILY_QUOTA_DEFAULT_MEMBERS,
)


def _quota_key(guild_id: int) -> str:
    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    return f"economy:quota:{guild_id}:{today}"


def _member_count_key(guild_id: int) -> str:
    return f"economy:guild_members:{guild_id}"


async def remember_guild_size(redis_client, guild_id: int, member_count: int) -> None:
    """Best-effort cache of a guild's member count with a day-long TTL --
    just fresh enough for the daily quota cap below without needing a
    dedicated background job. Safe to call as often as convenient; a
    stale or missing value just means today's cap fell back to
    REGIONAL_DAILY_QUOTA_DEFAULT_MEMBERS instead of the real headcount."""
    if member_count and member_count > 0:
        await redis_client.set(_member_count_key(guild_id), member_count, ex=24 * 3600)


async def _quota_cap(redis_client, guild_id: int) -> int:
    raw = await redis_client.get(_member_count_key(guild_id))
    member_count = int(atomic.to_str(raw)) if raw else REGIONAL_DAILY_QUOTA_DEFAULT_MEMBERS
    cap = REGIONAL_DAILY_QUOTA + member_count * REGIONAL_DAILY_QUOTA_PER_MEMBER
    return min(REGIONAL_DAILY_QUOTA_MAX, cap)


async def try_consume_quota(redis_client, guild_id: int, amount: int) -> bool:
    """Returns True (and reserves `amount` of today's quota) if this
    guild has enough of its daily allowance left; False if a faucet
    payout here would blow through today's cap for this server."""
    key = _quota_key(guild_id)
    async with atomic.lock_for(key):
        if not await redis_client.exists(key):
            cap = await _quota_cap(redis_client, guild_id)
            await redis_client.set(key, cap, ex=atomic.seconds_until_utc_midnight())
        return await atomic.try_debit(redis_client, key, amount)


async def get_quota_remaining(redis_client, guild_id: int) -> int:
    key = _quota_key(guild_id)
    if not await redis_client.exists(key):
        return await _quota_cap(redis_client, guild_id)
    return await atomic.get_int(redis_client, key, default=await _quota_cap(redis_client, guild_id))
