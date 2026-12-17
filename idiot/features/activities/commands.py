"""Slash commands for /hunt, /dig, /farm. Same shape as games/commands.py:
this is the only file in activities/ that knows what a Discord
interaction is. Each command additionally gates on owning the matching
tool item (economy/items.py) before it'll even start -- that's the one
thing this package needs from economy/ beyond the shared Redis client
and games.payout's faucet path.
"""
import logging
import time

import discord
from discord import app_commands

from idiot.features.economy import atomic as economy_atomic
from idiot.features.economy import buffs as economy_buffs
from idiot.features.economy import inventory as economy_inventory
from idiot.features.economy.items import get_item, HUNTING_RIFLE, SHOVEL, FARMING_HOE
from .views import HuntView, DigView, FarmView
from .config import HUNT_COOLDOWN_SECONDS, DIG_COOLDOWN_SECONDS, FARM_COOLDOWN_SECONDS

try:
    from idiot.features.housing import store as housing_store
    from idiot.features.housing.config import GREENHOUSE_FARM_COOLDOWN
except Exception:
    housing_store = None

log = logging.getLogger("claude-bot")

# Same purpose as games/commands.py's _active_users -- one activity in
# flight per person at a time.
_active_users: set[int] = set()


def _cooldown_key(prefix: str, user_id: int) -> str:
    return f"activities:cooldown:{prefix}:{user_id}"


async def _check_cooldown(redis_client, prefix: str, user_id: int, seconds: int) -> int | None:
    key = _cooldown_key(prefix, user_id)
    ttl = await redis_client.ttl(key)
    if ttl and ttl > 0:
        return ttl
    await redis_client.set(key, "1", ex=await economy_buffs.cooldown_seconds(redis_client, user_id, seconds))
    return None


def _format_seconds(total_seconds: int) -> str:
    minutes, seconds = divmod(max(0, int(total_seconds)), 60)
    return f"{minutes}m {seconds}s" if minutes else f"{seconds}s"


async def _house_perks(redis_client, user_id: int):
    """What the player's house adds to /farm and /dig (greenhouse, toolshed,
    Robot Maid), or None without one."""
    if housing_store is None:
        return None
    return await housing_store.perks(redis_client, user_id, time.time())


def _release(user_id: int):
    _active_users.discard(user_id)


async def _require_tool(interaction: discord.Interaction, redis_client, item_id: str) -> bool:
    """Returns True (and lets the caller proceed) only if the user owns
    at least 1 of the required tool. Sends the "go buy one" message and
    returns False otherwise."""
    owned = await economy_inventory.get_inventory(redis_client, interaction.user.id)
    if owned.get(item_id, 0) >= 1:
        return True
    item = get_item(item_id)
    await interaction.followup.send(
        f"You need a {item.emoji} **{item.name}** for this -- buy one with `/shop buy {item_id}` "
        f"(**{item.price:,}** coins)."
    )
    return False


# --- /hunt -----------------------------------------------------------------

@app_commands.command(name="hunt", description="Go hunting for coins (requires a Hunting Rifle)")
async def hunt_cmd(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if interaction.user.id in _active_users:
        await interaction.response.send_message("Finish your current activity first.")
        return

    await interaction.response.defer()
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send("Activities aren't set up on this bot right now (Redis isn't installed/configured).")
        return

    if not await _require_tool(interaction, redis_client, HUNTING_RIFLE):
        return

    remaining = await _check_cooldown(redis_client, "hunt", interaction.user.id, HUNT_COOLDOWN_SECONDS)
    if remaining is not None:
        await interaction.followup.send(f"Still resting up. Try again in {_format_seconds(remaining)}.")
        return

    view = HuntView(
        owner_id=interaction.user.id,
        redis_client=redis_client,
        guild_id=interaction.guild.id,
        on_finish=lambda: _release(interaction.user.id),
    )
    _active_users.add(interaction.user.id)
    message = await interaction.followup.send(embed=view.embed(), view=view)
    view.message = message


# --- /dig --------------------------------------------------------------

@app_commands.command(name="dig", description="Go digging for coins (requires a Shovel)")
async def dig_cmd(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if interaction.user.id in _active_users:
        await interaction.response.send_message("Finish your current activity first.")
        return

    await interaction.response.defer()
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send("Activities aren't set up on this bot right now (Redis isn't installed/configured).")
        return

    if not await _require_tool(interaction, redis_client, SHOVEL):
        return

    perks = await _house_perks(redis_client, interaction.user.id)
    remaining = await _check_cooldown(redis_client, "dig", interaction.user.id, DIG_COOLDOWN_SECONDS)
    if remaining is not None:
        await interaction.followup.send(f"Still resting up. Try again in {_format_seconds(remaining)}.")
        return

    view = DigView(
        owner_id=interaction.user.id,
        redis_client=redis_client,
        guild_id=interaction.guild.id,
        on_finish=lambda: _release(interaction.user.id),
        perks=perks,
    )
    _active_users.add(interaction.user.id)
    message = await interaction.followup.send(embed=view.embed(), view=view)
    view.message = message


# --- /farm -----------------------------------------------------------------

@app_commands.command(name="farm", description="Go farming for coins (requires a Farming Hoe)")
async def farm_cmd(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.")
        return
    if interaction.user.id in _active_users:
        await interaction.response.send_message("Finish your current activity first.")
        return

    await interaction.response.defer()
    redis_client = await economy_atomic.get_redis()
    if redis_client is None:
        await interaction.followup.send("Activities aren't set up on this bot right now (Redis isn't installed/configured).")
        return

    if not await _require_tool(interaction, redis_client, FARMING_HOE):
        return

    perks = await _house_perks(redis_client, interaction.user.id)
    cooldown = GREENHOUSE_FARM_COOLDOWN if perks and perks.greenhouse else FARM_COOLDOWN_SECONDS
    remaining = await _check_cooldown(redis_client, "farm", interaction.user.id, cooldown)
    if remaining is not None:
        await interaction.followup.send(f"Still resting up. Try again in {_format_seconds(remaining)}.")
        return

    view = FarmView(
        owner_id=interaction.user.id,
        redis_client=redis_client,
        guild_id=interaction.guild.id,
        on_finish=lambda: _release(interaction.user.id),
        perks=perks,
    )
    _active_users.add(interaction.user.id)
    message = await interaction.followup.send(embed=view.embed(), view=view)
    view.message = message


def register(tree: app_commands.CommandTree) -> None:
    """Call once, right after creating the CommandTree and before the
    first tree.sync() -- same integration point as economy.commands/
    games.commands/gambling.commands."""
    tree.add_command(hunt_cmd)
    tree.add_command(dig_cmd)
    tree.add_command(farm_cmd)
