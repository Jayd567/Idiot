"""Roster state machine: launchpad queue -> live -> dead. Exactly
ROSTER_SIZE live coins are the target at all times; a crash immediately
rolls a replacement into the queue, and a monthly timer force-retires the
whole live roster and rolls a fresh 5. No discord.py here -- pure Redis +
random rolls, same separation as crypto/prices.py.
"""
import random
import time
from dataclasses import dataclass

from idiot.features.economy import atomic as economy_atomic
from idiot.features.economy import price_impact

from . import names
from .config import (
    ROSTER_SIZE, LAUNCHPAD_DURATION_SECONDS, MEME_START_PRICE_MIN,
    MEME_START_PRICE_MAX, MEME_SUPPLY_MIN, MEME_SUPPLY_MAX,
    MEME_VOLATILITY_MIN, MEME_VOLATILITY_MAX, HONEYPOT_CHANCE,
    MONTHLY_RESET_INTERVAL_SECONDS, PRICE_FLOOR,
)

MARKET = "meme"
ROSTER_KEY = "meme:roster"          # Redis set of live symbols
QUEUE_KEY = "meme:queue"            # Redis set of queued symbols
INIT_FLAG_KEY = "meme:initialized"
LAST_MONTHLY_RESET_KEY = "meme:last_monthly_reset"


def _coin_key(symbol: str) -> str:
    return f"meme:coin:{symbol}"


def _pending_dump_key(symbol: str) -> str:
    return f"meme:pending_dump:{symbol}"


def _price_key(symbol: str) -> str:
    return f"meme:price:{symbol}"


@dataclass
class CoinRecord:
    symbol: str
    name: str
    state: str
    start_price: float
    circulating_supply: int
    volatility: float
    honeypot: bool
    queued_at: float
    graduated_at: float | None = None


def _coin_to_mapping(coin: CoinRecord) -> dict:
    return {
        "symbol": coin.symbol,
        "name": coin.name,
        "state": coin.state,
        "start_price": str(coin.start_price),
        "circulating_supply": str(coin.circulating_supply),
        "volatility": str(coin.volatility),
        "honeypot": "1" if coin.honeypot else "0",
        "queued_at": str(coin.queued_at),
        "graduated_at": str(coin.graduated_at) if coin.graduated_at is not None else "",
    }


def _mapping_to_coin(symbol: str, raw: dict) -> CoinRecord:
    decoded = {economy_atomic.to_str(k): economy_atomic.to_str(v) for k, v in raw.items()}
    graduated_at = decoded.get("graduated_at") or ""
    return CoinRecord(
        symbol=symbol,
        name=decoded["name"],
        state=decoded["state"],
        start_price=float(decoded["start_price"]),
        circulating_supply=int(decoded["circulating_supply"]),
        volatility=float(decoded["volatility"]),
        honeypot=decoded["honeypot"] == "1",
        queued_at=float(decoded["queued_at"]),
        graduated_at=float(graduated_at) if graduated_at else None,
    )


async def save_coin(redis_client, coin: CoinRecord) -> None:
    await redis_client.hset(_coin_key(coin.symbol), mapping=_coin_to_mapping(coin))


async def load_coin(redis_client, symbol: str) -> CoinRecord | None:
    raw = await redis_client.hgetall(_coin_key(symbol))
    if not raw:
        return None
    return _mapping_to_coin(symbol, raw)


async def _load_symbols(redis_client, key: str) -> list[CoinRecord]:
    raw_symbols = await redis_client.smembers(key)
    coins = []
    for raw_symbol in raw_symbols:
        symbol = economy_atomic.to_str(raw_symbol)
        coin = await load_coin(redis_client, symbol)
        if coin is not None:
            coins.append(coin)
    return coins


async def get_live_roster(redis_client) -> list[CoinRecord]:
    return await _load_symbols(redis_client, ROSTER_KEY)


async def get_queue(redis_client) -> list[CoinRecord]:
    return await _load_symbols(redis_client, QUEUE_KEY)


async def roll_new_coin(redis_client) -> CoinRecord:
    """Rolls a brand-new coin straight into the launchpad queue at a flat
    discount price (handled by portfolio.py's launchpad_buy, not stored
    here -- this record's start_price is its POST-graduation real price)."""
    symbol = await names.roll_name(redis_client)
    coin = CoinRecord(
        symbol=symbol,
        name=symbol,
        state="queued",
        start_price=random.uniform(MEME_START_PRICE_MIN, MEME_START_PRICE_MAX),
        circulating_supply=random.randint(MEME_SUPPLY_MIN, MEME_SUPPLY_MAX),
        volatility=random.uniform(MEME_VOLATILITY_MIN, MEME_VOLATILITY_MAX),
        honeypot=random.random() < HONEYPOT_CHANCE,
        queued_at=time.time(),
    )
    await save_coin(redis_client, coin)
    await redis_client.sadd(QUEUE_KEY, symbol)
    return coin


