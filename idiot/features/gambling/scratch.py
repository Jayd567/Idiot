"""Pure logic for /scratch -- a hidden 3x3 grid, no discord.py, no Redis.
See config.py's SCRATCH_SYMBOLS for the payout table this evaluates
against.
"""
import random

from .config import SCRATCH_SYMBOLS

_SYMBOL_NAMES = list(SCRATCH_SYMBOLS.keys())
_WEIGHTS = [SCRATCH_SYMBOLS[s]["weight"] for s in _SYMBOL_NAMES]

GRID_SIZE = 9  # a 3x3 board, indices 0-8 (row-major)


def generate_grid() -> list[str]:
    """The whole ticket's 9 symbols, decided up front -- like a real
    scratch card already has its values printed under the foil before
    anyone scratches anything. Each cell is an independent weighted
    draw, same distribution as a slots reel."""
    return random.choices(_SYMBOL_NAMES, weights=_WEIGHTS, k=GRID_SIZE)


def evaluate(picked_symbols: list[str]) -> float:
    """`picked_symbols` are the (exactly 3) cells the player actually
    chose to reveal. Returns the TOTAL RETURN multiplier: 0.0 unless all
    three match, in which case it's that symbol's own payout. No partial
    credit for two-of-three, unlike slots' pair push."""
    if len(picked_symbols) != 3:
        raise ValueError("evaluate() expects exactly 3 revealed symbols")
    a, b, c = picked_symbols
    if a == b == c:
        return float(SCRATCH_SYMBOLS[a]["payout"])
    return 0.0
