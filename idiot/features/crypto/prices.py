"""Price state for the five fake coins, the random-walk background tick,
and the S&P 500 index formula itself. No discord.py here -- pure Redis +
math, same separation as economy/treasury.py.
"""
import math
import random

from idiot.features.economy import atomic as economy_atomic  # reuses economy's Redis client + lock model, not a second connection
from idiot.features.economy import price_impact

from .config import (
    CRYPTO_COINS, HOURLY_IMPACT_LIMIT, INDEX_SYMBOL, INDEX_START_VALUE, PRICE_FLOOR,
    PRICE_HISTORY_LENGTH, PRESSURE_HALF_LIFE_SECONDS, PRICE_TICK_INTERVAL_SECONDS,
)

MARKET = "crypto"
INIT_FLAG_KEY = "crypto:initialized"
DIVISOR_KEY = "crypto:divisor"


def _price_key(symbol: str) -> str:
    return f"crypto:price:{symbol}"


def _history_key(symbol: str) -> str:
    return f"crypto:history:{symbol}"


async def _get_float(redis_client, key: str, default: float = 0.0) -> float:
    raw = await redis_client.get(key)
    if raw is None:
        return default
    return float(economy_atomic.to_str(raw))


async def ensure_initialized(redis_client) -> None:
    """Seeds every coin's starting price and computes INDEX_DIVISOR
    exactly once, ever -- SETNX-guarded so this is safe to call on every
    bot startup without re-seeding (and silently resetting) prices that
    have already been trading. Same pattern as
    economy/treasury.py's ensure_initialized()."""
    seeded = await redis_client.setnx(INIT_FLAG_KEY, "1")
    if not seeded:
        return
    total_market_cap = 0.0
    for symbol, coin in CRYPTO_COINS.items():
        await redis_client.set(_price_key(symbol), str(coin.start_price))
        total_market_cap += coin.start_price * coin.circulating_supply
    # INDEX_DIVISOR chosen so the index starts at exactly
    # INDEX_START_VALUE given today's starting market caps -- computed
    # once here and never touched again, so later price moves are what
    # actually move the index, not a shifting divisor.
    divisor = total_market_cap / INDEX_START_VALUE
    await redis_client.set(DIVISOR_KEY, str(divisor))


async def get_coin_price(redis_client, symbol: str) -> float | None:
    if symbol not in CRYPTO_COINS:
        return None
    base = await _get_float(redis_client, _price_key(symbol), CRYPTO_COINS[symbol].start_price)
    return base * await price_impact.multiplier(redis_client, MARKET, symbol)


async def get_all_coin_prices(redis_client) -> dict[str, float]:
    return {symbol: await get_coin_price(redis_client, symbol) for symbol in CRYPTO_COINS}


def get_market_cap(symbol: str, price: float) -> float:
    return price * CRYPTO_COINS[symbol].circulating_supply


async def get_divisor(redis_client) -> float:
    total_market_cap = sum(
        coin.start_price * coin.circulating_supply for coin in CRYPTO_COINS.values()
    )
    return await _get_float(redis_client, DIVISOR_KEY, total_market_cap / INDEX_START_VALUE)


async def get_index_price(redis_client) -> float:
    """S&P 500 Index Price = (sum of every coin's market cap) /
    INDEX_DIVISOR -- always computed fresh from the coins' current
    prices, never stored on its own, so it can never go stale relative
    to them."""
    prices = await get_all_coin_prices(redis_client)
    total_market_cap = sum(get_market_cap(symbol, price) for symbol, price in prices.items())
    divisor = await get_divisor(redis_client)
    return total_market_cap / divisor


async def get_price(redis_client, symbol: str) -> float | None:
    """Unified lookup -- INDEX_SYMBOL routes to the derived formula
    above, anything in CRYPTO_COINS routes to its own stored price,
    anything else is an unknown symbol (returns None)."""
    if symbol == INDEX_SYMBOL:
        return await get_index_price(redis_client)
    return await get_coin_price(redis_client, symbol)


def trade_locks(symbol: str):
    """Holds the price of everything a trade in `symbol` would move."""
    symbols = CRYPTO_COINS if symbol == INDEX_SYMBOL else [symbol]
    return price_impact.hold_locks(_price_key(s) for s in symbols)


async def get_trade_legs(redis_client, user_id: int, symbol: str, side: str) -> list[price_impact.Leg]:
    """One unit of the index is a fixed basket of all five coins."""
    if symbol == INDEX_SYMBOL:
        divisor = await get_divisor(redis_client)
        basket = {s: coin.circulating_supply / divisor for s, coin in CRYPTO_COINS.items()}
    else:
        basket = {symbol: 1.0}
    return [
        price_impact.Leg(
            symbol=s,
            per_unit=per_unit,
            price=await get_coin_price(redis_client, s),
            depth=CRYPTO_COINS[s].depth,
            room=await price_impact.room_left(redis_client, MARKET, user_id, s, side, HOURLY_IMPACT_LIMIT),
        )
        for s, per_unit in basket.items()
    ]


async def _tick_one(redis_client, symbol: str, coin) -> None:
    key = _price_key(symbol)
    async with economy_atomic.lock_for(key):
        price = await _get_float(redis_client, key, coin.start_price)
        # A standard multiplicative (lognormal) random walk: multiplying
        # by exp(a small random shock) keeps the price positive on its
        # own, no matter how big a single shock is -- PRICE_FLOOR below
        # is just a belt-and-suspenders floor, not the thing doing the
        # real work. Zero-mean shock (random.gauss(0, volatility)) --
        # this coin isn't built to trend up or down on average, only to
        # wander, same as gambling's coinflip is a genuinely fair coin.
        shock = random.gauss(0, coin.volatility)
        new_price = max(PRICE_FLOOR, price * math.exp(shock))
        await redis_client.set(key, str(new_price))
        await price_impact.fade(
            redis_client, MARKET, symbol, PRICE_TICK_INTERVAL_SECONDS, PRESSURE_HALF_LIFE_SECONDS
        )


async def tick_prices(redis_client) -> None:
    """Moves every coin's price forward exactly one tick. Call this once
    per PRICE_TICK_INTERVAL_SECONDS from the background loop in
    commands.py -- the S&P 500 index needs no tick of its own, it's
    always derived fresh from wherever the coins land. Each new price is
    then added to the history behind /crypto graph."""
    for symbol, coin in CRYPTO_COINS.items():
        await _tick_one(redis_client, symbol, coin)
    await _record_history(redis_client)


async def _record_history(redis_client) -> None:
    """Appends every coin's (and the index's) current price to its
    history, dropping the oldest entry past PRICE_HISTORY_LENGTH."""
    current = await get_all_coin_prices(redis_client)
    current[INDEX_SYMBOL] = await get_index_price(redis_client)
    for symbol, price in current.items():
        key = _history_key(symbol)
        await redis_client.rpush(key, str(price))
        await redis_client.ltrim(key, -PRICE_HISTORY_LENGTH, -1)


async def ensure_history_started(redis_client) -> None:
    """Records the current prices as the first history point if there's no
    history yet, so graphs work one tick after first startup, not two."""
    if not await redis_client.exists(_history_key(INDEX_SYMBOL)):
        await _record_history(redis_client)


async def get_history(redis_client, symbol: str) -> list[float]:
    """Up to PRICE_HISTORY_LENGTH past prices, oldest first."""
    raw = await redis_client.lrange(_history_key(symbol), 0, -1)
    return [float(economy_atomic.to_str(price)) for price in raw]
