"""Per-user item inventories -- a simple Redis hash per user, item id ->
quantity owned. No AI, no fanciness, just counts backing the market in
market.py.
"""
from . import atomic


def _inventory_key(user_id: int) -> str:
    return f"economy:inventory:{user_id}"


async def get_inventory(redis_client, user_id: int) -> dict[str, int]:
    raw = await redis_client.hgetall(_inventory_key(user_id))
    return {atomic.to_str(k): int(atomic.to_str(v)) for k, v in raw.items()}


async def add_item(redis_client, user_id: int, item_id: str, qty: int) -> None:
    if qty <= 0:
        return
    async with atomic.lock_for(_inventory_key(user_id)):
        await redis_client.hincrby(_inventory_key(user_id), item_id, qty)


async def remove_item(redis_client, user_id: int, item_id: str, qty: int) -> bool:
    """Atomic (within this process) check-then-decrement, same pattern as
    a wallet debit: fails without changing anything if the user doesn't
    own at least `qty` of that item."""
    if qty <= 0:
        return False
    key = _inventory_key(user_id)
    async with atomic.lock_for(key):
        current = int(atomic.to_str(await redis_client.hget(key, item_id) or b"0"))
        if current < qty:
            return False
        remaining = current - qty
        if remaining == 0:
            await redis_client.hdel(key, item_id)
        else:
            await redis_client.hset(key, item_id, remaining)
        return True
