"""Building materials turned up by /dig, /farm and /hunt, on top of their
normal find."""
import random

from idiot.features.economy import inventory
from idiot.features.economy.items import get_item

from .config import MATERIAL_DROP_CHANCE


async def maybe_drop(redis_client, user_id: int, item_id: str, rng: random.Random = random) -> bool:
    from .collection import player_effects  # collection pulls in the whole factory package

    chance = MATERIAL_DROP_CHANCE * (await player_effects(redis_client, user_id)).mult("materials")
    if rng.random() >= chance:
        return False
    await inventory.add_item(redis_client, user_id, item_id, 1)
    return True


def found_line(item_id: str) -> str:
    item = get_item(item_id)
    return f"{item.emoji} You also found some **{item.name}**."
