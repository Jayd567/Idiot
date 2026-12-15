"""The fish, loaded from data/fish.json.

That file is built once from Wikipedia, Wikidata and GBIF; see CREDIT.
"""
import json
import os
from dataclasses import dataclass

_PATH = os.path.join(os.path.dirname(__file__), "data", "fish.json")


@dataclass(frozen=True)
class Fish:
    id: str
    name: str
    scientific: str
    rank: str
    group: bool  # a genus or family name rather than one exact species
    family: str | None
    water: str  # "fresh", "salt" or "both"
    rarity: str
    seasons: tuple  # local seasons it bites in; empty means all year
    kg: float  # typical weight
    weight_source: str
    hook: str
    bobber: str  # "none", "float", "slip" or "sinker"
    bait: str
    fact: str
    wiki_url: str
    gbif_key: int
    tackle_source: str = ""  # "article", "relatives", "table" or a mix, for each slot
    waters: tuple = ()  # where it lives: rivers, coast, tropical, reef, ocean, deep


def _load() -> tuple[str, dict[str, Fish]]:
    if not os.path.exists(_PATH):
        return "", {}
    with open(_PATH, encoding="utf-8") as f:
        raw = json.load(f)
    fish = {}
    for record in raw["fish"]:
        record = {**record, "seasons": tuple(record["seasons"]), "waters": tuple(record.get("waters", ()))}
        fish[record["id"]] = Fish(**record)
    return raw["credit"], fish


CREDIT, FISH = _load()


WATERS: dict[str, tuple[str, str]] = {
    "rivers": ("Rivers & lakes", "🏞️"),
    "coast": ("Coast", "🌊"),
    "tropical": ("Tropical rivers", "🌴"),
    "reef": ("Coral reef", "🪸"),
    "ocean": ("Open ocean", "🐟"),
    "deep": ("Deep sea", "🌑"),
}
_FROM_WATER = {"fresh": ("rivers",), "salt": ("coast",), "both": ("rivers", "coast")}


def waters_of(fish: Fish) -> tuple[str, ...]:
    """Where a fish can be caught. A record without waters (older data)
    lives in the starting water for its fresh/salt side."""
    return fish.waters or _FROM_WATER[fish.water]


def by_water(water: str) -> list[Fish]:
    """Fish of one of the WATERS, or still by "fresh"/"salt" (trophies count
    that way)."""
    if water in WATERS:
        return [fish for fish in FISH.values() if water in waters_of(fish)]
    return [fish for fish in FISH.values() if fish.water in (water, "both")]
