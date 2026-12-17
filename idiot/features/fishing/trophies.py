"""The 50 fishing trophies. Each one measures a snapshot of a player's
fishing (their Fish O' Pedia, lifetime counters, inventory and keepnet)
against a goal. Goals that depend on the fish list are worked out from it,
so a rebuilt fish.json keeps them right. No discord.py, no Redis."""
from collections.abc import Callable
from dataclasses import dataclass

from . import data, rules

TIERS = ("bronze", "silver", "gold", "platinum")
TIER_EMOJI = {"bronze": "🥉", "silver": "🥈", "gold": "🥇", "platinum": "💎"}
SEASONS = ("spring", "summer", "autumn", "winter")
KIT = (*rules.HOOK_ITEMS.values(), *rules.BOBBER_ITEMS.values())
TINY_KG = 0.001


@dataclass(frozen=True)
class Progress:
    dex: dict[str, dict]  # fish id -> Fish O' Pedia entry
    stats: dict[str, float]  # lifetime counters (see store.py)
    baits: frozenset[str]  # baits a fish has been caught on
    owned: dict[str, int]  # inventory
    keepnet: list[dict]


@dataclass(frozen=True)
class Trophy:
    id: str
    name: str
    emoji: str
    tier: str
    category: str
    target: int | Callable[[], int]
    measure: Callable[[Progress], int]

    @property
    def goal(self) -> int:
        return self.target() if callable(self.target) else self.target


# --- Measures ---------------------------------------------------------------------

def _caught(p: Progress) -> list:
    """The player's species that are still in the fish list."""
    return (data.FISH[fid] for fid in p.dex if fid in data.FISH)


def _total(p: Progress) -> int:
    return sum(entry["caught"] for entry in p.dex.values())


def _species(p: Progress) -> int:
    return len(_caught(p))


def _in_water(water: str) -> Callable[[Progress], int]:
    return lambda p: sum(1 for f in _caught(p) if f.water in (water, "both"))


def _water_total(water: str) -> Callable[[], int]:
    return lambda: sum(1 for f in data.FISH.values() if f.water in (water, "both"))


def _of_rarity(rarity: str) -> Callable[[Progress], int]:
    return lambda p: sum(1 for f in _caught(p) if f.rarity == rarity)


def _rarity_total(rarity: str) -> Callable[[], int]:
    return lambda: sum(1 for f in data.FISH.values() if f.rarity == rarity)


def _golden_total(p: Progress) -> int:
    return sum(entry["golden"] for entry in p.dex.values())


def _golden_species(p: Progress) -> int:
    return sum(1 for entry in p.dex.values() if entry["golden"])


def _golden_legendary(p: Progress) -> int:
    return int(any(p.dex[f.id]["golden"] for f in _caught(p) if f.rarity == "legendary"))


def _heaviest(p: Progress) -> int:
    return int(max((entry["record_kg"] for entry in p.dex.values()), default=0))


def _tiny(p: Progress) -> int:
    smallest = p.stats.get("smallest_kg", 0)
    return int(0 < smallest < TINY_KG
               or any(0 < entry["record_kg"] < TINY_KG for entry in p.dex.values())
               or any(0 < caught["kg"] < TINY_KG for caught in p.keepnet))


def _sizes(counter: str, sizes: tuple[str, ...]) -> Callable[[Progress], int]:
    """A counter, plus matching fish in the keepnet until the counter has
    been backfilled from it (so they're never counted twice)."""
    def measure(p: Progress) -> int:
        waiting = 0 if p.stats.get("backfilled") else sum(1 for c in p.keepnet if c.get("size") in sizes)
        return int(p.stats.get(counter, 0)) + waiting
    return measure


def _four_seasons(p: Progress) -> int:
    # A fish that only bites in one season can only have been caught in it.
    return len({f.seasons[0] for f in _caught(p) if len(f.seasons) == 1})


def _seasonal(p: Progress) -> int:
    return sum(1 for f in _caught(p) if f.seasons)


def _seasonal_total() -> int:
    return sum(1 for f in data.FISH.values() if f.seasons)


def _stat(name: str) -> Callable[[Progress], int]:
    return lambda p: int(p.stats.get(name, 0))


def _kit(p: Progress) -> int:
    return sum(1 for item_id in KIT if p.owned.get(item_id, 0) > 0)


def _all_fish() -> int:
    return len(data.FISH)


def _half_fish() -> int:
    return (len(data.FISH) + 1) // 2


# --- The trophies, in showcase order ----------------------------------------------

