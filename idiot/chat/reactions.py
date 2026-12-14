"""Rare, unprompted emoji reactions."""

import asyncio
import logging
import random
import time

import discord

from idiot import settings, spend
from idiot.chat.context import strip_mentions
from idiot.claude import create_message
from idiot.config import (
    CLAUDE_MODEL,
    REACT_CHANCE,
    REACT_COOLDOWN_SECONDS,
    REACT_EMOJI_POOL,
)

log = logging.getLogger("claude-bot")

_last_reaction_at: dict[int, float] = {}  # channel_id -> monotonic timestamp


def _pick_reaction_emoji(text: str, guild_id: int | None) -> str | None:
    """
    Blocking call: ask Claude to pick one emoji from REACT_EMOJI_POOL that
    fits the message, or decide it's not worth reacting to at all. Returns
    None on "not worth it" or any failure/ambiguous output — the caller
    treats None as "don't react".
    """
    prompt = (
        "A message just came through a Discord channel you're lurking in. "
        "You can silently drop ONE reaction emoji on it if something about "
        "it actually deserves a reaction — don't force it.\n\n"
        f'Message: "{text}"\n\n'
        f"Reply with exactly one emoji from this list: {' '.join(REACT_EMOJI_POOL)}\n"
        "Or reply with exactly: NONE\n"
        "No other text, no explanation."
    )
    try:
        response = create_message(
            "reaction",
            guild_id,
            model=CLAUDE_MODEL,
            max_tokens=5,
            temperature=0.7,
            messages=[{"role": "user", "content": prompt}],
        )
        text_out = "".join(
            block.text for block in response.content if block.type == "text"
        ).strip()
    except spend.CapReached:
        return None
    except Exception:
        log.exception("Reaction pick call failed")
        return None

    if text_out in REACT_EMOJI_POOL:
        return text_out
    return None


async def maybe_react(message: discord.Message) -> None:
    """Roll the dice on dropping an unprompted reaction. Stays quiet unless
    the roll hits, the channel is off cooldown, and Claude picks a real
    emoji rather than NONE."""
    guild_id = message.guild.id if message.guild else None
    if not settings.guild_get(guild_id, "reactions_enabled") or spend.cap_reached(guild_id, time.time()):
        return
    if random.random() > REACT_CHANCE:
        return

    now = time.monotonic()
    last = _last_reaction_at.get(message.channel.id, 0.0)
    if now - last < REACT_COOLDOWN_SECONDS:
        return

    text = strip_mentions(message.content)
    if not text:
        return  # nothing to react to (e.g. attachment-only message)

    emoji = await asyncio.to_thread(_pick_reaction_emoji, text, guild_id)
    if emoji is None:
        return

    try:
        await message.add_reaction(emoji)
        _last_reaction_at[message.channel.id] = now
    except discord.HTTPException:
        log.exception("Failed to add reaction")
