"""Two-tier item economy. Tier one, buy_from_shop() below: every item in
items.py has a fixed price, and buying it fresh straight from the bot is
a plain wallet -> treasury sink (same shape as a /crime fine), the ONLY
way a brand new item ever enters circulation. Tier two, everything else
in this file: once someone owns a copy, it's freely resellable
peer-to-peer at whatever price the seller wants -- a global Redis order
book, cross-server, Idiot never touching that second price.

Listings are claimed atomically within this process (see atomic.py's
module docstring on the single-process locking model this whole package
relies on): a buyer's purchase locks and deletes the listing before
payment happens, so a listing can never be sold twice.
"""
import time
import uuid

from . import atomic, wallet, inventory, taxes, treasury
from .items import CRATE_TIERS, get_item
from .config import ITEM_BUYBACK_FRACTION


async def buy_from_shop(redis_client, buyer_id: int, item_id: str, qty: int, guild_id: int) -> dict | None:
    """The one and only way a new item comes into existence in someone's
    inventory: pay the catalog's fixed price straight to the treasury.
    Returns a small result dict on success, or None if the item id is
    unknown, qty isn't positive, or the buyer can't afford it."""
    item = get_item(item_id)
    if item is None or not item.buyable or qty <= 0:
        return None
    total_price = item.price * qty
    paid = await wallet.debit_wallet(redis_client, buyer_id, total_price)
    if not paid:
        return None
    await treasury.deposit_to_treasury(redis_client, total_price)
    await inventory.add_item(redis_client, buyer_id, item_id, qty)
    return {"item_id": item_id, "qty": qty, "total_price": total_price}


async def sell_to_shop(redis_client, seller_id: int, item_id: str, qty: int, guild_id: int) -> dict | None:
    """The liquidation floor that was missing: peer resale below
    (create_listing/buy_listing) only works if another player actually
    wants what you're selling, so an item nobody's buying used to just
    sit dead in an inventory forever. This sells straight back to the bot
    for ITEM_BUYBACK_FRACTION of the catalog price -- treasury -> wallet,
    the exact reverse of buy_from_shop's wallet -> treasury, so the
    fixed-supply invariant still holds. Deliberately worse than the
    resale market should ever be (a flat fraction, no haggling), so it's
    always the fallback rather than the first move. Returns None if the
    item id is unknown, qty isn't positive, the seller doesn't own that
    many, or the treasury can't currently cover the payout."""
    item = get_item(item_id)
    # Crates go through /factory sell, whose price moves with supply.
    if item is None or qty <= 0 or item_id in CRATE_TIERS.values():
        return None
    taken = await inventory.remove_item(redis_client, seller_id, item_id, qty)
    if not taken:
        return None
    refund = int(item.price * qty * ITEM_BUYBACK_FRACTION)
    if refund > 0:
        withdrew = await treasury.withdraw_from_treasury(redis_client, refund)
        if not withdrew:
            # Treasury's dry right now -- hand the item back rather than
            # destroying it for a payout that never actually happened.
            await inventory.add_item(redis_client, seller_id, item_id, qty)
            return None
        await wallet.credit_wallet(redis_client, seller_id, refund)
    return {"item_id": item_id, "qty": qty, "refund": refund}

_LISTING_PREFIX = "economy:listing:"
_PRICE_INDEX_PREFIX = "economy:listings_by_item:"


def _listing_key(listing_id: str) -> str:
    return f"{_LISTING_PREFIX}{listing_id}"


def _price_index_key(item_id: str) -> str:
    return f"{_PRICE_INDEX_PREFIX}{item_id}"


def _decode_listing(raw: dict) -> dict:
    d = {atomic.to_str(k): atomic.to_str(v) for k, v in raw.items()}
    return {
        "seller_id": int(d["seller_id"]),
        "item_id": d["item_id"],
        "qty": int(d["qty"]),
        "price": int(d["price"]),
        "guild_id": int(d["guild_id"]),
        "created_at": float(d["created_at"]),
    }


