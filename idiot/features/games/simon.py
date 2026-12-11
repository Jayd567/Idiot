"""Pure logic for Simon Says -- a growing color-sequence memory game. No
discord.py, no Redis; views.py wires this into a View with an animated
flash phase followed by an input phase.
"""
import random
from dataclasses import dataclass, field

from .config import SIMON_COLORS, SIMON_START_LENGTH, SIMON_MAX_LENGTH


def _generate_sequence() -> list[str]:
    return [random.choice(SIMON_COLORS) for _ in range(SIMON_START_LENGTH)]


@dataclass
class SimonGame:
    sequence: list = field(default_factory=_generate_sequence)
    # How many of the current sequence's colors the player has correctly
    # clicked so far, this round.
    input_progress: int = 0
    # Rounds fully completed (sequence extended after a perfect input) --
    # this is what the reward scales on.
    rounds_completed: int = 0
    failed: bool = False

    def is_complete(self) -> bool:
        """True once the player has survived SIMON_MAX_LENGTH rounds."""
        return self.rounds_completed >= (SIMON_MAX_LENGTH - SIMON_START_LENGTH + 1)

    def click(self, color: str) -> str:
        """Returns one of "correct", "round_complete", "wrong". Callers
        extend the sequence and reset input_progress themselves after a
        "round_complete" (so they can control when the next flash phase
        plays), rather than this method doing it eagerly."""
        if self.failed:
            return "wrong"

        expected = self.sequence[self.input_progress]
        if color != expected:
            self.failed = True
            return "wrong"

        self.input_progress += 1
        if self.input_progress == len(self.sequence):
            self.rounds_completed += 1
            return "round_complete"
        return "correct"

    def extend(self) -> None:
        self.sequence.append(random.choice(SIMON_COLORS))
        self.input_progress = 0
