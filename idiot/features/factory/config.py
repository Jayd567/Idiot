"""Tunables for /factory and /monopoly. Sizes and shift kinds are game
content and live in shifts.py; these are the knobs around them.
"""
import os


def _int_env(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)))


def _float_env(name: str, default: float) -> float:
    return float(os.environ.get(name, str(default)))


# A repair costs this share of what the shift cost, but never less than REPAIR_MIN.
REPAIR_FRACTION = _float_env("FACTORY_REPAIR_FRACTION", 0.10)
REPAIR_MIN = _int_env("FACTORY_REPAIR_MIN", 100)

# Chance that /dig, /farm or /hunt also turns up a building material.
MATERIAL_DROP_CHANCE = _float_env("FACTORY_MATERIAL_DROP_CHANCE", 0.15)

# Coins of crates it takes to move the price. One Large factory's 8 hour
# shift sold at once knocks it down about 10%.
MARKET_DEPTH = _float_env("FACTORY_MARKET_DEPTH", 130_000)
MARKET_HALF_LIFE_SECONDS = _int_env("FACTORY_MARKET_HALF_LIFE_SECONDS", 2 * 3600)

NAME_MAX = _int_env("FACTORY_NAME_MAX", 32)

MONOPOLY_BONUS = _float_env("FACTORY_MONOPOLY_BONUS", 1.15)
MONOPOLY_DEPTH_FACTOR = _float_env("FACTORY_MONOPOLY_DEPTH_FACTOR", 1.5)
MONOPOLY_MIN_ACCOUNT_DAYS = _int_env("FACTORY_MONOPOLY_MIN_ACCOUNT_DAYS", 21)
MONOPOLY_MIN_MEMBER_DAYS = _int_env("FACTORY_MONOPOLY_MIN_MEMBER_DAYS", 7)
MONOPOLY_COOLDOWN_SECONDS = _int_env("FACTORY_MONOPOLY_COOLDOWN_SECONDS", 3 * 86400)
MONOPOLY_IDLE_SECONDS = _int_env("FACTORY_MONOPOLY_IDLE_SECONDS", 7 * 86400)
