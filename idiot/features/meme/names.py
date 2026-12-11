"""Procedural coin naming: "Ron" + "Thought" = "RonThought". Names never
repeat across the bot's lifetime (tracked in meme:used_names), not just
against the currently-live 5 -- so old dead/retired coins never get
reused, keeping /meme's history unambiguous.
"""
import random

from .config import MEME_PREFIXES, MEME_SUFFIXES

USED_NAMES_KEY = "meme:used_names"
_MAX_RETRIES = 25


async def roll_name(redis_client) -> str:
    """Picks a random prefix+suffix combo not already in meme:used_names,
    retrying up to _MAX_RETRIES times. Falls back to appending a numeric
    counter if the whole prefix x suffix space is somehow exhausted (with
    18x18=324 combos and this feature retiring coins constantly, this
    fallback is expected to eventually trigger over the bot's lifetime --
    it's not a bug path, just the overflow valve)."""
    for _ in range(_MAX_RETRIES):
        candidate = random.choice(MEME_PREFIXES) + random.choice(MEME_SUFFIXES)
        added = await redis_client.sadd(USED_NAMES_KEY, candidate)
        if added:
            return candidate

    # Overflow valve: keep appending a counter until unique.
    base = random.choice(MEME_PREFIXES) + random.choice(MEME_SUFFIXES)
    counter = 2
    while True:
        candidate = f"{base}{counter}"
        added = await redis_client.sadd(USED_NAMES_KEY, candidate)
        if added:
            return candidate
        counter += 1