def _t(id, name, emoji, tier, category, target, measure) -> Trophy:
    return Trophy(id, name, emoji, tier, category, target, measure)


TROPHIES: list[Trophy] = [
    _t("first_bite", "First Bite", "🎣", "bronze", "Catches", 1, _total),
    _t("ten_in_the_net", "Ten in the Net", "🥅", "bronze", "Catches", 10, _total),
    _t("century", "Century", "💯", "silver", "Catches", 100, _total),
    _t("regular", "Regular", "🪝", "silver", "Catches", 500, _total),
    _t("thousand_club", "Thousand Club", "🎖️", "gold", "Catches", 1_000, _total),
    _t("five_thousand", "Five Thousand", "🏅", "platinum", "Catches", 5_000, _total),
    _t("ten_thousand", "Ten Thousand", "🏆", "platinum", "Catches", 10_000, _total),

    _t("spotter", "Spotter", "🔍", "bronze", "Fish O' Pedia", 25, _species),
    _t("field_guide", "Field Guide", "📘", "silver", "Fish O' Pedia", 100, _species),
    _t("naturalist", "Naturalist", "📖", "gold", "Fish O' Pedia", 250, _species),
    _t("half_the_book", "Half the Book", "📗", "gold", "Fish O' Pedia", _half_fish, _species),
    _t("ichthyologist", "Ichthyologist", "🔬", "platinum", "Fish O' Pedia", 600, _species),
    _t("complete_pedia", "Complete Pedia", "📚", "platinum", "Fish O' Pedia", _all_fish, _species),

    _t("river_regular", "River Regular", "🏞️", "silver", "Water", 100, _in_water("fresh")),
    _t("deep_water", "Deep Water", "🌊", "silver", "Water", 100, _in_water("salt")),
    _t("freshwater_complete", "Freshwater Complete", "💧", "platinum", "Water", _water_total("fresh"),
       _in_water("fresh")),
    _t("saltwater_complete", "Saltwater Complete", "🐚", "platinum", "Water", _water_total("salt"),
       _in_water("salt")),

    _t("rare_find", "Rare Find", "🔷", "bronze", "Rarity", 1, _of_rarity("rare")),
    _t("epic_catch", "Epic Catch", "🟣", "silver", "Rarity", 1, _of_rarity("epic")),
    _t("legend", "Legend", "🟠", "silver", "Rarity", 1, _of_rarity("legendary")),
    _t("legend_hunter", "Legend Hunter", "🏹", "gold", "Rarity", 10, _of_rarity("legendary")),
    _t("common_ground", "Common Ground", "⚪", "gold", "Rarity", _rarity_total("common"), _of_rarity("common")),
    _t("rare_collection", "Rare Collection", "💠", "platinum", "Rarity", _rarity_total("rare"), _of_rarity("rare")),
    _t("every_epic", "Every Epic", "🔮", "platinum", "Rarity", _rarity_total("epic"), _of_rarity("epic")),
    _t("every_legend", "Every Legend", "👑", "platinum", "Rarity", _rarity_total("legendary"),
       _of_rarity("legendary")),

    _t("golden", "Golden", "✨", "silver", "Golden", 1, _golden_total),
    _t("gold_rush", "Gold Rush", "🪙", "gold", "Golden", 3, _golden_total),
    _t("golden_five", "Golden Five", "🌟", "platinum", "Golden", 5, _golden_species),
    _t("golden_legend", "Golden Legend", "💫", "platinum", "Golden", 1, _golden_legendary),
    _t("midas", "Midas", "🤴", "platinum", "Golden", 10, _golden_species),

    _t("record_breaker", "Record Breaker", "📏", "silver", "Size", 1, _sizes("record_catches", ("Record",))),
    _t("big_haul", "Big Haul", "🦈", "gold", "Size", 10, _sizes("huge_catches", ("Huge", "Record"))),
    _t("heavyweight", "Heavyweight", "🏋️", "silver", "Size", 100, _heaviest),
    _t("half_a_tonne", "Half a Tonne", "🐋", "gold", "Size", 500, _heaviest),
    _t("tonne", "Tonne", "⚓", "gold", "Size", 1_000, _heaviest),
    _t("tiny", "Tiny", "🔹", "bronze", "Size", 1, _tiny),

    _t("four_seasons", "Four Seasons", "🍂", "silver", "Seasons", 4, _four_seasons),
    _t("seasonal_collector", "Seasonal Collector", "🗓️", "gold", "Seasons", 50, _seasonal),
    _t("all_seasons", "All Seasons", "🌍", "platinum", "Seasons", _seasonal_total, _seasonal),

    _t("matched", "Matched", "🎯", "bronze", "Tackle", 1, _stat("full_matches")),
    _t("fine_tuned", "Fine-Tuned", "⚙️", "gold", "Tackle", 100, _stat("full_matches")),
    _t("full_kit", "Full Kit", "🧰", "silver", "Tackle", len(KIT), _kit),
    _t("bait_shop", "Bait Shop", "🪱", "silver", "Tackle", len(rules.BAIT_ITEMS), lambda p: len(p.baits)),

    _t("message_received", "Message Received", "🍾", "bronze", "Bottles", 1, _stat("bottles_found")),
    _t("pen_pal", "Pen Pal", "✉️", "bronze", "Bottles", 1, _stat("notes_found")),
    _t("beachcomber", "Beachcomber", "🏖️", "silver", "Bottles", 10, _stat("bottles_found")),
    _t("correspondent", "Correspondent", "📬", "gold", "Bottles", 10, _stat("notes_found")),

    _t("big_sale", "Big Sale", "💰", "bronze", "Selling", 1_000, _stat("best_sale")),
    _t("market_day", "Market Day", "🧺", "silver", "Selling", 100, _stat("best_sell_count")),
    _t("fishmonger", "Fishmonger", "🐟", "gold", "Selling", 10_000, _stat("sale_coins")),
]
BY_ID = {trophy.id: trophy for trophy in TROPHIES}

