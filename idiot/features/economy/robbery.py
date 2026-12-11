"""/rob: attempt to steal from another player's wallet, with a real
chance of getting caught and fined instead. A successful rob is purely a
wallet-to-wallet transfer (see wallet.transfer) -- coins never touch the
treasury on success. A FAILED rob is the one place robbery interacts
with the treasury: the fine is a sink, same as any other sink in this
package.
"""
import random
from dataclasses import dataclass

from . import wallet, treasury
from .config import (
    ROB_SUCCESS_CHANCE,
    ROB_MAX_STEAL_FRACTION,
    ROB_FAILURE_FINE_FRACTION,
    ROB_COOLDOWN_SECONDS,
    ROB_MIN_VICTIM_BALANCE,
    ROB_SUCCESS_CHANCE_CAP,
)


@dataclass
class RobResult:
    outcome: str  # "self", "cooldown", "victim_too_poor", "success", "failure"
    amount: int = 0  # stolen (success) or fined (failure); 0 for a fine-free failure
    cooldown_remaining: int = 0


def _cooldown_key(user_id: int) -> str:
    return f"economy:cooldown:rob:{user_id}"


async def peek_cooldown(redis_client, user_id: int) -> int | None:
    """Read-only cooldown check, no side effect -- lets a caller (see
    economy/commands.py's `/rob`, which needs to check this BEFORE
    deciding whether to run the pets/ defense check) look without
    starting the cooldown itself. Returns None if there's no cooldown
    active right now."""
    ttl = await redis_client.ttl(_cooldown_key(user_id))
    return ttl if ttl and ttl > 0 else None


async def start_cooldown(redis_client, user_id: int) -> None:
    """Starts the same cooldown attempt_robbery() would have started --
    exposed separately so a caller that short-circuits BEFORE calling
    attempt_robbery() (again, the pets/ defense check in `/rob`) can
    still make sure the attacker doesn't just immediately try again."""
    await redis_client.set(_cooldown_key(user_id), "1", ex=ROB_COOLDOWN_SECONDS)


async def attempt_robbery(redis_client, robber_id: int, victim_id: int, success_chance_bonus: float = 0.0) -> RobResult:
    if robber_id == victim_id:
        return RobResult(outcome="self")

    cooldown_key = _cooldown_key(robber_id)
    ttl = await redis_client.ttl(cooldown_key)
    if ttl and ttl > 0:
        return RobResult(outcome="cooldown", cooldown_remaining=ttl)

    victim_balance = await wallet.get_balance(redis_client, victim_id)
    if victim_balance < ROB_MIN_VICTIM_BALANCE:
        return RobResult(outcome="victim_too_poor")

    # The cooldown starts on the attempt itself, win or lose -- otherwise
    # a failed rob would be free to immediately retry, defeating the
    # point of having a cooldown at all.
    await redis_client.set(cooldown_key, "1", ex=ROB_COOLDOWN_SECONDS)

    success_chance = min(ROB_SUCCESS_CHANCE_CAP, ROB_SUCCESS_CHANCE + max(0.0, success_chance_bonus))
    if random.random() < success_chance:
        steal_amount = max(1, int(victim_balance * random.uniform(0.05, ROB_MAX_STEAL_FRACTION)))
        moved = await wallet.transfer(redis_client, victim_id, robber_id, steal_amount)
        if not moved:
            # The victim's balance changed between our read above and the
            # actual transfer (e.g. they spent it a split second ago) --
            # rare, and simplest to just treat as a whiff rather than
            # erroring out on the interaction.
            return RobResult(outcome="victim_too_poor")
        return RobResult(outcome="success", amount=steal_amount)

    robber_balance = await wallet.get_balance(redis_client, robber_id)
    fine = min(robber_balance, max(1, int(robber_balance * ROB_FAILURE_FINE_FRACTION)))
    if fine > 0:
        debited = await wallet.debit_wallet(redis_client, robber_id, fine)
        if debited:
            await treasury.deposit_to_treasury(redis_client, fine)
        else:
            fine = 0
    return RobResult(outcome="failure", amount=fine)