async def create_listing(redis_client, seller_id: int, item_id: str, qty: int, price: int, guild_id: int) -> str | None:
    """Escrows `qty` of `item_id` out of the seller's inventory and lists
    it for `price` total coins (not per-unit -- the whole stack sells as
    one bundle). Returns the new listing id, or None if the seller
    doesn't actually own that many of the item."""
    if get_item(item_id) is None or qty <= 0 or price <= 0:
        return None
    taken = await inventory.remove_item(redis_client, seller_id, item_id, qty)
    if not taken:
        return None

    listing_id = uuid.uuid4().hex[:12]
    await redis_client.hset(_listing_key(listing_id), mapping={
        "seller_id": seller_id,
        "item_id": item_id,
        "qty": qty,
        "price": price,
        "guild_id": guild_id,
        "created_at": time.time(),
    })
    await redis_client.zadd(_price_index_key(item_id), {listing_id: price})
    return listing_id


async def get_listing(redis_client, listing_id: str) -> dict | None:
    raw = await redis_client.hgetall(_listing_key(listing_id))
    if not raw:
        return None
    return _decode_listing(raw)


async def list_cheapest(redis_client, item_id: str, limit: int = 10) -> list[dict]:
    """Cheapest-first listings for one item. Self-healing against any
    stale sorted-set entries left behind by a listing that's already
    been claimed (buy_listing removes the hash first and the price index
    second, so there's a brief window where the index can point at a
    gone listing) -- this just skips and prunes those rather than
    erroring."""
    candidate_ids = await redis_client.zrange(_price_index_key(item_id), 0, max(limit * 2 - 1, 0))
    results = []
    for raw_id in candidate_ids:
        listing_id = atomic.to_str(raw_id)
        listing = await get_listing(redis_client, listing_id)
        if listing is None:
            await redis_client.zrem(_price_index_key(item_id), raw_id)
            continue
        listing["listing_id"] = listing_id
        results.append(listing)
        if len(results) >= limit:
            break
    return results


async def cancel_listing(redis_client, seller_id: int, listing_id: str) -> bool:
    """Pulls a listing back and returns the escrowed item to the seller.
    Only the original seller can cancel their own listing."""
    key = _listing_key(listing_id)
    async with atomic.lock_for(key):
        listing = await get_listing(redis_client, listing_id)
        if listing is None or listing["seller_id"] != seller_id:
            return False
        await redis_client.delete(key)
        await redis_client.zrem(_price_index_key(listing["item_id"]), listing_id)
    await inventory.add_item(redis_client, seller_id, listing["item_id"], listing["qty"])
    return True


async def buy_listing(redis_client, buyer_id: int, listing_id: str, guild_id: int) -> dict | None:
    """Buys a listing outright. Returns a small result dict on success,
    or None if the listing is gone/already sold, belongs to the buyer,
    or the buyer can't afford it."""
    key = _listing_key(listing_id)
    async with atomic.lock_for(key):
        listing = await get_listing(redis_client, listing_id)
        if listing is None or listing["seller_id"] == buyer_id:
            return None
        # Claim it now, while still holding the lock, so no other buyer
        # can also see it as available -- this IS the sale point, even
        # though payment hasn't happened yet. See the rollback path
        # right below for what happens if payment then fails.
        await redis_client.delete(key)
        await redis_client.zrem(_price_index_key(listing["item_id"]), listing_id)

    paid = await wallet.debit_wallet(redis_client, buyer_id, listing["price"])
    if not paid:
        # The buyer's balance changed out from under them between
        # commands.py's earlier soft pre-check and now (rare). Give the
        # listing back to the seller rather than making an item vanish
        # with no coins ever changing hands. Best-effort recovery, not a
        # full transaction log -- fine for a fun bot economy, not
        # something you'd want for real money.
        await inventory.add_item(redis_client, listing["seller_id"], listing["item_id"], listing["qty"])
        return None

    net, tax = await taxes.apply_tax(redis_client, listing["seller_id"], listing["price"])
    await wallet.credit_wallet(redis_client, listing["seller_id"], net)
    if tax:
        await treasury.deposit_to_treasury(redis_client, tax)
    await inventory.add_item(redis_client, buyer_id, listing["item_id"], listing["qty"])

    return {
        "item_id": listing["item_id"],
        "qty": listing["qty"],
        "seller_id": listing["seller_id"],
        "price": listing["price"],
        "net_to_seller": net,
        "tax": tax,
    }
