"""Supply and demand: how trades move prices. Shared by crypto/ and meme/.

Each coin has a "pressure", pushed up by buys and down by sells:

    market price = random-walk price * e^pressure

Trading D coins moves pressure by D / depth, so a deeper market is harder to
move. You pay the average price along the way, which means buying and selling
straight back returns exactly what you spent. Paying the old price instead
would be free money. Pressure fades over time, so pumps don't last.
"""

import contextlib
import math
import time
from dataclasses import dataclass

import discord

from . import atomic

# How far one player can push one coin, per direction, per clock hour.
_SECONDS_PER_HOUR = 3600

# Trades that move the price at least this much get announced.
WHALE_ALERT_MOVE = 0.10


@dataclass(frozen=True)
class Leg:
    """One coin within a trade. An index trade has one leg per coin in it,
    because trading the index any other way would let you pump a cheap coin
    and cash out through the index."""

    symbol: str
    per_unit: float  # units of this coin in one unit of what's being traded
    price: float  # market price before the trade
    depth: float
    room: float  # how much further this player may push it this hour


def _pressure_key(market: str, symbol: str) -> str:
    return f"{market}:pressure:{symbol}"


def _used_key(market: str, user_id: int, symbol: str, side: str) -> str:
    hour = int(time.time() // _SECONDS_PER_HOUR)
    return f"{market}:impact_used:{user_id}:{symbol}:{side}:{hour}"


async def _get_float(redis_client, key: str) -> float:
    raw = await redis_client.get(key)
    return 0.0 if raw is None else float(atomic.to_str(raw))


async def multiplier(redis_client, market: str, symbol: str) -> float:
    """What to multiply the random-walk price by to get the market price."""
    return math.exp(await _get_float(redis_client, _pressure_key(market, symbol)))


async def room_left(redis_client, market: str, user_id: int, symbol: str, side: str, hourly_limit: float) -> float:
    used = await _get_float(redis_client, _used_key(market, user_id, symbol, side))
    return max(0.0, hourly_limit - used)


async def fade(redis_client, market: str, symbol: str, seconds: float, half_life: float) -> None:
    """Call once per price tick, holding the coin's price lock."""
    key = _pressure_key(market, symbol)
    pressure = await _get_float(redis_client, key)
    if pressure:
        await redis_client.set(key, str(pressure * 0.5 ** (seconds / half_life)))


async def clear(redis_client, market: str, symbol: str) -> None:
    await redis_client.delete(_pressure_key(market, symbol))


@contextlib.asynccontextmanager
async def hold_locks(keys):
    """Holds several price locks. Sorted, so two trades can't deadlock."""
    async with contextlib.AsyncExitStack() as stack:
        for key in sorted(keys):
            await stack.enter_async_context(atomic.lock_for(key))
        yield


# --- Trade math. `units` is always of the thing being traded. ---


def _move(leg: Leg, units: float, side: str) -> float:
    """How far (as a positive number) this trade pushes one leg's pressure."""
    size = units * leg.per_unit * leg.price / leg.depth
    return -math.log1p(-size) if side == "buy" else math.log1p(size)


def trade_value(legs: list[Leg], units: float, side: str) -> float:
    """Coins to buy, or coins received for selling, this many units."""
    return sum(leg.depth * _move(leg, units, side) for leg in legs)


def max_units(legs: list[Leg], side: str) -> float:
    """The most units allowed before some leg hits its hourly limit."""
    return min(
        leg.depth * (-math.expm1(-leg.room) if side == "buy" else math.expm1(leg.room))
        / (leg.per_unit * leg.price)
        for leg in legs
    )


def units_for_coins(legs: list[Leg], coins: float) -> float:
    """Units that `coins` buys. Must cost no more than max_units() would."""
    low, high = 0.0, max_units(legs, "buy")
    for _ in range(100):
        middle = (low + high) / 2
        if trade_value(legs, middle, "buy") <= coins:
            low = middle
        else:
            high = middle
    return low


async def apply_trade(redis_client, market: str, user_id: int, legs: list[Leg], units: float, side: str) -> None:
    """Moves the prices. Call holding every leg's price lock."""
    for leg in legs:
        move = _move(leg, units, side)
        await redis_client.incrbyfloat(_pressure_key(market, leg.symbol), move if side == "buy" else -move)
        used_key = _used_key(market, user_id, leg.symbol, side)
        await redis_client.incrbyfloat(used_key, move)
        await redis_client.expire(used_key, _SECONDS_PER_HOUR)


def whale_alert(user_name: str, coin_name: str, coins: int, old_price: float, new_price: float) -> str | None:
    """An announcement if this trade moved the price a lot, otherwise None."""
    if old_price <= 0:
        return None
    change = new_price / old_price - 1
    if abs(change) < WHALE_ALERT_MOVE:
        return None
    emoji, verb = ("🚀", "bought") if change > 0 else ("💀", "dumped")
    name = discord.utils.escape_markdown(user_name)
    return f"{emoji} **WHALE ALERT:** {name} just {verb} {coins:,} coins of **{coin_name}** ({change:+.0%})"
