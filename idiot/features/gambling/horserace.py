"""Pure logic for /horserace -- entrant bookkeeping, the race simulation
itself, and rendering the ASCII track. No discord.py, no Redis (the only
money movement -- placing each rider's bet and paying the winner -- goes
through wagering.py, called from views.py/commands.py, not from here).
"""
import random
from dataclasses import dataclass

from .config import HORSE_NAME_POOL, HORSE_RACE_TRACK_LENGTH


@dataclass
class Entrant:
    user_id: int
    display_name: str  # the bettor's Discord display name, for the results list
    horse_name: str
    position: int = 0


def pick_horse_name(already_used: set) -> str:
    available = [name for name in HORSE_NAME_POOL if name not in already_used]
    # Pool is sized comfortably larger than HORSE_RACE_MAX_HORSES, but
    # fall back to a numbered name rather than crashing if it's ever
    # retuned smaller than the max field size.
    if not available:
        return f"Horse #{len(already_used) + 1}"
    return random.choice(available)


def advance(entrants: list[Entrant]) -> None:
    """Moves every entrant forward one tick by a random step, in place."""
    for entrant in entrants:
        entrant.position += random.randint(1, 4)


def find_winner(entrants: list[Entrant], track_length: int = HORSE_RACE_TRACK_LENGTH) -> Entrant | None:
    """Returns the entrant that's crossed the finish line, or None if
    nobody has yet. If more than one crossed in the same tick (possible
    since everyone advances simultaneously), whoever's furthest ahead
    wins; a further tie is broken randomly rather than by e.g. entry
    order, so being first to join never grants a hidden advantage."""
    crossed = [e for e in entrants if e.position >= track_length]
    if not crossed:
        return None
    best_position = max(e.position for e in crossed)
    tied_for_first = [e for e in crossed if e.position == best_position]
    return random.choice(tied_for_first)


def render_track(position: int, track_length: int = HORSE_RACE_TRACK_LENGTH) -> str:
    """e.g. "--🐎------🏁" -- the horse's own progress, dashes for the
    remaining distance, a flag at the finish line."""
    clamped = min(position, track_length)
    return "-" * clamped + "🐎" + "-" * (track_length - clamped) + "🏁"
