"""Fines for getting caught: /crime, /rob, and pet maulings.

A fine is a percent of everything the player owns, or a flat minimum if
that's bigger. It comes out of their wallet, then their bank, then pushes
their wallet below zero. Being below zero is what "in debt" means.

The full fine always goes to the treasury. A negative wallet cancels out the
part nobody had, so the total supply of coins doesn't change.
"""
from dataclasses import dataclass

from . import bank, treasury, wallet


@dataclass(frozen=True)
class Fine:
    amount: int
    debt: int  # how far below zero the player is now, or 0


async def get_debt(redis_client, user_id: int) -> int:
    return max(0, -await wallet.get_balance(redis_client, user_id))


async def _net_worth(redis_client, user_id: int) -> float:
    # Imported here because crypto/ and meme/ import economy/.
    from idiot.features.crypto import portfolio as crypto
    from idiot.features.meme import portfolio as meme

    return (
        await wallet.get_balance(redis_client, user_id)
        + await bank.get_balance(redis_client, user_id)
        + await crypto.get_total_value(redis_client, user_id)
        + await meme.get_total_value(redis_client, user_id)
    )


async def charge(redis_client, user_id: int, fraction: float, minimum: int) -> Fine:
    worth = await _net_worth(redis_client, user_id)
    amount = max(minimum, int(worth * fraction))

    missing = amount - max(0, await wallet.get_balance(redis_client, user_id))
    if missing > 0:
        await bank.withdraw_up_to(redis_client, user_id, missing)
    await wallet.force_debit(redis_client, user_id, amount)
    await treasury.deposit_to_treasury(redis_client, amount)
    return Fine(amount, await get_debt(redis_client, user_id))
