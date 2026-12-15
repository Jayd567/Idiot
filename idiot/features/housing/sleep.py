"""/house sleep: ten minutes asleep at home, then an hour of being Rested
(/hunt, /dig and /farm pay more). While you're asleep the only commands
that work are /house ones, so you can check on things or wake up early,
which skips the bonus."""
import time

import discord

from idiot.features.economy import atomic, buffs

from . import store
from .config import RESTED_BONUS, RESTED_SECONDS, SLEEP_EVERY_SECONDS, SLEEP_SECONDS
from .store import Refused


def _asleep_key(user_id: int) -> str:
    return f"housing:asleep:{user_id}"


def _slept_key(user_id: int) -> str:
    return f"housing:slept:{user_id}"


async def start(redis_client, user_id: int, now: float) -> float:
    """Goes to sleep. Returns when you wake up."""
    if await store.get(redis_client, user_id, now) is None:
        raise Refused("You need a house to sleep in. Buy one with /house buy.")
    wait = await redis_client.ttl(_slept_key(user_id))
    if wait and wait > 0:
        hours, rest = divmod(wait, 3_600)
        raise Refused(f"You're not tired yet. You can sleep again in {hours}h {rest // 60}m.")
    wake_at = now + SLEEP_SECONDS
    await redis_client.set(_asleep_key(user_id), str(wake_at), ex=SLEEP_SECONDS)
    await redis_client.set(_slept_key(user_id), "1", ex=SLEEP_EVERY_SECONDS)
    await buffs.set_rested(redis_client, user_id, RESTED_BONUS, wake_at, wake_at + RESTED_SECONDS)
    return wake_at


async def asleep_for(redis_client, user_id: int, now: float) -> int:
    raw = await redis_client.get(_asleep_key(user_id))
    return max(0, round(float(atomic.to_str(raw)) - now)) if raw else 0


async def wake(redis_client, user_id: int) -> None:
    if not await redis_client.delete(_asleep_key(user_id)):
        raise Refused("You're not asleep.")
    await buffs.clear_rested(redis_client, user_id)


async def _redis():
    return await atomic.get_redis()


async def check(interaction: discord.Interaction) -> bool:
    """Runs before every slash command (see idiot/client.py)."""
    command = interaction.command
    if command is None:
        return True
    root = command.root_parent or command
    if root.name == "house":
        return True
    redis_client = await _redis()
    if redis_client is None:
        return True
    left = await asleep_for(redis_client, interaction.user.id, time.time())
    if not left:
        return True
    minutes, seconds = divmod(left, 60)
    await interaction.response.send_message(
        f"💤 You're asleep for another {minutes}m {seconds}s. `/house wake` gets you up early, "
        f"but you won't be Rested.", ephemeral=True)
    return False
