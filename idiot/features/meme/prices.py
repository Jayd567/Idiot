"""Price state for meme coins: the random-walk background tick (wider,
faster than crypto/prices.py's), the four per-tick risk mechanics, and
the M&P 500 index formula. No discord.py here -- pure Redis + math, same
separation as crypto/prices.py.
"""
import math
import random

from idiot.features.economy import atomic as economy_atomic
from idiot.features.economy import price_impact

from . import lifecycle
from .config import (
    PRICE_FLOOR, RUG_PULL_CHANCE, PUMP_DUMP_CHANCE, PUMP_MULTIPLIER_MIN,
    PUMP_MULTIPLIER_MAX, WASH_TRADING_CHANCE, WASH_TRADING_BIAS,
    SLIPPAGE_THRESHOLD, SLIPPAGE_MIN_FEE_PCT, SLIPPAGE_MAX_FEE_PCT,
    SLIPPAGE_FEE_SCALE_RANGE, INDEX_SYMBOL, MARKET_DEPTH, HOURLY_IMPACT_LIMIT,
    PRESSURE_HALF_LIFE_SECONDS, PRICE_TICK_INTERVAL_SECONDS,
)

DIVISOR_KEY = "meme:divisor"
LAST_INDEX_VALUE_KEY = "meme:last_index_value"


def _price_key(symbol: str) -> str:
    return f"meme:price:{symbol}"


def _last_move_key(symbol: str) -> str:
    return f"meme:last_move:{symbol}"


async def _get_float(redis_client, key: str, default: float = 0.0) -> float:
    raw = await redis_client.get(key)
    if raw is None:
        return default
    return float(economy_atomic.to_str(raw))


def get_market_cap(coin: "lifecycle.CoinRecord", price: float) -> float:
    return price * coin.circulating_supply


async def get_coin_price(redis_client, symbol: str) -> float | None:
    coin = await lifecycle.load_coin(redis_client, symbol)
    if coin is None:
        return None
    return await _market_price(redis_client, coin)


async def _market_price(redis_client, coin: "lifecycle.CoinRecord") -> float:
    default = coin.start_price if coin.state == "live" else 0.0  # queued coins have no price yet
    base = await _get_float(redis_client, _price_key(coin.symbol), default)
    return base * await price_impact.multiplier(redis_client, lifecycle.MARKET, coin.symbol)


def trade_lock(symbol: str):
    return economy_atomic.lock_for(_price_key(symbol))


async def get_trade_legs(redis_client, user_id: int, symbol: str, side: str) -> list[price_impact.Leg]:
    return [
        price_impact.Leg(
            symbol=symbol,
            per_unit=1.0,
            price=await get_coin_price(redis_client, symbol),
            depth=MARKET_DEPTH,
            room=await price_impact.room_left(
                redis_client, lifecycle.MARKET, user_id, symbol, side, HOURLY_IMPACT_LIMIT
            ),
        )
    ]


async def get_last_move(redis_client, symbol: str) -> float:
    return await _get_float(redis_client, _last_move_key(symbol), 0.0)


def is_volatile(move: float) -> bool:
    return abs(move) >= SLIPPAGE_THRESHOLD


def slippage_fee_pct(move: float) -> float:
    """1-10%, scaled by how far past the 20% threshold the move was --
    a move right at the threshold pays the min fee, a move
    SLIPPAGE_FEE_SCALE_RANGE past it (or more) pays the max fee."""
    excess = max(0.0, abs(move) - SLIPPAGE_THRESHOLD)
    fraction = min(1.0, excess / SLIPPAGE_FEE_SCALE_RANGE)
    return SLIPPAGE_MIN_FEE_PCT + fraction * (SLIPPAGE_MAX_FEE_PCT - SLIPPAGE_MIN_FEE_PCT)


async def _rebase_divisor_after_roster_change(redis_client) -> None:
    """Recomputes meme:divisor from (current live roster market cap) /
    (last known index value) so a roster mutation is a no-op to the
    displayed index value -- only subsequent real price moves shift it.
    If the live roster is currently empty (the transient gap right after
    a monthly reset, before any queued coin has graduated), the divisor
    is left untouched and get_index_price() below just keeps returning
    the frozen last_index_value until coins exist to compute from again."""
    roster = await lifecycle.get_live_roster(redis_client)
    if not roster:
        return
    last_index_value = await _get_float(redis_client, LAST_INDEX_VALUE_KEY, 1.0)
    if last_index_value <= 0:
        last_index_value = 1.0
    total_market_cap = 0.0
    for coin in roster:
        price = await _market_price(redis_client, coin)
        total_market_cap += get_market_cap(coin, price)
    divisor = total_market_cap / last_index_value
    await redis_client.set(DIVISOR_KEY, str(divisor))


