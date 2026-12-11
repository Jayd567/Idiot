"""Sokoban puzzle logic -- no Discord, no Redis. A handful of small,
hand-designed levels using standard Sokoban ASCII notation:
    #  wall        (space) floor      .  target
    $  box         *  box already on a target
    @  player      +  player standing on a target

Movement follows classic Sokoban rules: the player steps onto an empty
floor/target tile, or pushes exactly one box (never two stacked) into
the tile beyond it, if that tile is empty/target and not a wall.

Every level below was verified solvable with a brute-force breadth-first
search over (player position, box positions) states before being added
here -- the same one-off verification script used while building this
(deleted after the run, matching this repo's usual test_*.py
convention). If you add a new level, verify it the same way before
shipping it; an unsolvable level has no way to fail loudly on its own,
it just quietly can never be won.
"""
from dataclasses import dataclass

WALL = "#"
TARGET = "."
BOX = "$"
BOX_ON_TARGET = "*"
PLAYER = "@"
PLAYER_ON_TARGET = "+"

# Ordered easiest to hardest; reward scales with index (see
# games/config.py's SOKOBAN_LEVEL_REWARDS).
LEVELS: list[list[str]] = [
    # Level 1: one straight push.
    [
        "#####",
        "#@$.#",
        "#####",
    ],
    # Level 2: one turn -- a single push sends the box straight down
    # onto the target.
    [
        "#####",
        "#@  #",
        "#  $#",
        "## .#",
        "#####",
    ],
    # Level 3: two independent boxes, pushed toward opposite targets.
    [
        "#########",
        "#.$ @ $.#",
        "#########",
    ],
    # Level 4: push right, then reposition and push up twice.
    [
        "######",
        "#  . #",
        "#    #",
        "#@$  #",
        "#    #",
        "######",
    ],
]


@dataclass(frozen=True)
class Point:
    x: int
    y: int

    def moved(self, dx: int, dy: int) -> "Point":
        return Point(self.x + dx, self.y + dy)


DIRECTIONS = {
    "up": (0, -1),
    "down": (0, 1),
    "left": (-1, 0),
    "right": (1, 0),
}


class SokobanGame:
    def __init__(self, level_index: int):
        self.level_index = level_index
        layout = LEVELS[level_index]
        self.width = max(len(row) for row in layout)
        self.height = len(layout)
        self.walls: set[Point] = set()
        self.targets: set[Point] = set()
        self.boxes: set[Point] = set()
        self.player = Point(0, 0)
        self.moves = 0
        for y, row in enumerate(layout):
            for x, ch in enumerate(row):
                p = Point(x, y)
                if ch == WALL:
                    self.walls.add(p)
                elif ch == TARGET:
                    self.targets.add(p)
                elif ch == BOX:
                    self.boxes.add(p)
                elif ch == BOX_ON_TARGET:
                    self.boxes.add(p)
                    self.targets.add(p)
                elif ch == PLAYER:
                    self.player = p
                elif ch == PLAYER_ON_TARGET:
                    self.player = p
                    self.targets.add(p)

    def is_solved(self) -> bool:
        return self.boxes == self.targets

    def try_move(self, direction: str) -> bool:
        """Attempts to move the player one step in `direction`, pushing a
        box if one is in the way and the tile beyond it is free. Returns
        True if the move (or push) actually happened; False if it was
        blocked by a wall, or by a box with nowhere to go."""
        dx, dy = DIRECTIONS[direction]
        target = self.player.moved(dx, dy)
        if target in self.walls:
            return False
        if target in self.boxes:
            beyond = target.moved(dx, dy)
            if beyond in self.walls or beyond in self.boxes:
                return False
            self.boxes.discard(target)
            self.boxes.add(beyond)
        self.player = target
        self.moves += 1
        return True

    def render(self) -> str:
        rows = []
        for y in range(self.height):
            row_chars = []
            for x in range(self.width):
                p = Point(x, y)
                if p in self.walls:
                    row_chars.append("🧱")
                elif p == self.player:
                    row_chars.append("😎" if p in self.targets else "🙂")
                elif p in self.boxes:
                    row_chars.append("✅" if p in self.targets else "📦")
                elif p in self.targets:
                    row_chars.append("❌")
                else:
                    row_chars.append("⬛")
            rows.append("".join(row_chars))
        return "\n".join(rows)
