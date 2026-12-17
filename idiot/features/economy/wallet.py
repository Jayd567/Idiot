"""Per-user wallet balances -- the player-facing side of the fixed-supply
economy. Every wallet credit here must be matched by a treasury/vault
debit (a faucet payout, or coins releasing from an escrowed market
listing) somewhere else in this package, and every wallet debit must be
matched by a treasury credit or another wallet's credit (a sink, a tax,
or a transfer). See treasury.py's module docstring for the exact
invariant this whole package maintains.
"""
from . import atomic, hot

LEADERBOARD_KEY = "economy:leaderboard"


def _wallet_key(user_id: int) -> str:
    return f"economy:wallet:{user_id}"


async def get_balance(redis_client, user_id: int) -> int:
    return await atomic.get_int(redis_client, _wallet_key(user_id))


async def _sync_leaderboard(redis_client, user_id: int) -> None:
    """Keeps a Redis sorted set of every wallet with a positive balance,
    purely so /richest can read the top N in one call instead of
    scanning every wallet key. Best-effort bookkeeping, not part of the
    currency-conservation invariant -- if this silently fell out of sync
    somehow, nothing about anyone's actual balance would be affected."""
    balance = await get_balance(redis_client, user_id)
    if balance > 0:
        await redis_client.zadd(LEADERBOARD_KEY, {str(user_id): balance})
    else:
        await redis_client.zrem(LEADERBOARD_KEY, str(user_id))


async def get_leaderboard(redis_client, limit: int = 10) -> list[tuple[int, int]]:
    raw = await redis_client.zrevrange(LEADERBOARD_KEY, 0, limit - 1, withscores=True)
    return [(int(atomic.to_str(member)), int(score)) for member, score in raw]


async def credit_wallet(redis_client, user_id: int, amount: int) -> None:
    async with atomic.lock_for(_wallet_key(user_id)):
        await atomic.credit(redis_client, _wallet_key(user_id), amount)
        await _sync_leaderboard(redis_client, user_id)


async def debit_wallet(redis_client, user_id: int, amount: int) -> bool:
    async with atomic.lock_for(_wallet_key(user_id)):
        debited = await atomic.try_debit(redis_client, _wallet_key(user_id), amount)
        if debited:
            await hot.after_debit(redis_client, user_id, amount)
            await _sync_leaderboard(redis_client, user_id)
        return debited


async def force_debit(redis_client, user_id: int, amount: int) -> None:
    """Like debit_wallet, but allowed to take the wallet below zero. Only
    for fines (see fines.py)."""
    async with atomic.lock_for(_wallet_key(user_id)):
        balance = await get_balance(redis_client, user_id)
        await redis_client.set(_wallet_key(user_id), balance - amount)
        await hot.after_debit(redis_client, user_id, amount)
        await _sync_leaderboard(redis_client, user_id)


async def transfer(redis_client, from_user_id: int, to_user_id: int, amount: int, all_hot: bool = False) -> bool:
    """A player-to-player move (e.g. /pay, or a successful /rob) -- never
    touches the treasury, coins just change hands. Locks both wallets in
    a fixed order (lowest user id first) regardless of who's paying whom,
    so two simultaneous transfers between the same two people can never
    deadlock waiting on each other's locks.

    `all_hot` makes the whole amount hot money for the receiver (a
    successful /rob); otherwise only the sender's hot share stays hot."""
    if amount <= 0:
        return False
    first_id, second_id = sorted((from_user_id, to_user_id))
    async with atomic.lock_for(_wallet_key(first_id)):
        async with atomic.lock_for(_wallet_key(second_id)):
            debited = await atomic.try_debit(redis_client, _wallet_key(from_user_id), amount)
            if not debited:
                return False
            await atomic.credit(redis_client, _wallet_key(to_user_id), amount)
            # Hot coins stay hot in the new wallet, or /pay would clean them.
            hot_share = await hot.after_debit(redis_client, from_user_id, amount)
            await hot.add(redis_client, to_user_id, amount if all_hot else hot_share)
            await _sync_leaderboard(redis_client, from_user_id)
            await _sync_leaderboard(redis_client, to_user_id)
            return True
