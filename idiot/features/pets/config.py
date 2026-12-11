"""Species definitions, care timing, and the maul fine. Species are
structural (like gambling/config.py's SLOTS_SYMBOLS) -- price/tier/
defense chance define each species' whole personality, not a single
tunable knob, so retune PET_SPECIES directly in this file. Timing and the
fine ARE plain env-overridable numbers.
"""
import os
from dataclasses import dataclass


def _int_env(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)))


def _float_env(name: str, default: float) -> float:
    return float(os.environ.get(name, str(default)))


@dataclass(frozen=True)
class PetSpecies:
    name: str
    emoji: str
    price: int
    tier: int  # 0 = novelty (Rock), 1 = starter pet, 2-3 = defense-capable
    defense_chance: float  # 0.0 for anything that can't defend its owner
    # True for exactly one species (Rock): never decays, always "cared
    # for" by definition, can never run away/die and never defends
    # either (nothing to be a passive threat with).
    maintenance_free: bool = False


PET_SPECIES: dict[str, PetSpecies] = {
    "rock":   PetSpecies("Rock",   "🪨", price=20,   tier=0, defense_chance=0.0,  maintenance_free=True),
    "dog":    PetSpecies("Dog",    "🐕", price=150,  tier=1, defense_chance=0.0),
    "cat":    PetSpecies("Cat",    "🐈", price=150,  tier=1, defense_chance=0.0),
    "wolf":   PetSpecies("Wolf",   "🐺", price=1500, tier=2, defense_chance=0.15),
    "dragon": PetSpecies("Dragon", "🐉", price=8000, tier=3, defense_chance=0.35),
}

# --- Care timing -----------------------------------------------------------

# Feed/wash/play each have their own independent per-action cooldown --
# slightly under 24h so "once a day" doesn't slowly drift later and later
# depending on exactly when you happen to click.
CARE_ACTION_COOLDOWN_HOURS = _float_env("PETS_CARE_ACTION_COOLDOWN_HOURS", 20.0)

# Each of hunger/cleanliness/happiness decays linearly from 100 (right
# after its matching action) down to 0 over this many hours since that
# action was last done.
STAT_DECAY_HOURS = _float_env("PETS_STAT_DECAY_HOURS", 48.0)

# A stat sitting at 0 (fully neglected) for this much longer is what
# actually makes the pet run away/die -- so total neglect time before
# losing a pet is roughly STAT_DECAY_HOURS + ABANDON_GRACE_HOURS (2 days
# to bottom out, then another day of being ignored at rock bottom).
ABANDON_GRACE_HOURS = _float_env("PETS_ABANDON_GRACE_HOURS", 24.0)

# A pet only defends its owner while it's actually being taken care of --
# average of hunger/cleanliness/happiness has to be at least this high,
# so a neglected Dragon that's about to run away doesn't still mysteriously
# maul people for you.
DEFENSE_CARE_THRESHOLD = _float_env("PETS_DEFENSE_CARE_THRESHOLD", 50.0)

# --- The maul fine -----------------------------------------------------

# On a successful maul, the attacker is fined a random fraction of their
# OWN balance in this range -- deliberately heavier than /rob's own
# failure fine (ECONOMY_ROB_FAILURE_FINE_FRACTION, default 0.10), since
# getting mauled by someone's Dragon is meant to really hurt. Same sink
# shape as every other fine in this bot: it goes to the treasury, not to
# the pet's owner -- paying the owner would turn "get your pet to defend
# you" into a way to bait robs for profit, which isn't the point.
MAUL_FINE_MIN_FRACTION = _float_env("PETS_MAUL_FINE_MIN_FRACTION", 0.20)
MAUL_FINE_MAX_FRACTION = _float_env("PETS_MAUL_FINE_MAX_FRACTION", 0.35)
