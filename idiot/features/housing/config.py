"""Prices and limits for /house. Everything here is game content except
the tax rate, which also reads from the environment. Base prices move day
to day; see market.py."""
import os


def _float_env(name: str, default: float) -> float:
    return float(os.environ.get(name, str(default)))


# key -> (label, price of a small house there)
LOCATIONS = {
    "slums": ("Slums", 5_000),
    "neighborhood": ("Neighborhood", 15_000),
    "countryside": ("Countryside", 12_000),
    "luxury": ("Luxury District", 60_000),
    "island": ("Private Island", 200_000),
}

# Size order matters: a safe fits in its own size of house or bigger.
SIZES = {"small": 1.0, "medium": 2.5, "large": 6.0}
SIZE_LABELS = {"small": "Small", "medium": "Medium", "large": "Large"}

# Picked at purchase. They do nothing yet; house rating will use them.
FLOORS = {
    "carpet": ("Carpet", 0),
    "wood": ("Wood", 1_000),
    "tile": ("Tile", 1_500),
    "marble": ("Marble", 5_000),
}
WALLS = {
    "drywall": ("Drywall", 0),
    "wallpaper": ("Wallpaper", 800),
    "brick": ("Brick", 2_000),
    "marble": ("Marble", 6_000),
}

SAFE_CAPACITY = {"small": 25_000, "medium": 100_000, "large": 500_000}
SECURITY_LABELS = {"low": "Low", "medium": "Medium", "max": "Maximum"}
# Chance a house robbery gets into the safe.
SAFE_ROB_CHANCE = {"low": 0.35, "medium": 0.20, "max": 0.10}
SAFE_PRICE = {
    ("small", "low"): 0, ("small", "medium"): 3_000, ("small", "max"): 8_000,
    ("medium", "low"): 6_000, ("medium", "medium"): 12_000, ("medium", "max"): 25_000,
    ("large", "low"): 20_000, ("large", "medium"): 40_000, ("large", "max"): 80_000,
}

STORAGE_SLOTS = {"small": 5, "medium": 10, "large": 20}  # distinct items, any amount each
SHELF_SLOTS = 10

TAX_RATE_PER_DAY = _float_env("HOUSING_TAX_RATE_PER_DAY", 0.005)

ROB_MIN_SAFE = 50
ROB_STEAL = (0.05, 0.25)

# Upgrades: key -> (label, price).
UPGRADES = {
    "aquarium": ("Aquarium", 10_000),
    "kitchen_small": ("Small kitchen", 5_000),
    "kitchen_medium": ("Medium kitchen", 15_000),
    "kitchen_large": ("Central kitchen", 40_000),
    "greenhouse": ("Greenhouse", 25_000),
    "toolshed": ("Toolshed", 20_000),
    "mine": ("Mine", 30_000),
    "workbench": ("Factory workbench", 15_000),
    "maid": ("Robot Maid", 250_000),
}
# Upgrades you either have or don't (the rest are the aquarium and kitchens).
FLAG_UPGRADES = ("greenhouse", "toolshed", "mine", "workbench", "maid")

GREENHOUSE_FARM_COOLDOWN = 20 * 60
GREENHOUSE_BONUS = 0.40
TOOLSHED_BONUS = 0.50
MINE_COOLDOWN = 3_600
FILL_COST_PER_METER = 2_000
WORKBENCH_DISCOUNT = 0.25

# The Robot Maid works 12 hours, then charges for 12, splitting her working
# hours evenly between up to three chores.
MAID_CYCLE = 24 * 3_600
MAID_WORK = 12 * 3_600
MAID_CHORE_SLOTS = 3
CHORES = {
    "guard": "Guard the safe",
    "pet": "Look after the pet",
    "bills": "Pay the bills",
    "garden": "Tend the greenhouse",
    "tools": "Sharpen the tools",
}
MAID_GUARD = 0.10  # off a robbery's chance while she's guarding
MAID_CHORE_BONUS = 0.20  # on farm or dig pay while she's on that chore
TANK_SIZE = 5
KITCHEN_LABELS = {"small": "Small", "medium": "Medium", "large": "Central"}
# Hunted animals you can cook: label -> (cooldown cut, seconds it lasts, smallest kitchen it fits in).
MEALS = {
    "Rabbit": (0.10, 3_600, "small"),
    "Wild Turkey": (0.15, 3_600, "small"),
    "Deer": (0.20, 7_200, "medium"),
    "Boar": (0.25, 7_200, "medium"),
    "Black Bear": (0.30, 10_800, "large"),
    "Legendary Golden Stag": (0.40, 14_400, "large"),
}

SLEEP_SECONDS = 600
SLEEP_EVERY_SECONDS = 6 * 3_600
RESTED_BONUS = 0.25
RESTED_SECONDS = 3_600
