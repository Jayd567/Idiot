"""Minesweeper board logic -- no Discord, no Redis. A 5x4 grid (20
cells) so the whole board fits as one button per cell (Discord caps a
message at 5 action rows of 5 buttons each = 25 total), with a full row
left over for flag-mode/give-up controls.

Presentation (which emoji/label a cell shows) deliberately lives in
views.py, not here -- this module only knows game state (closed,
flagged, revealed, mine or not), it has no idea what a Discord button
even is.
"""
import random
from dataclasses import dataclass, field

CLOSED = "closed"
REVEALED = "revealed"
FLAGGED = "flagged"


@dataclass
class Board:
    width: int
    height: int
    mines: set[tuple[int, int]]
    state: dict[tuple[int, int], str] = field(default_factory=dict)
    exploded: tuple[int, int] | None = None

    def __post_init__(self):
        for y in range(self.height):
            for x in range(self.width):
                self.state.setdefault((x, y), CLOSED)

    def _neighbors(self, x: int, y: int):
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                nx, ny = x + dx, y + dy
                if 0 <= nx < self.width and 0 <= ny < self.height:
                    yield nx, ny

    def adjacent_mine_count(self, x: int, y: int) -> int:
        return sum(1 for n in self._neighbors(x, y) if n in self.mines)

    def reveal(self, x: int, y: int) -> bool:
        """Reveals (x, y), flood-filling outward through zero-adjacent
        cells same as real Minesweeper. Returns True if this hit a mine
        (game over) -- caller should stop accepting moves and show the
        full board when this happens."""
        pos = (x, y)
        if self.state[pos] != CLOSED:
            return False
        if pos in self.mines:
            self.state[pos] = REVEALED
            self.exploded = pos
            return True

        stack = [pos]
        while stack:
            cx, cy = stack.pop()
            if self.state[(cx, cy)] == REVEALED:
                continue
            self.state[(cx, cy)] = REVEALED
            if self.adjacent_mine_count(cx, cy) == 0:
                for n in self._neighbors(cx, cy):
                    if self.state[n] == CLOSED and n not in self.mines:
                        stack.append(n)
        return False

    def toggle_flag(self, x: int, y: int) -> None:
        pos = (x, y)
        if self.state[pos] == CLOSED:
            self.state[pos] = FLAGGED
        elif self.state[pos] == FLAGGED:
            self.state[pos] = CLOSED

    def is_won(self) -> bool:
        """Classic Minesweeper win condition: every non-mine cell has
        been revealed (flags are just a memory aid, not required)."""
        return all(
            self.state[pos] == REVEALED
            for pos in self.state
            if pos not in self.mines
        )

    def cell_kind(self, x: int, y: int, reveal_all: bool = False) -> tuple[str, int | None]:
        """Returns (kind, count): kind is one of "closed", "flagged",
        "mine", "exploded", or "number" (with count set to the adjacent
        mine count, 0-8). `reveal_all` is used once the game has ended
        (win or loss) to show every mine regardless of its own state."""
        pos = (x, y)
        if reveal_all and pos in self.mines:
            return ("exploded" if pos == self.exploded else "mine", None)
        state = self.state[pos]
        if state == FLAGGED:
            return ("flagged", None)
        if state == CLOSED:
            return ("closed", None)
        return ("number", self.adjacent_mine_count(x, y))


def generate_board(width: int, height: int, mine_count: int) -> Board:
    all_cells = [(x, y) for y in range(height) for x in range(width)]
    mines = set(random.sample(all_cells, min(mine_count, len(all_cells))))
    return Board(width=width, height=height, mines=mines)
