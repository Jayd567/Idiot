"""Tunables for /hunt, /dig, /farm. Reward amounts pay out through the
same treasury/quota/tax machinery /work and games/ use (games/payout.py),
scaled by economy's dynamic economy scalar at payout time like everything
else that earns coins. Loot TABLES themselves are structural content (like
economy/crime.py's CRIME_DEFINITIONS or games/trivia.py's question bank)
and live in each activity's own pure-logic file, not here.
"""
import os


def _int_env(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)))


# --- Hunting (Hunting Rifle -> /hunt) ---------------------------------

HUNT_COOLDOWN_SECONDS = _int_env("ACTIVITIES_HUNT_COOLDOWN_SECONDS", 20 * 60)
HUNT_VIEW_TIMEOUT_SECONDS = _int_env("ACTIVITIES_HUNT_TIMEOUT_SECONDS", 120)
# One spot per button -- everyone's spot outcome is decided the moment
# the game starts (same "decide up front, reveal on click" idiom as
# gambling/scratch.py), you only ever get to pick one.
HUNT_SPOT_COUNT = 6


# --- Digging (Shovel -> /dig) ------------------------------------------

DIG_COOLDOWN_SECONDS = _int_env("ACTIVITIES_DIG_COOLDOWN_SECONDS", 15 * 60)
DIG_VIEW_TIMEOUT_SECONDS = _int_env("ACTIVITIES_DIG_TIMEOUT_SECONDS", 120)
# A 3x3 grid, same shape as gambling/scratch.py's board, but you only
# ever pick ONE spot to dig (no need to match anything).
DIG_GRID_WIDTH = 3
DIG_GRID_HEIGHT = 3


# --- Farming (Farming Hoe -> /farm) -------------------------------------

FARM_COOLDOWN_SECONDS = _int_env("ACTIVITIES_FARM_COOLDOWN_SECONDS", 30 * 60)
FARM_VIEW_TIMEOUT_SECONDS = _int_env("ACTIVITIES_FARM_TIMEOUT_SECONDS", 300)
# Unlike hunting/digging's one-shot pick, farming lets you harvest every
# plot in the field (or cash out early) -- more plots, more total payout,
# reflecting that farming is the slow-and-steady option of the three.
FARM_GRID_WIDTH = 3
FARM_GRID_HEIGHT = 2
