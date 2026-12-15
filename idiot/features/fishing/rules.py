"""What a cast catches: seasons, rarity, size, weight, golden fish, price.
No discord.py, no Redis."""
import datetime
import random
from collections.abc import Callable
from dataclasses import dataclass

from . import data
from .config import GOLDEN_ODDS, WARY_AFTER_CASTS
from .data import Fish

RARITIES = ("common", "uncommon", "rare", "epic", "legendary")
RARITY_ODDS = {"common": 0.60, "uncommon": 0.25, "rare": 0.10, "epic": 0.04, "legendary": 0.01}
BASE_PRICE = {"common": 4, "uncommon": 9, "rare": 22, "epic": 60, "legendary": 180}
GOLDEN_CHANCE = 1 / GOLDEN_ODDS
GOLDEN_MULT = 5


@dataclass(frozen=True)
class Size:
    name: str
    mult: float
    chance: float


SIZES = [
    Size("Tiny", 0.5, 0.15),
    Size("Small", 0.8, 0.25),
    Size("Normal", 1.0, 0.35),
    Size("Big", 1.5, 0.17),
    Size("Huge", 2.5, 0.07),
    Size("Record", 5.0, 0.01),
]

# Northern months (1-12) per season; the southern hemisphere is six months off.
_SEASON_OF_MONTH = {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring",
                    6: "summer", 7: "summer", 8: "summer", 9: "autumn", 10: "autumn", 11: "autumn"}


@dataclass(frozen=True)
class Catch:
    fish_id: str
    size: str
    kg: float
    golden: bool
    value: int


def season_now(day: datetime.date, hemisphere: str) -> str:
    month = day.month if hemisphere == "north" else (day.month + 5) % 12 + 1
    return _SEASON_OF_MONTH[month]


def in_season(fish: Fish, season: str) -> bool:
    return not fish.seasons or season in fish.seasons


def wary_chance(casts_last_hour: int) -> float:
    return min(0.9, max(0, casts_last_hour - WARY_AFTER_CASTS) * 0.02)


def price(rarity: str, size_mult: float, golden: bool) -> int:
    return max(1, round(BASE_PRICE[rarity] * size_mult * (GOLDEN_MULT if golden else 1)))


def _pick_fish(water: str, season: str, rarity: str, rng, weights) -> Fish | None:
    pool = [fish for fish in data.by_water(water) if fish.rarity == rarity and in_season(fish, season)]
    if not pool:
        return None
    return rng.choices(pool, weights=[weights(fish) for fish in pool])[0]


def catch_weight(base_kg: float, size_mult: float, rng: random.Random) -> float:
    """Kept to 3 significant figures, so a 0.3 g tetra doesn't round to nothing."""
    return float(f"{base_kg * size_mult * rng.uniform(0.85, 1.15):.3g}")


def roll_catch(water: str, season: str, rng: random.Random = random,
               weights: Callable[[Fish], float] = lambda fish: 1.0) -> Catch:
    rarity = rng.choices(RARITIES, weights=[RARITY_ODDS[r] for r in RARITIES])[0]
    fish = None
    # Nothing of that rarity biting here today: try the next more common tier.
    for tier in reversed(RARITIES[: RARITIES.index(rarity) + 1]):
        fish = _pick_fish(water, season, tier, rng, weights)
        if fish:
            break
    if fish is None:
        fish = rng.choice([f for f in data.by_water(water) if in_season(f, season)] or data.by_water(water))
    size = rng.choices(SIZES, weights=[s.chance for s in SIZES])[0]
    golden = rng.random() < GOLDEN_CHANCE
    kg = catch_weight(fish.kg, size.mult, rng)
    return Catch(fish.id, size.name, kg, golden, price(fish.rarity, size.mult, golden))
