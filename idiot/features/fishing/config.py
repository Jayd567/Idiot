"""Tunables for /fish. Rarity odds, prices and sizes are game content and
live in rules.py."""
import os


def _int_env(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)))


def _float_env(name: str, default: float) -> float:
    return float(os.environ.get(name, str(default)))


CAST_COOLDOWN_SECONDS = _int_env("FISHING_CAST_COOLDOWN_SECONDS", 10)
# Past this many casts in an hour the fish get wary and start ignoring the bait.
WARY_AFTER_CASTS = _int_env("FISHING_WARY_AFTER_CASTS", 90)
KEEPNET_SIZE = _int_env("FISHING_KEEPNET_SIZE", 200)
NEW_FISH_BONUS = _int_env("FISHING_NEW_FISH_BONUS", 50)
GOLDEN_ODDS = _int_env("FISHING_GOLDEN_ODDS", 10_000)  # one in this many catches

# Messages in bottles (see bottles.py).
BOTTLE_ODDS = _int_env("FISHING_BOTTLE_ODDS", 300)  # one cast in this many finds a bottle
NOTE_MAX = _int_env("FISHING_NOTE_MAX", 200)
NOTES_PER_PLAYER = _int_env("FISHING_NOTES_PER_PLAYER", 3)  # waiting in one server at once
NOTE_DAYS = _int_env("FISHING_NOTE_DAYS", 30)

# Fishing buddies: one landed fish in this many brings one along (once per player).
JERRY_ODDS = _int_env("FISHING_JERRY_ODDS", 10_000)
GOLDEN_JERRY_ODDS = _int_env("FISHING_GOLDEN_JERRY_ODDS", 100_000)

# Waters open at this many Fish O' Pedia species (see data.WATERS).
WATER_UNLOCKS = {
    "rivers": 0,
    "coast": 0,
    "tropical": _int_env("FISHING_UNLOCK_TROPICAL", 25),
    "reef": _int_env("FISHING_UNLOCK_REEF", 50),
    "ocean": _int_env("FISHING_UNLOCK_OCEAN", 100),
    "deep": _int_env("FISHING_UNLOCK_DEEP", 200),
}
