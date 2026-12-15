"""Pure logic for /farm -- no discord.py, no Redis. Unlike hunting.py/
digging.py's one-shot pick, farming lets you harvest every plot in the
field (or stop early and cash out what you've already got) -- the slow,
reliable option of the three activities, more clicks for more total
coins instead of one big roll.
"""
import random
from dataclasses import dataclass, field

from .config import FARM_GRID_WIDTH, FARM_GRID_HEIGHT

GRID_SIZE = FARM_GRID_WIDTH * FARM_GRID_HEIGHT


@dataclass(frozen=True)
class Crop:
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
FARM_TABLE = [
    Crop("Pest-ridden plot", "🐛", 15, 0, 0),
    Crop("Carrot", "🥕", 30, 10, 20),
    Crop("Wheat", "🌾", 25, 20, 35),
    Crop("Pumpkin", "🎃", 20, 35, 55),
    Crop("Golden Wheat", "✨🌾", 8, 80, 120),
    Crop("Giant Pumpkin", "👑🎃", 2, 200, 300),
]

_WEIGHTS = [c.weight for c in FARM_TABLE]


def roll(better: bool = False, rng: random.Random | None = None) -> list:
    """A fresh grid. `better` (a house greenhouse) makes "Pest-ridden plot" half as common."""
    weights = [entry.weight / 2 if better and entry.label == "Pest-ridden plot" else entry.weight for entry in FARM_TABLE]
    return (rng or random).choices(FARM_TABLE, weights=weights, k=GRID_SIZE)


@dataclass
class FarmGame:
    plot_crops: list = field(default_factory=lambda: random.choices(FARM_TABLE, weights=_WEIGHTS, k=GRID_SIZE))
    harvested: set = field(default_factory=set)

    def is_fully_harvested(self) -> bool:
        return len(self.harvested) == len(self.plot_crops)

    def harvest(self, index: int) -> Crop:
        """Harvests one plot -- callers (views.py) can call this
        repeatedly across different indices, unlike hunting/digging's
        single pick. Raises if the plot was already harvested; views.py
        is expected to disable a plot's button once clicked, so this is
        a programming-error guard, not a user-facing failure path."""
        if index in self.harvested:
            raise ValueError(f"plot {index} already harvested")
        self.harvested.add(index)
        return self.plot_crops[index]