async def get_index_price(redis_client) -> float:
    roster = await lifecycle.get_live_roster(redis_client)
    if not roster:
        return await _get_float(redis_client, LAST_INDEX_VALUE_KEY, 0.0)

    total_market_cap = 0.0
    for coin in roster:
        price = await _market_price(redis_client, coin)
        total_market_cap += get_market_cap(coin, price)

    divisor = await _get_float(redis_client, DIVISOR_KEY, 0.0)
    if divisor <= 0:
        # Genesis case: no divisor stored yet -- define it so today's
        # market cap maps to today's market cap (index starts at raw
        # total market cap), same "compute once" spirit as crypto's.
        divisor = 1.0
        await redis_client.set(DIVISOR_KEY, str(divisor))

    index_value = total_market_cap / divisor
    await redis_client.set(LAST_INDEX_VALUE_KEY, str(index_value))
    return index_value


async def get_price(redis_client, symbol: str) -> float | None:
    if symbol == INDEX_SYMBOL:
        return await get_index_price(redis_client)
    return await get_coin_price(redis_client, symbol)


async def _tick_one_coin(redis_client, coin: "lifecycle.CoinRecord") -> None:
    symbol = coin.symbol
    price_key = _price_key(symbol)

    async with economy_atomic.lock_for(price_key):
        # A coin pumped last tick unconditionally crashes now -- resolve
        # this before any other roll, it doesn't compete with rug pull.
        if await lifecycle.pop_pending_dump(redis_client, symbol):
            price = await _get_float(redis_client, price_key, coin.start_price)
            await redis_client.set(_last_move_key(symbol), str((PRICE_FLOOR - price) / price if price else 0.0))
            should_crash = True
        elif random.random() < RUG_PULL_CHANCE:
            price = await _get_float(redis_client, price_key, coin.start_price)
            await redis_client.set(_last_move_key(symbol), str((PRICE_FLOOR - price) / price if price else 0.0))
            should_crash = True
        elif random.random() < PUMP_DUMP_CHANCE:
            price = await _get_float(redis_client, price_key, coin.start_price)
            multiplier = random.uniform(PUMP_MULTIPLIER_MIN, PUMP_MULTIPLIER_MAX)
            new_price = price * multiplier
            await redis_client.set(price_key, str(new_price))
            await redis_client.set(_last_move_key(symbol), str(multiplier - 1.0))
            await lifecycle.set_pending_dump(redis_client, symbol)
            should_crash = False
        else:
            price = await _get_float(redis_client, price_key, coin.start_price)
            shock = random.gauss(0, coin.volatility)
            if random.random() < WASH_TRADING_CHANCE:
                shock += random.choice([-1, 1]) * WASH_TRADING_BIAS
            new_price = max(PRICE_FLOOR, price * math.exp(shock))
            await redis_client.set(price_key, str(new_price))
            await redis_client.set(_last_move_key(symbol), str((new_price - price) / price if price else 0.0))
            should_crash = False

        await price_impact.fade(
            redis_client, lifecycle.MARKET, symbol, PRICE_TICK_INTERVAL_SECONDS, PRESSURE_HALF_LIFE_SECONDS
        )

    if should_crash:
        await lifecycle.crash_coin(redis_client, symbol)
        await _rebase_divisor_after_roster_change(redis_client)


async def tick_all_live_coins(redis_client) -> None:
    """Moves every live coin's price forward exactly one tick: random
    walk + the four risk mechanics. Call this once per
    PRICE_TICK_INTERVAL_SECONDS from the background loop in commands.py."""
    roster = await lifecycle.get_live_roster(redis_client)
    for coin in roster:
        await _tick_one_coin(redis_client, coin)


async def rebase_divisor_after_roster_change(redis_client) -> None:
    """Public wrapper -- lifecycle.py's graduation/monthly-reset paths
    (called from commands.py's background loop) call this right after
    mutating the live roster, same as crash's internal call above."""
    await _rebase_divisor_after_roster_change(redis_client)
