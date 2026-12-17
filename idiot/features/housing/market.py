"""House prices that move: with the real seasons, with how many houses are
being bought and sold in each area, against each area's rival, and with how
much /work and factory money is pouring in. Materials always cost the same."""
import datetime
from dataclasses import dataclass

from idiot.features.economy import payout_log
from idiot.features.fishing.rules import season_now

from .config import LOCATIONS, SIZES

WEEK = 7 * 86_400
FLOOR, CEILING = 0.60, 1.60

# location -> (high season, low season, how far either one moves the price)
SEASONS = {
    "slums": ("winter", "summer", 0.15),
    "neighborhood": ("spring", "autumn", 0.10),
    "countryside": ("summer", "winter", 0.20),
    "luxury": ("autumn", "spring", 0.10),
    "island": ("summer", "winter", 0.15),
}
# When one of these booms, the other dips by half as much. Countryside has none.
RIVALS = {"slums": "island", "island": "slums", "neighborhood": "luxury", "luxury": "neighborhood"}

BUY_PUSH, SELL_PULL = 0.02, 0.01
DEMAND_LIMITS = (-0.15, 0.30)
INFLATION_MAX = 0.10


def season_shift(location: str, season: str) -> float:
    high, low, swing = SEASONS[location]
    return swing if season == high else -swing if season == low else 0.0


def demand_shift(buys: int, sells: int) -> float:
    low, high = DEMAND_LIMITS
    return max(low, min(high, BUY_PUSH * buys - SELL_PULL * sells))


def inflation(last_day: int, week_before: int) -> float:
    if week_before <= 0:
        return 0.0
    return max(0.0, min(INFLATION_MAX, INFLATION_MAX * (last_day / (week_before / 7) - 1)))


def combine(location: str, season: str, demand: dict, inflation_shift: float) -> float:
    rival = RIVALS.get(location)
    rival_boom = max(0.0, demand[rival]) if rival else 0.0
    total = 1.0 + season_shift(location, season) + demand[location] - rival_boom / 2 + inflation_shift
    return round(max(FLOOR, min(CEILING, total)), 4)


def season_at(now: float) -> str:
    return season_now(datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date(), "north")


def _trades_key(location: str, kind: str) -> str:
    return f"housing:trades:{location}:{kind}"


async def record_trade(redis_client, location: str, kind: str, now: float) -> None:
    """kind is "buy" or "sell"."""
    key = _trades_key(location, kind)
    await redis_client.zadd(key, {f"{now}:{await redis_client.incr('housing:trade_seq')}": now})
    await redis_client.zremrangebyscore(key, "-inf", now - WEEK)


async def _demand(redis_client, now: float) -> dict:
    demand = {}
    for location in LOCATIONS:
        buys = await redis_client.zcount(_trades_key(location, "buy"), now - WEEK, "+inf")
        sells = await redis_client.zcount(_trades_key(location, "sell"), now - WEEK, "+inf")
        demand[location] = demand_shift(buys, sells)
    return demand


async def _factors(redis_client, now: float) -> dict:
    demand = await _demand(redis_client, now)
    inflation_shift = inflation(*await payout_log.totals(redis_client, now))
    season = season_at(now)
    return {location: combine(location, season, demand, inflation_shift) for location in LOCATIONS}


async def factor(redis_client, location: str, now: float) -> float:
    return (await _factors(redis_client, now))[location]


async def price(redis_client, location: str, size: str, now: float) -> int:
    return round(LOCATIONS[location][1] * SIZES[size] * await factor(redis_client, location, now))


@dataclass(frozen=True)
class Row:
    location: str
    price: int  # small house today
    change: float  # against the base price
    season_note: str


async def board(redis_client, now: float) -> list[Row]:
    factors = await _factors(redis_client, now)
    season = season_at(now)
    rows = []
    for location, (_, base) in LOCATIONS.items():
        high, low, _ = SEASONS[location]
        note = f"{season} high season" if season == high else f"{season} low season" if season == low else ""
        rows.append(Row(location, round(base * factors[location]), round(factors[location] - 1, 4), note))
    return rows
