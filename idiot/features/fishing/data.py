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


def _load() -> tuple[str, dict[str, Fish]]:
    if not os.path.exists(_PATH):
        return "", {}
    with open(_PATH, encoding="utf-8") as f:
        raw = json.load(f)
    fish = {}
    for record in raw["fish"]:
        record = {**record, "seasons": tuple(record["seasons"])}
        fish[record["id"]] = Fish(**record)
    return raw["credit"], fish


CREDIT, FISH = _load()


def by_water(water: str) -> list[Fish]:
    return [fish for fish in FISH.values() if fish.water in (water, "both")]
