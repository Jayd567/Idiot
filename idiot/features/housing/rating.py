"""House rating: a 0-100 score that sets what a house sells for. Pure."""
from idiot.features.fishing import data as fish_data

from .rules import size_rank

START = 50
# How each material goes down in each area. Missing means 0.
MATERIAL_FIT = {
    "slums": {"carpet": 3, "drywall": 3, "wood": 2, "wallpaper": 2, "brick": 2, "marble": -10},
    "neighborhood": {"wood": 5, "tile": 5, "wallpaper": 5, "brick": 3},
    "countryside": {"wood": 8, "brick": 8, "tile": 2, "wallpaper": 2, "marble": -8},
    "luxury": {"carpet": -6, "drywall": -6, "wood": 4, "tile": 4, "wallpaper": 2, "brick": 2, "marble": 10},
    "island": {"carpet": -6, "drywall": -6, "wood": 4, "tile": 6, "wallpaper": 2, "marble": 10},
}
SMALL_SAFE_PENALTY = 3  # per size the safe is smaller than the house
TROPHY_POINTS = {"platinum": 2}  # every other tier is 1
TROPHY_CAP = 15
LOCKED_PENALTY = 10
AQUARIUM_POINTS = 3
FISH_POINTS = {"common": 0, "uncommon": 1, "rare": 2, "epic": 3, "legendary": 5}
GOLDEN_FISH_POINTS = 2
FISH_CAP = 20
KITCHEN_MATCH = 3  # a kitchen the same size as the house
SMALL_KITCHEN_PENALTY = 3  # per size it's smaller
UPGRADE_POINTS = {"greenhouse": 3, "toolshed": 3, "workbench": 3, "maid": 8}
HOLE_PENALTY = 2  # per meter dug under the house
HOLE_CAP = 40


def _rarity(fish_id: str) -> str:
    fish = fish_data.FISH.get(fish_id)
    return fish.rarity if fish else "common"


def score(house, shelf_tiers: list[str], tank: list[dict] = ()) -> int:
    fit = MATERIAL_FIT[house.location]
    points = START + fit.get(house.floor, 0) + fit.get(house.walls, 0)
    points -= SMALL_SAFE_PENALTY * max(0, size_rank(house.size) - size_rank(house.safe_size))
    points += min(TROPHY_CAP, sum(TROPHY_POINTS.get(tier, 1) for tier in shelf_tiers))
    if house.aquarium:
        points += AQUARIUM_POINTS
        points += min(FISH_CAP, sum(FISH_POINTS.get(_rarity(f["fish"]), 0) + (GOLDEN_FISH_POINTS if f.get("golden") else 0)
                                    for f in tank))
    if house.kitchen:
        short = size_rank(house.size) - size_rank(house.kitchen)
        points += KITCHEN_MATCH if short == 0 else -SMALL_KITCHEN_PENALTY * short
    points += sum(UPGRADE_POINTS.get(name, 0) for name in house.upgrades)
    points -= min(HOLE_CAP, HOLE_PENALTY * house.hole)
    if house.locked:
        points -= LOCKED_PENALTY
    return max(0, min(100, points))


def stars(points: int) -> str:
    filled = int(points / 20 + 0.5)  # half up: an average 50 is three stars
    return "★" * filled + "☆" * (5 - filled)


def sale_multiplier(points: int) -> float:
    return 0.5 + points / 250
