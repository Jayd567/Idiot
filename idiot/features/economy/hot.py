"""Hot money: coins won from /crime or /rob that /bank won't take.

Each wallet carries a hot total next to its balance. Wins from crime add to
it; every wallet debit takes from it first (wallet.py calls spend() inside
its own lock), and a transfer hands the hot share on to whoever receives it,
so paying a friend doesn't clean anything. The only way to get rid of hot
money is to spend it. The house safe (housing/) keeps its own hot share for
the same reason.

The stored number can drift above the wallet balance (a fine taking the
wallet negative, say), so get() always clamps it to what's actually there.
"""
from . import atomic


def _hot_key(user_id: int) -> str:
    return f"economy:hot:{user_id}"


async def _stored(redis_client, user_id: int) -> int:
    return max(0, await atomic.get_int(redis_client, _hot_key(user_id)))


async def get(redis_client, user_id: int) -> int:
    balance = await atomic.get_int(redis_client, f"economy:wallet:{user_id}")
    return max(0, min(await _stored(redis_client, user_id), balance))


async def bankable(redis_client, user_id: int) -> int:
    balance = await atomic.get_int(redis_client, f"economy:wallet:{user_id}")
    return max(0, balance - await get(redis_client, user_id))


async def add(redis_client, user_id: int, amount: int) -> None:
    if amount > 0:
        await redis_client.incrby(_hot_key(user_id), amount)


async def after_debit(redis_client, user_id: int, amount: int) -> int:
    """Call right after `amount` left the wallet, under the wallet's lock.
    Takes the hot coins out first and returns how many of the `amount` were
    hot. Also pulls the stored total back down to the new balance, so a
    later credit can't revive hot coins that were already gone."""
    stored = await _stored(redis_client, user_id)
    if not stored:
        return 0
    balance_after = await atomic.get_int(redis_client, f"economy:wallet:{user_id}")
    before = min(stored, max(0, balance_after + amount))
    taken = min(before, max(0, amount))
    remaining = max(0, min(before - taken, balance_after))
    if remaining:
        await redis_client.set(_hot_key(user_id), remaining)
    else:
        await redis_client.delete(_hot_key(user_id))
    return taken