async def _add_to_live_roster(redis_client, coin: CoinRecord, price: float) -> None:
    coin.state = "live"
    coin.graduated_at = time.time()
    await save_coin(redis_client, coin)
    await redis_client.set(_price_key(coin.symbol), str(price))
    await redis_client.sadd(ROSTER_KEY, coin.symbol)
    await redis_client.srem(QUEUE_KEY, coin.symbol)


async def seed_initial_roster(redis_client) -> None:
    """Called once, ever (SETNX-guarded like crypto/prices.py's
    ensure_initialized) -- rolls ROSTER_SIZE coins directly to `live`
    (skipping the 1hr launchpad queue for this initial seed only), so the
    market isn't empty for an hour after first deploy."""
    seeded = await redis_client.setnx(INIT_FLAG_KEY, "1")
    if not seeded:
        return
    for _ in range(ROSTER_SIZE):
        coin = await roll_new_coin(redis_client)
        await _add_to_live_roster(redis_client, coin, coin.start_price)
    await redis_client.set(LAST_MONTHLY_RESET_KEY, str(time.time()))


async def crash_coin(redis_client, symbol: str) -> CoinRecord:
    """Forces a live coin's price to PRICE_FLOOR, marks it dead, opens its
    roster slot, and immediately rolls a replacement into the queue."""
    async with economy_atomic.lock_for(_coin_key(symbol)):
        coin = await load_coin(redis_client, symbol)
        coin.state = "dead"
        await save_coin(redis_client, coin)
        await redis_client.set(_price_key(symbol), str(PRICE_FLOOR))
        await redis_client.srem(ROSTER_KEY, symbol)
        await redis_client.delete(_pending_dump_key(symbol))
        await price_impact.clear(redis_client, MARKET, symbol)
    await roll_new_coin(redis_client)
    return coin


async def graduate_ready_queue_entries(redis_client) -> list[CoinRecord]:
    """Promotes any queued coin whose LAUNCHPAD_DURATION_SECONDS has
    elapsed, as long as a live slot is open. If all ROSTER_SIZE slots are
    full (only possible transiently right after a monthly reset floods
    the queue with 5 at once while old coins haven't fully cleared yet),
    eligible coins simply wait past their hour until a slot opens on a
    later tick."""
    now = time.time()
    graduated = []
    queue = await get_queue(redis_client)
    for coin in sorted(queue, key=lambda c: c.queued_at):
        if now - coin.queued_at < LAUNCHPAD_DURATION_SECONDS:
            continue
        live_count = await redis_client.scard(ROSTER_KEY)
        if live_count >= ROSTER_SIZE:
            break
        await _add_to_live_roster(redis_client, coin, coin.start_price)
        graduated.append(coin)
    return graduated


async def set_pending_dump(redis_client, symbol: str) -> None:
    await redis_client.set(_pending_dump_key(symbol), "1")


async def pop_pending_dump(redis_client, symbol: str) -> bool:
    key = _pending_dump_key(symbol)
    existed = await redis_client.getdel(key)
    return existed is not None


async def maybe_monthly_reset(redis_client) -> bool:
    """Force-retires every still-live coin (no price change -- they just
    leave the roster, remaining sellable forever at their frozen price)
    once MONTHLY_RESET_INTERVAL_SECONDS has elapsed since the last reset,
    then rolls ROSTER_SIZE fresh coins into the queue. Returns True if a
    reset fired this call."""
    raw_last = await redis_client.get(LAST_MONTHLY_RESET_KEY)
    last = float(economy_atomic.to_str(raw_last)) if raw_last is not None else 0.0
    if time.time() - last < MONTHLY_RESET_INTERVAL_SECONDS:
        return False

    roster = await get_live_roster(redis_client)
    for coin in roster:
        coin.state = "dead"
        await save_coin(redis_client, coin)
        await redis_client.srem(ROSTER_KEY, coin.symbol)
        await redis_client.delete(_pending_dump_key(coin.symbol))
        # Otherwise you could pump a coin now and sell at that price forever.
        await price_impact.clear(redis_client, MARKET, coin.symbol)
    for _ in range(ROSTER_SIZE):
        await roll_new_coin(redis_client)
    await redis_client.set(LAST_MONTHLY_RESET_KEY, str(time.time()))
    return True
