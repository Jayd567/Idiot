"""Each player's modifier collection: milestones, the offers they earn, and
which 3 modifiers their factory runs."""
import json
import random

from idiot.features.economy import atomic

from . import store
from .config import MARKET_DEPTH
from .modifier_list import MODIFIERS, get
from .modifiers import RARITIES, Context, Effects, Modifier
from .store import Refused

SLOTS = 3
OFFER_SIZE = 3
FIRST_GAP = 250
GAP_GROWTH = 1.35
BASE_WEIGHTS = {"common": 55, "uncommon": 28, "rare": 13, "legendary": 4}
MAX_LEGENDARY_WEIGHT = 12
BUSY = "Wait until the shift's done to change modifiers."


def owned_key(user_id: int) -> str:
    return f"factory:mods:{user_id}"


def offers_key(user_id: int) -> str:
    return f"factory:offers:{user_id}"


def next_gap(milestones_hit: int, rng: random.Random = random) -> int:
    return round(FIRST_GAP * GAP_GROWTH ** milestones_hit * rng.uniform(0.8, 1.25))


def offer_weights(milestones_hit: int) -> dict[str, int]:
    """Every 5 milestones moves 4 points off common: 3 to rare, 1 to legendary."""
    steps = min(milestones_hit // 5, MAX_LEGENDARY_WEIGHT - BASE_WEIGHTS["legendary"])
    weights = dict(BASE_WEIGHTS)
    weights["common"] -= 4 * steps
    weights["rare"] += 3 * steps
    weights["legendary"] += steps
    return weights


def _nearest_first(rarity: str) -> list[str]:
    index = RARITIES.index(rarity)
    order = [rarity]
    for distance in range(1, len(RARITIES)):
        for candidate in (index - distance, index + distance):
            if 0 <= candidate < len(RARITIES):
                order.append(RARITIES[candidate])
    return order


def roll_offer(owned: set[str], milestones_hit: int, rng: random.Random = random) -> list[str]:
    """Up to 3 different modifiers the player doesn't have. A rarity with
    nothing left falls back to the nearest one, lower first."""
    left = {r: [m.id for m in MODIFIERS.values() if m.rarity == r and m.id not in owned] for r in RARITIES}
    weights = offer_weights(milestones_hit)
    offer = []
    for _ in range(OFFER_SIZE):
        rolled = rng.choices(list(weights), weights=list(weights.values()))[0]
        for rarity in _nearest_first(rolled):
            if left[rarity]:
                choice = rng.choice(left[rarity])
                left[rarity].remove(choice)
                offer.append(choice)
                break
    return offer


async def owned(redis_client, user_id: int) -> list[str]:
    have = {atomic.to_str(raw) for raw in await redis_client.smembers(owned_key(user_id))}
    return [mod_id for mod_id in MODIFIERS if mod_id in have]


async def _waiting(redis_client, user_id: int) -> list[list[str]]:
    return [json.loads(atomic.to_str(raw)) for raw in await redis_client.lrange(offers_key(user_id), 0, -1)]


async def pending_offer(redis_client, user_id: int) -> list[str] | None:
    raw = await redis_client.lindex(offers_key(user_id), 0)
    return None if raw is None else json.loads(atomic.to_str(raw))


async def check_milestones(redis_client, owner_id: int, rng: random.Random = random) -> int:
    """Counts any milestones the factory's lifetime crates have passed and
    queues an offer for each. Returns how many were reached."""
    async with store.lock(owner_id):
        factory = await store.load(redis_client, owner_id)
        if factory is None:
            return 0
        reached = 0
        while factory.lifetime_crates >= factory.next_milestone:
            reached += 1
            factory.milestones_hit += 1
            factory.next_milestone += next_gap(factory.milestones_hit, rng)
            taken = set(await owned(redis_client, owner_id))
            taken |= {mod_id for offer in await _waiting(redis_client, owner_id) for mod_id in offer}
            offer = roll_offer(taken, factory.milestones_hit, rng)
            if offer:
                await redis_client.rpush(offers_key(owner_id), json.dumps(offer))
        if reached:
            await store.save(redis_client, factory)
        return reached


async def pick(redis_client, user_id: int, mod_id: str) -> Modifier:
    async with store.lock(user_id):
        offer = await pending_offer(redis_client, user_id)
        if not offer or mod_id not in offer:
            raise Refused("That one isn't on offer.")
        await redis_client.sadd(owned_key(user_id), mod_id)
        await redis_client.lpop(offers_key(user_id))
        return get(mod_id)


async def _editable(redis_client, user_id: int, now: float) -> store.Factory:
    from . import monopoly  # monopoly imports this module

    factory = await store.load(redis_client, user_id)
    if factory is None:
        raise Refused("You don't have a factory yet. Build one with `/factory build`.")
    if store.is_busy(factory, now):
        raise Refused(BUSY)
    if factory.monopoly_id:
        merged = await monopoly.load(redis_client, factory.monopoly_id)
        if merged is not None and store.is_busy(merged, now):
            raise Refused(BUSY)
    return factory


def _check_slot(slot: int) -> None:
    if not 1 <= slot <= SLOTS:
        raise Refused(f"Pick a slot from 1 to {SLOTS}.")


async def equip(redis_client, user_id: int, mod_id: str, slot: int, now: float) -> None:
    _check_slot(slot)
    async with store.lock(user_id):
        factory = await _editable(redis_client, user_id, now)
        if get(mod_id) is None or not await redis_client.sismember(owned_key(user_id), mod_id):
            raise Refused("You haven't collected that modifier.")
        if mod_id in factory.equipped and factory.equipped.index(mod_id) != slot - 1:
            raise Refused(f"It's already in slot {factory.equipped.index(mod_id) + 1}.")
        factory.equipped[slot - 1] = mod_id
        await store.save(redis_client, factory)


async def unequip(redis_client, user_id: int, slot: int, now: float) -> None:
    _check_slot(slot)
    async with store.lock(user_id):
        factory = await _editable(redis_client, user_id, now)
        factory.equipped[slot - 1] = None
        await store.save(redis_client, factory)


async def player_effects(redis_client, user_id: int) -> Effects:
    """The player's own 3, for things outside a shift (market depth,
    material finds)."""
    factory = await store.load(redis_client, user_id)
    if factory is None:
        return Effects()
    return store.equipped_effects(factory, Context(size=factory.size))


async def market_depth(redis_client, user_id: int) -> float:
    return MARKET_DEPTH * (await player_effects(redis_client, user_id)).mult("market")
