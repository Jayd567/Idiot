"""Pure logic for Memory Match -- a 4x4 grid of face-down symbols, flip
two at a time to find matching pairs. No discord.py, no Redis; views.py
wires this into a View the same way it wires up minesweeper.py/sokoban.py.
"""
import random
from dataclasses import dataclass, field

from .config import (
    MEMORY_GRID_WIDTH,
    MEMORY_GRID_HEIGHT,
    MEMORY_SYMBOL_POOL,
    MEMORY_BASE_REWARD,
    MEMORY_PAR_ATTEMPTS,
    MEMORY_PENALTY_PER_EXTRA_ATTEMPT,
    MEMORY_MIN_REWARD,
)

CELL_COUNT = MEMORY_GRID_WIDTH * MEMORY_GRID_HEIGHT  # 16 -- must be even (8 pairs)


def _generate_symbols() -> list[str]:
    pair_count = CELL_COUNT // 2
    chosen = random.sample(MEMORY_SYMBOL_POOL, pair_count)
    symbols = chosen * 2
    random.shuffle(symbols)
    return symbols


@dataclass
class MemoryGame:
    symbols: list = field(default_factory=_generate_symbols)
    matched: set = field(default_factory=set)
    first_pick: int | None = None
    # The last two indices that turned out NOT to match -- stays visible
    # (still face-up) until the player's next click, at which point it's
    # hidden again. Doing it lazily like this means there's no need for a
    # background timer to auto-flip them back down.
    pending_mismatch: tuple | None = None
    attempts: int = 0

    def is_won(self) -> bool:
        return len(self.matched) == len(self.symbols)

    def click(self, index: int) -> str:
        """Returns one of "no_op", "revealed_first", "matched",
        "matched_win", "mismatch". Callers (views.py) re-render the whole
        board after every call based on this game's current state, they
        don't need to interpret the string beyond deciding whether to
        show a "you won" banner."""
        if index in self.matched:
            return "no_op"

        # Any new click hides whatever mismatch was left showing from
        # last time -- see the pending_mismatch docstring above.
        if self.pending_mismatch is not None:
            self.pending_mismatch = None

        if self.first_pick is None:
            self.first_pick = index
            return "revealed_first"

        if index == self.first_pick:
            return "no_op"

        self.attempts += 1
        if self.symbols[self.first_pick] == self.symbols[index]:
            self.matched.add(self.first_pick)
            self.matched.add(index)
            self.first_pick = None
            return "matched_win" if self.is_won() else "matched"

        self.pending_mismatch = (self.first_pick, index)
        self.first_pick = None
        return "mismatch"


def compute_reward(attempts: int) -> int:
    """Fewer attempts (pairs of clicks) pays more, floored so a long
    grind still earns something. Perfect play is 8 attempts on a 4x4
    board; MEMORY_PAR_ATTEMPTS gives a little slack before the penalty
    starts biting."""
    extra = max(0, attempts - MEMORY_PAR_ATTEMPTS)
    reward = MEMORY_BASE_REWARD - extra * MEMORY_PENALTY_PER_EXTRA_ATTEMPT
    return max(MEMORY_MIN_REWARD, reward)
