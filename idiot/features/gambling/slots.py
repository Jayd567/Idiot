"""Pure logic for /slots -- three independent weighted reels. No
discord.py, no Redis. See config.py's SLOTS_SYMBOLS/SLOTS_PAIR_PAYOUT for
the payout table this evaluates against.
"""
import random

from .config import SLOTS_SYMBOLS, SLOTS_PAIR_PAYOUT

_SYMBOL_NAMES = list(SLOTS_SYMBOLS.keys())
_WEIGHTS = [SLOTS_SYMBOLS[s]["weight"] for s in _SYMBOL_NAMES]


def spin() -> tuple[str, str, str]:
    """Three independent draws (not "without replacement" -- each reel is
    its own independent weighted pick, same as a real slot machine, so
    three-of-a-kind on the rare symbols is possible but appropriately
    rare given their low weights)."""
    return tuple(random.choices(_SYMBOL_NAMES, weights=_WEIGHTS, k=3))


def evaluate(reels: tuple[str, str, str]) -> float:
    """Returns the TOTAL RETURN multiplier for this spin (0.0 = total
    loss, 1.0 = push/break-even, >1.0 = a win). Three matching pays that
    symbol's three_kind_payout; exactly two matching (any symbol, any
    positions) pays SLOTS_PAIR_PAYOUT; anything else is a total loss.
    """
    a, b, c = reels
    if a == b == c:
        return float(SLOTS_SYMBOLS[a]["three_kind_payout"])
    if a == b or b == c or a == c:
        return SLOTS_PAIR_PAYOUT
    return 0.0
