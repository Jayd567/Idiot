"""Pure logic for /coinflip -- a true 50/50, no discord.py, no Redis.
See config.py's COINFLIP_PAYOUT_MULTIPLIER for the one tunable (the
payout, never the coin itself)."""
import random


def flip(call: str) -> tuple[str, bool]:
    """`call` is "heads" or "tails". Returns (result, won)."""
    result = random.choice(["heads", "tails"])
    return result, result == call
