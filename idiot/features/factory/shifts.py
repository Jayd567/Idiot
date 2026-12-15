"""The rules of running a factory: sizes, shift kinds, costs, tiredness and
breakdowns. No discord.py, no Redis.

The shift table keeps one rule: a longer shift makes more in total, but less
per hour and less per coin spent. Retune it in a way that keeps that true, or
one shift length becomes the only sensible pick.
"""
import math
import random
from dataclasses import dataclass, field

from idiot.features.economy.items import CRATE_TIERS, get_item

HOUR = 3600
REST_SECONDS = 2 * HOUR  # idle time that takes one level of tiredness off
MAX_TIREDNESS = 2


@dataclass(frozen=True)
class Size:
    name: str
    price: int
    max_crew: int
    materials: dict = field(default_factory=dict)
    rank: int = 0


@dataclass(frozen=True)
class ShiftKind:
    hours: int
    output_per_worker_hour: float
    wage: int
    supplies: int
    base_tier: int
    tiredness_added: int


SIZES = {
    "small": Size("Small", 7_500, 3, {}, 0),
    "medium": Size("Medium", 40_000, 8, {"scrap_metal": 8, "timber": 8, "leather": 4}, 1),
    "large": Size("Large", 150_000, 20, {"scrap_metal": 20, "timber": 20, "leather": 10}, 2),
}
_BY_RANK = sorted(SIZES, key=lambda key: SIZES[key].rank)

SHIFTS = {
    2: ShiftKind(2, 6.8, 15, 16, 3, 0),
    4: ShiftKind(4, 8.5, 15, 20, 2, 0),
    6: ShiftKind(6, 11.5, 15, 24, 1, 1),
    8: ShiftKind(8, 12.75, 20, 30, 1, 2),  # overtime wages
}

# What one crate of each star tier sells for before market and economy scaling.
TIER_VALUE = {tier: get_item(item_id).price for tier, item_id in CRATE_TIERS.items()}


def upgrade_cost(current: str, coins_mult: float = 1.0) -> tuple[str, int, dict] | None:
    """The next size up, the coins to get there and the materials it needs."""
    index = _BY_RANK.index(current)
    if index + 1 >= len(_BY_RANK):
        return None
    following = _BY_RANK[index + 1]
    coins = round((SIZES[following].price - SIZES[current].price) * coins_mult)
    return following, coins, dict(SIZES[following].materials)


def shift_cost(workers: int, hours: int, scalar: float, wages: float = 1.0, supplies: float = 1.0) -> int:
    kind = SHIFTS[hours]
    return round(workers * hours * (kind.wage * wages + kind.supplies * supplies) * scalar)


def tier_for(hours: int, tiredness: int) -> int:
    return max(1, SHIFTS[hours].base_tier - tiredness)


def rested(tiredness: int, idle_seconds: float, rest: float = 1.0) -> int:
    return max(0, tiredness - int(max(0.0, idle_seconds) // (REST_SECONDS * rest)))


def roll_breakdown(hours: int, tiredness: int, rng: random.Random = random, chance: float = 1.0) -> float | None:
    """Seconds into the shift when it breaks, or None if it runs clean."""
    for hour in range(1, hours + 1):
        odds = ((0.03 if hour <= 4 else 0.07) + 0.02 * tiredness) * chance
        if rng.random() < odds:
            return (hour - 1) * HOUR + rng.uniform(0, HOUR)
    return None


def worked_seconds(start: float, hours: int, breakdown_at: float | None, repaired_at: float | None, now: float) -> float:
    """How long the crew has actually been producing."""
    length = hours * HOUR
    if breakdown_at is None:
        return max(0.0, min(now - start, length))
    if repaired_at is None:
        return min(breakdown_at, max(0.0, now - start))
    return breakdown_at + max(0.0, min(now - repaired_at, length - breakdown_at))


def crates_made(workers: int, hours: int, worked: float, bonus: float = 1.0) -> int:
    return math.floor(workers * SHIFTS[hours].output_per_worker_hour * worked / HOUR * bonus)
