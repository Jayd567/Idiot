"""The 7 restaurant menus and every tunable number for /restaurant.
Menus are structural content -- retune directly here, like
activities/hunting.py's HUNT_TABLE or economy/crime.py's
CRIME_DEFINITIONS -- not via env vars. Every menu includes an item
literally named "Boneless Wings"; that exact string is what orders.py
checks to decide whether the choke roll applies. Other wing items (e.g.
"Bone-In Wings") are safe -- it's specifically the "boneless" ones that
turn out not to be.

Every menu item also carries an ITEM_BUFF_PROFILES entry keyed by its
own name (not by restaurant+item, since e.g. "Boneless Wings" gets the
same buff everywhere it appears, just at a different price) -- ordering
and eating IS one action here (see orders.py), so there's no separate
/eat step or made-up snack menu the way there used to be. Three kinds of
profile, on purpose, so ordering food isn't just "always a gambling
nudge":
  - "gambling": drinks/light treats -- same mechanic as a Lucky Trinket,
    a small % bonus (capped) on gambling win payouts for a while.
  - "energy": heavy mains/combos -- same idea, but on /work/beg/crime/
    mini-game/activity payouts instead (economy/buffs.py's
    activate_energy_boost/apply_energy_boost).
  - "none": plain sides/condiments -- just flavor, like real food isn't
    always secretly magic.
"""
import os
from dataclasses import dataclass


def _int_env(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)))


def _float_env(name: str, default: float) -> float:
    return float(os.environ.get(name, str(default)))


@dataclass(frozen=True)
class ItemBuffProfile:
    kind: str  # "gambling", "energy", or "none"
    boost_fraction: float = 0.0
    max_bonus: int = 0
    duration_seconds: int = 0


RESTAURANT_MENUS: dict[str, dict[str, int]] = {
    "KFC": {
        "Boneless Wings": 120,
        "Bucket of Fried Chicken": 350,
        "Mashed Potatoes & Gravy": 60,
        "Biscuit": 40,
        "Famous Bowl": 150,
    },
    "Popeyes": {
        "Boneless Wings": 130,
        "Spicy Chicken Sandwich": 140,
        "Red Beans and Rice": 70,
        "Cajun Fries": 55,
        "Blackened Tenders": 160,
    },
    "Chick-fil-A": {
        "Boneless Wings": 110,
        "Chicken Sandwich": 130,
        "Waffle Fries": 50,
        "Nuggets (12ct)": 145,
        "Milkshake": 65,
    },
    "Wendy's": {
        "Boneless Wings": 115,
        "Baconator": 220,
        "Frosty": 45,
        "Spicy Chicken Sandwich": 135,
        "4 for $4 Combo": 180,
    },
    "Raising Cane's": {
        "Boneless Wings": 125,
        "Box Combo": 200,
        "Texas Toast": 30,
        "Crinkle Fries": 50,
        "Cane's Sauce (extra)": 20,
    },
    "Church's Chicken": {
        "Boneless Wings": 105,
        "Original Leg & Thigh Combo": 190,
        "Honey Butter Biscuit": 35,
        "Jalapeno Bombers": 60,
    },
    "Buffalo Wild Wings": {
        "Boneless Wings": 150,
        "Traditional Wings (Bone-In)": 400,
        "Loaded Nachos": 175,
        "Onion Rings": 65,
        "Beer Battered Fries": 55,
    },
}

# One entry per unique item name that appears anywhere in RESTAURANT_MENUS
# above. An item with no entry here (there shouldn't be any, but orders.py
# treats a missing lookup the same as "none") just gets flavor text, same
# as an explicit "none" profile.
ITEM_BUFF_PROFILES: dict[str, ItemBuffProfile] = {
    # Wings -- the running joke item, and its Bone-In/loaded-nachos cousins:
    # a small gambling nudge, wing-night-at-the-bar flavor.
    "Boneless Wings": ItemBuffProfile("gambling", 0.015, 15, 10 * 60),
    "Traditional Wings (Bone-In)": ItemBuffProfile("gambling", 0.02, 20, 12 * 60),
    "Loaded Nachos": ItemBuffProfile("gambling", 0.015, 15, 10 * 60),
    "Jalapeno Bombers": ItemBuffProfile("gambling", 0.01, 10, 8 * 60),

    # Drinks -- small gambling nudge, same idea as the old snack menu's
    # Coffee/Energy Drink.
    "Milkshake": ItemBuffProfile("gambling", 0.01, 10, 10 * 60),
    "Frosty": ItemBuffProfile("gambling", 0.01, 10, 10 * 60),

    # Heavy mains/combos -- big enough to actually fill you up, so they
    # nudge your next stretch of /work-type payouts instead.
    "Bucket of Fried Chicken": ItemBuffProfile("energy", 0.07, 25, 20 * 60),
    "Famous Bowl": ItemBuffProfile("energy", 0.05, 20, 15 * 60),
    "Blackened Tenders": ItemBuffProfile("energy", 0.05, 20, 15 * 60),
    "Chicken Sandwich": ItemBuffProfile("energy", 0.04, 15, 12 * 60),
    "Spicy Chicken Sandwich": ItemBuffProfile("energy", 0.04, 15, 12 * 60),
    "Nuggets (12ct)": ItemBuffProfile("energy", 0.04, 15, 12 * 60),
    "Baconator": ItemBuffProfile("energy", 0.07, 25, 20 * 60),
    "4 for $4 Combo": ItemBuffProfile("energy", 0.05, 18, 15 * 60),
    "Box Combo": ItemBuffProfile("energy", 0.06, 22, 18 * 60),
    "Original Leg & Thigh Combo": ItemBuffProfile("energy", 0.06, 22, 18 * 60),

    # Plain sides/condiments -- just flavor, on purpose (see this file's
    # module docstring for why not everything should be magic).
    "Mashed Potatoes & Gravy": ItemBuffProfile("none"),
    "Biscuit": ItemBuffProfile("none"),
    "Red Beans and Rice": ItemBuffProfile("none"),
    "Cajun Fries": ItemBuffProfile("none"),
    "Waffle Fries": ItemBuffProfile("none"),
    "Texas Toast": ItemBuffProfile("none"),
    "Crinkle Fries": ItemBuffProfile("none"),
    "Cane's Sauce (extra)": ItemBuffProfile("none"),
    "Honey Butter Biscuit": ItemBuffProfile("none"),
    "Onion Rings": ItemBuffProfile("none"),
    "Beer Battered Fries": ItemBuffProfile("none"),
}

# --- Order outcome odds ----------------------------------------------------

# The bit. 1 in 750,000 per Boneless Wings order.
CHOKE_CHANCE = _float_env("RESTAURANT_CHOKE_CHANCE", 1 / 750_000)
HOSPITAL_BILL_MIN = _int_env("RESTAURANT_HOSPITAL_BILL_MIN", 500)
HOSPITAL_BILL_MAX = _int_env("RESTAURANT_HOSPITAL_BILL_MAX", 5_000)

FREE_MEAL_CHANCE = _float_env("RESTAURANT_FREE_MEAL_CHANCE", 0.05)
