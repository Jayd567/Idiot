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
