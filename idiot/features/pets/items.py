"""What each pet item from the shared /shop catalog (economy/items.py)
actually DOES to a pet -- economy/ itself only knows names/prices/
descriptions, this file is where "Kibble instantly feeds" and "Catnip is
cats only" actually live, same separation as economy/items.py's own
docstring describes.

Two kinds of pet item, both bought via the shared `/shop buy` and
consumed/checked via `/pet use`:
  - A CARE_ITEMS entry bypasses one care action's cooldown (feed/wash/
    play) the moment it's used, optionally restricted to one species
    (`species`) and optionally also refilling a second stat as a bonus
    (`bonus_action`, for the treats).
  - MICROCHIP is its own thing (permanent effect on the pet, not a care
    action) so it isn't in CARE_ITEMS at all -- see care.py's
    use_microchip().

COLLAR and LEASH aren't consumables at all (never appear here) -- they
just need to be OWNED, checked directly against economy.inventory by
care.py's walk().
"""
from dataclasses import dataclass

from idiot.features.economy.items import KIBBLE, WATER, TOYS, CATNIP, DOG_TREATS, CAT_TREATS, MICROCHIP


@dataclass(frozen=True)
class CareItem:
    action: str  # "feed", "wash", or "play" -- which cooldown this bypasses
    species: str | None = None  # None = any species; otherwise a PET_SPECIES key
    bonus_action: str | None = None  # an extra action also refreshed, for treats


CARE_ITEMS: dict[str, CareItem] = {
    KIBBLE: CareItem(action="feed"),
    WATER: CareItem(action="wash"),
    TOYS: CareItem(action="play"),
    CATNIP: CareItem(action="play", species="cat"),
    DOG_TREATS: CareItem(action="play", species="dog", bonus_action="feed"),
    CAT_TREATS: CareItem(action="play", species="cat", bonus_action="feed"),
}
