"""Where crates are sold: pretend buyers run by the bot, with a price that
dips when a lot is sold at once and drifts back over a couple of hours.

The dip uses the same pressure maths as the crypto and meme markets
(economy/price_impact.py). Nothing ticks the price, so the fade is caught
up whenever someone looks at it.
"""
import math

from idiot.features.economy import atomic, inventory, payout_log, price_impact
from idiot.features.economy.items import CRATE_TIERS
from idiot.features.games import payout

from .config import MARKET_DEPTH, MARKET_HALF_LIFE_SECONDS
from .shifts import TIER_VALUE

MARKET = "factory"
SYMBOL = "crate"
_FADED_AT_KEY = "factory:pressure_faded_at"
_LOCK = "factory:market"


async def _catch_up(redis_client, now: float) -> float:
    """Fades the pressure up to `now` and returns the price factor. Call holding _LOCK."""
    raw = await redis_client.get(_FADED_AT_KEY)
    if raw is not None:
        elapsed = now - float(atomic.to_str(raw))
        if elapsed > 0:
            await price_impact.fade(redis_client, MARKET, SYMBOL, elapsed, MARKET_HALF_LIFE_SECONDS)
    await redis_client.set(_FADED_AT_KEY, str(now))
    return await price_impact.multiplier(redis_client, MARKET, SYMBOL)


async def price_factor(redis_client, now: float) -> float:
    async with atomic.lock_for(_LOCK):
        return await _catch_up(redis_client, now)


def _leg(tier: int, factor: float, depth: float) -> price_impact.Leg:
    return price_impact.Leg(SYMBOL, 1, TIER_VALUE[tier] * factor, depth, math.inf)


async def owned_crates(redis_client, user_id: int) -> dict[int, int]:
    held = await inventory.get_inventory(redis_client, user_id)
    return {tier: held[item_id] for tier, item_id in CRATE_TIERS.items() if held.get(item_id, 0) > 0}


async def sell(redis_client, user_id: int, guild_id: int, crates: dict[int, int], now: float,
               depth: float = MARKET_DEPTH) -> int:
    """Sells crates from the player's inventory and returns the coins paid.
    Crates the player doesn't own are skipped. If the treasury or the
    server's daily quota can't pay, the crates stay in the inventory."""
    paid = 0
    async with atomic.lock_for(_LOCK):
        for tier, wanted in sorted(crates.items(), reverse=True):
            held = (await owned_crates(redis_client, user_id)).get(tier, 0)
            count = min(wanted, held)
            if count <= 0:
                continue
            factor = await _catch_up(redis_client, now)
            leg = _leg(tier, factor, depth)
            value = int(price_impact.trade_value([leg], count, "sell"))
            if value < 1 or not await inventory.remove_item(redis_client, user_id, CRATE_TIERS[tier], count):
                continue
            coins = await payout.pay_out(redis_client, user_id, guild_id, value)
            if not coins:
                await inventory.add_item(redis_client, user_id, CRATE_TIERS[tier], count)
                break
            await price_impact.apply_trade(redis_client, MARKET, user_id, [leg], count, "sell")
            await payout_log.record(redis_client, coins, now)
            paid += coins
    return paid


async def quote(redis_client, crates: dict[int, int], now: float, depth: float = MARKET_DEPTH) -> int:
    """Roughly what selling these crates would pay right now, before the economy scaling."""
    factor = await price_factor(redis_client, now)
    return sum(int(price_impact.trade_value([_leg(tier, factor, depth)], count, "sell")) for tier, count in crates.items())


def trend_text(factor: float) -> str:
    """The going rate for a ★★ crate, e.g. "9 each (↓ 8%)"."""
    each = round(TIER_VALUE[2] * factor)
    change = round((factor - 1) * 100)
    if change == 0:
        return f"{each} each (steady)"
    return f"{each} each ({'↑' if change > 0 else '↓'} {abs(change)}%)"
