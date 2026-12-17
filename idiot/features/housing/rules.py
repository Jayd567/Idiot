"""Pure /house math -- no Redis, no discord.py."""
from .config import FLOORS, LOCATIONS, SIZES, TAX_RATE_PER_DAY, WALLS

DAY = 86_400


def house_price(location: str, size: str) -> int:
    return round(LOCATIONS[location][1] * SIZES[size])


def material_price(floor: str, walls: str, size: str) -> int:
    return round((FLOORS[floor][1] + WALLS[walls][1]) * SIZES[size])


def size_rank(size: str) -> int:
    return list(SIZES).index(size)


def safe_fits(safe_size: str, house_size: str) -> bool:
    return size_rank(safe_size) <= size_rank(house_size)


def daily_tax(price: int) -> int:
    return round(price * TAX_RATE_PER_DAY)


def tax_due(price: int, last_tax_at: float, now: float) -> tuple[int, float]:
    """Tax for every whole day since last_tax_at, and the new last_tax_at.
    The part-day left over carries to the next charge."""
    days = int(max(0.0, now - last_tax_at) // DAY)
    return daily_tax(price) * days, last_tax_at + days * DAY


def maid_state(maid_at: float, chores: list[str], now: float) -> tuple[bool, str | None, float]:
    """(working?, the chore she's on, seconds until that changes)."""
    from .config import MAID_CYCLE, MAID_WORK

    into = (now - maid_at) % MAID_CYCLE
    if into >= MAID_WORK:
        return False, None, MAID_CYCLE - into
    if not chores:
        return True, None, MAID_WORK - into
    slot = MAID_WORK / len(chores)
    index = int(into // slot)
    return True, chores[index], (index + 1) * slot - into