# What to do, for /trophies list. {goal} is filled in from the trophy.
_HOW = {
    "Catches": "Catch {goal:,} fish",
    "Fish O' Pedia": "Catch {goal:,} different species",
    "first_bite": "Catch your first fish",
    "river_regular": "Catch {goal} freshwater species",
    "deep_water": "Catch {goal} saltwater species",
    "freshwater_complete": "Catch every freshwater species",
    "saltwater_complete": "Catch every saltwater species",
    "complete_pedia": "Catch every species",
    "rare_find": "Catch a rare fish",
    "epic_catch": "Catch an epic fish",
    "legend": "Catch a legendary fish",
    "legend_hunter": "Catch {goal} legendary species",
    "common_ground": "Catch every common species",
    "rare_collection": "Catch every rare species",
    "every_epic": "Catch every epic species",
    "every_legend": "Catch every legendary species",
    "golden": "Catch a golden fish",
    "gold_rush": "Catch {goal} golden fish",
    "golden_five": "Catch {goal} golden species",
    "golden_legend": "Catch a golden legendary",
    "midas": "Catch {goal} golden species",
    "record_breaker": "Catch a Record-size fish",
    "big_haul": "Catch {goal} Huge or Record fish",
    "heavyweight": "Catch a fish over {goal} kg",
    "half_a_tonne": "Catch a fish over {goal} kg",
    "tonne": "Catch a fish over {goal:,} kg",
    "tiny": "Catch a fish under 1 g",
    "four_seasons": "Catch a seasonal fish in each season",
    "seasonal_collector": "Catch {goal} seasonal species",
    "all_seasons": "Catch every seasonal species",
    "matched": "Catch a fish with all 3 tackle pieces matching",
    "fine_tuned": "Catch {goal} fish with full matching tackle",
    "full_kit": "Own every hook and bobber",
    "bait_shop": "Catch a fish on each of the {goal} baits",
    "message_received": "Find a bottle",
    "pen_pal": "Have someone find your note",
    "beachcomber": "Find {goal} bottles",
    "correspondent": "Have {goal} of your notes found",
    "big_sale": "Sell one fish for {goal:,}+ coins",
    "market_day": "Sell {goal} fish at once",
    "fishmonger": "Earn {goal:,} coins selling fish",
}


def how(trophy: Trophy) -> str:
    text = _HOW.get(trophy.id) or _HOW[trophy.category]
    return text.format(goal=trophy.goal)


def progress(trophy: Trophy, p: Progress) -> tuple[int, int]:
    goal = trophy.goal
    return min(trophy.measure(p), goal), goal


def earned(p: Progress) -> set[str]:
    return {t.id for t in TROPHIES if t.goal > 0 and t.measure(p) >= t.goal}


def hardest_first(ids) -> list[Trophy]:
    """Highest tier first, then later in the list (harder within a tier)."""
    order = {t.id: i for i, t in enumerate(TROPHIES)}
    return sorted((BY_ID[i] for i in ids if i in BY_ID), key=lambda t: (-TIERS.index(t.tier), -order[t.id]))
