"""Pure logic for /dig -- no discord.py, no Redis. Same shape as
hunting.py: every spot's find is rolled the moment the dig starts,
picking a spot just reveals what was already buried there.
"""
import random
from dataclasses import dataclass, field

from .config import DIG_GRID_WIDTH, DIG_GRID_HEIGHT

GRID_SIZE = DIG_GRID_WIDTH * DIG_GRID_HEIGHT


@dataclass(frozen=True)
class Find:
    label: str
    emoji: str
    weight: float
    min_reward: int
    max_reward: int

    def roll_reward(self) -> int:
        if self.max_reward <= 0:
            return 0
        return random.randint(self.min_reward, self.max_reward)


# Structural content -- retune directly here.
DIG_TABLE = [
    Find("Just dirt", "🕳️", 35, 0, 0),
    Find("Earthworm", "🪱", 20, 5, 15),
    Find("Rusty coins", "🪙", 20, 30, 60),
    Find("Gemstone", "💎", 14, 100, 180),
    Find("Ancient relic", "🏺", 8, 300, 500),
    Find("Buried treasure chest", "💰", 3, 1000, 1500),
]

_WEIGHTS = [f.weight for f in DIG_TABLE]


def roll(better: bool = False, rng: random.Random | None = None) -> list:
    """A fresh grid. `better` (a house toolshed) makes "Just dirt" half as common."""
    weights = [entry.weight / 2 if better and entry.label == "Just dirt" else entry.weight for entry in DIG_TABLE]
    return (rng or random).choices(DIG_TABLE, weights=weights, k=GRID_SIZE)


@dataclass
class DigGame:
    spot_finds: list = field(default_factory=lambda: random.choices(DIG_TABLE, weights=_WEIGHTS, k=GRID_SIZE))
    picked_index: int | None = None

    def pick(self, index: int) -> Find:
        """One-shot pick, same as hunting.py's HuntGame.pick() -- only
        ever called once per game."""
        self.picked_index = index
        return self.spot_finds[index]
