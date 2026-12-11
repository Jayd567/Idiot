"""Pure logic for /hunt -- no discord.py, no Redis. Same "decide
everything up front, reveal on click" idiom as gambling/scratch.py: every
spot's catch is rolled the moment the hunt starts, picking a spot just
reveals what was already there.
"""
import random
from dataclasses import dataclass, field

from .config import HUNT_SPOT_COUNT


@dataclass(frozen=True)
class Catch:
    label: str
    emoji: str
    weight: float
    min_reward: int
    max_reward: int

    def roll_reward(self) -> int:
        if self.max_reward <= 0:
            return 0
        return random.randint(self.min_reward, self.max_reward)


# Structural content -- retune directly here, like games/trivia.py's
# question bank or economy/crime.py's CRIME_DEFINITIONS.
HUNT_TABLE = [
    Catch("Nothing but rustling leaves", "🍃", 30, 0, 0),
    Catch("Rabbit", "🐇", 28, 20, 40),
    Catch("Wild Turkey", "🦃", 20, 45, 75),
    Catch("Deer", "🦌", 13, 90, 140),
    Catch("Boar", "🐗", 7, 160, 240),
    Catch("Black Bear", "🐻", 4, 300, 450),
    Catch("Legendary Golden Stag", "✨🦌", 1, 900, 1400),
]

_WEIGHTS = [c.weight for c in HUNT_TABLE]


@dataclass
class HuntGame:
    spot_catches: list = field(default_factory=lambda: random.choices(HUNT_TABLE, weights=_WEIGHTS, k=HUNT_SPOT_COUNT))
    picked_index: int | None = None

    def pick(self, index: int) -> Catch:
        """Reveals (and locks in) the catch at `index`. Callers
        (views.py) only ever call this once per game -- hunting is a
        one-shot pick, unlike farming's harvest-everything."""
        self.picked_index = index
        return self.spot_catches[index]
