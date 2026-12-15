"""Two players merging their factories into one business.

While merged, both factories are frozen and the monopoly runs shifts in
their place with both crews: 15% more output and a market that dips less
when it sells. Either owner can run it. Crates are split by how much each
owner paid toward shifts over the last week.
"""
import math
import random
import time
import uuid
from dataclasses import dataclass, field

from idiot.features.economy import atomic, inventory
from idiot.features.economy.items import CRATE_TIERS, SCRAP_METAL
from idiot.moderation.joinraid import created_at

from . import collection, market, modifier_list, shifts, store
from .config import (
    MARKET_DEPTH, MONOPOLY_BONUS, MONOPOLY_COOLDOWN_SECONDS, MONOPOLY_DEPTH_FACTOR, MONOPOLY_IDLE_SECONDS,
    MONOPOLY_MIN_ACCOUNT_DAYS, MONOPOLY_MIN_MEMBER_DAYS,
)
from .modifiers import Context, Effects, resolve
from .store import Refused, Works

DAY = 86400
SHARE_WINDOW = 7 * DAY
DEPTH = MARKET_DEPTH * MONOPOLY_DEPTH_FACTOR


@dataclass
class Monopoly(Works):
    id: str = ""
    name: str = ""
    owners: list = field(default_factory=list)
    guild_id: int = 0
    paid: dict = field(default_factory=dict)  # str(owner id) -> [[time, coins], ...]
    sold_total: int = 0
    last_seen: dict = field(default_factory=dict)  # str(owner id) -> time


def _key(monopoly_id: str) -> str:
    return f"factory:monopoly:{monopoly_id}"


def _board_key(guild_id: int) -> str:
    return f"factory:monopolies:{guild_id}"


def _cooldown_key(user_id: int) -> str:
    return f"factory:monopoly-cooldown:{user_id}"


def _lock(monopoly_id: str):
    return atomic.lock_for(_key(monopoly_id))


async def load(redis_client, monopoly_id: str) -> Monopoly | None:
    raw = await redis_client.get(_key(monopoly_id))
    return None if raw is None else store.from_json(Monopoly, raw)


async def save(redis_client, monopoly: Monopoly) -> None:
    await redis_client.set(_key(monopoly.id), store.to_json(monopoly))


async def of_user(redis_client, user_id: int) -> Monopoly | None:
    factory = await store.load(redis_client, user_id)
    if factory is None or not factory.monopoly_id:
        return None
    return await load(redis_client, factory.monopoly_id)


async def _require(redis_client, user_id: int) -> Monopoly:
    monopoly = await of_user(redis_client, user_id)
    if monopoly is None:
        raise Refused("You're not in a monopoly.")
    return monopoly


def partner_of(monopoly: Monopoly, user_id: int) -> int:
    return next(owner for owner in monopoly.owners if owner != user_id)


async def on_cooldown(redis_client, user_id: int, now: float | None = None) -> bool:
    raw = await redis_client.get(_cooldown_key(user_id))
    return raw is not None and float(atomic.to_str(raw)) > (time.time() if now is None else now)


async def _start_cooldown(redis_client, user_id: int, now: float) -> None:
    await redis_client.set(_cooldown_key(user_id), str(now + MONOPOLY_COOLDOWN_SECONDS), ex=MONOPOLY_COOLDOWN_SECONDS)


async def can_merge(redis_client, a, b, now: float) -> str | None:
    """Why these two members can't merge right now, or None if they can."""
    if a.id == b.id:
        return "You can't merge with yourself."
    factories = [await store.load(redis_client, who.id) for who in (a, b)]
    if None in factories:
        return "You both need a factory first."
    if any(factory.monopoly_id for factory in factories):
        return "One of you is already in a monopoly."
    for who in (a, b):
        if await on_cooldown(redis_client, who.id, now):
            return "One of you left a monopoly recently and is still on cooldown."
    if any(store.is_busy(factory, now) for factory in factories):
        return "Wait until neither of you has a shift running or a factory broken down."
    if any(now - created_at(who.id) < MONOPOLY_MIN_ACCOUNT_DAYS * DAY for who in (a, b)):
        return f"Both accounts need to be at least {MONOPOLY_MIN_ACCOUNT_DAYS} days old."
    if any(who.joined_at is None or now - who.joined_at.timestamp() < MONOPOLY_MIN_MEMBER_DAYS * DAY for who in (a, b)):
        return f"You both need to have been in this server for at least {MONOPOLY_MIN_MEMBER_DAYS} days."
    return None


async def merge(redis_client, a, b, name: str, guild_id: int, now: float) -> Monopoly:
    first, second = sorted((a.id, b.id))
    async with store.lock(first), store.lock(second):
        reason = await can_merge(redis_client, a, b, now)
        if reason:
            raise Refused(reason)
        monopoly = Monopoly(
            id=uuid.uuid4().hex[:12], name=name, owners=[a.id, b.id], guild_id=guild_id,
            last_shift_end=now, last_seen={str(a.id): now, str(b.id): now},
        )
        for who in (a, b):
            factory = await store.load(redis_client, who.id)
            # Crates still waiting in a factory go to its owner, not the monopoly.
            store.gather(factory, now)
            for tier, count in store.take_stored(factory).items():
                await inventory.add_item(redis_client, who.id, CRATE_TIERS[tier], count)
                factory.lifetime_crates += count
            factory.monopoly_id = monopoly.id
            await store.save(redis_client, factory)
        await save(redis_client, monopoly)
        await redis_client.zadd(_board_key(guild_id), {monopoly.id: 0})
        return monopoly


async def equipped_effects(redis_client, monopoly: Monopoly, ctx: Context) -> Effects:
    """Both owners' equipped modifiers together (up to 6), each judged
    against its own owner's factory size."""
    equipped = []
    for owner in monopoly.owners:
        factory = await store.load(redis_client, owner)
        if factory is None:
            continue
        mods = [modifier_list.get(mod_id) for mod_id in factory.equipped if mod_id]
        equipped += [(mod, factory.size) for mod in mods if mod]
    return resolve(equipped, ctx)


async def _base_crew(redis_client, monopoly: Monopoly) -> int:
    total = 0
    for owner in monopoly.owners:
        factory = await store.load(redis_client, owner)
        total += shifts.SIZES[factory.size].max_crew
    return total


async def crew_limit(redis_client, monopoly: Monopoly) -> int:
    crew = (await equipped_effects(redis_client, monopoly, Context())).crew
    return await _base_crew(redis_client, monopoly) + int(crew)


async def market_depth(redis_client, monopoly: Monopoly) -> float:
    return DEPTH * (await equipped_effects(redis_client, monopoly, Context())).mult("market")


async def _credit(redis_client, crates: dict[int, int], mine: dict[int, int], user_id: int, partner: int) -> None:
    """Counts handed-out crates toward each owner's milestones."""
    own = sum(mine.values())
    for owner, count in ((user_id, own), (partner, sum(crates.values()) - own)):
        if count:
            async with store.lock(owner):
                factory = await store.load(redis_client, owner)
                factory.lifetime_crates += count
                await store.save(redis_client, factory)


def shares(monopoly: Monopoly, now: float) -> dict[int, float]:
    paid = {
        owner: sum(coins for when, coins in monopoly.paid.get(str(owner), []) if now - when < SHARE_WINDOW)
        for owner in monopoly.owners
    }
    total = sum(paid.values())
    if total <= 0:
        return {owner: 1 / len(monopoly.owners) for owner in monopoly.owners}
    return {owner: coins / total for owner, coins in paid.items()}


async def touch(redis_client, monopoly_id: str, user_id: int, now: float) -> None:
    async with _lock(monopoly_id):
        monopoly = await load(redis_client, monopoly_id)
        if monopoly is not None:
            monopoly.last_seen[str(user_id)] = now
            await save(redis_client, monopoly)


async def start(redis_client, user_id: int, workers: int, hours: int, scalar: float, now: float,
                rng: random.Random = random) -> Monopoly:
    monopoly = await _require(redis_client, user_id)
    base = await _base_crew(redis_client, monopoly)
    limit = await crew_limit(redis_client, monopoly)
    effects = await equipped_effects(redis_client, monopoly, Context(hours=hours, workers=workers, max_crew=limit))
    async with _lock(monopoly.id):
        monopoly = await load(redis_client, monopoly.id)
        cost = store.begin_shift(monopoly, workers, hours, base, scalar, now, rng, MONOPOLY_BONUS, effects)
        await store.charge(redis_client, user_id, cost, "this shift's wages and supplies")
        monopoly.shift.paid_by = user_id
        history = monopoly.paid.setdefault(str(user_id), [])
        history.append([now, cost])
        monopoly.paid[str(user_id)] = [entry for entry in history if now - entry[0] < SHARE_WINDOW]
        monopoly.last_seen[str(user_id)] = now
        await save(redis_client, monopoly)
        return monopoly


async def _hand_out(redis_client, crates: dict[int, int], user_id: int, partner: int, share: float) -> dict[int, int]:
    """Gives `user_id` their share of the crates (rounded down) and the
    partner the rest. Returns what `user_id` got."""
    mine = {}
    for tier, count in crates.items():
        own = math.floor(count * share)
        if own:
            mine[tier] = own
        await inventory.add_item(redis_client, user_id, CRATE_TIERS[tier], own)
        await inventory.add_item(redis_client, partner, CRATE_TIERS[tier], count - own)
    return mine


async def collect(redis_client, user_id: int, now: float) -> tuple[dict[int, int], dict[int, int]]:
    """Splits finished crates between the owners by share, straight into
    their inventories, so whoever collects can't keep the lot. Returns
    (the collector's crates, all crates collected)."""
    monopoly = await _require(redis_client, user_id)
    async with _lock(monopoly.id):
        monopoly = await load(redis_client, monopoly.id)
        store.gather(monopoly, now, MONOPOLY_BONUS)
        crates = store.take_stored(monopoly)
        monopoly.last_seen[str(user_id)] = now
        await save(redis_client, monopoly)
    partner = partner_of(monopoly, user_id)
    mine = await _hand_out(redis_client, crates, user_id, partner, shares(monopoly, now)[user_id])
    await _credit(redis_client, crates, mine, user_id, partner)
    for owner in monopoly.owners:
        await collection.check_milestones(redis_client, owner)
    return mine, crates


async def add_sales(redis_client, monopoly: Monopoly, coins: int) -> None:
    async with _lock(monopoly.id):
        current = await load(redis_client, monopoly.id)
        if current is None:
            return
        current.sold_total += coins
        await save(redis_client, current)
        await redis_client.zadd(_board_key(current.guild_id), {current.id: current.sold_total})


async def sell_collected(redis_client, user_id: int, guild_id: int, crates: dict[int, int], now: float) -> int:
    """Sells the collector's share at the monopoly's steadier price and
    counts it toward the leaderboard."""
    monopoly = await _require(redis_client, user_id)
    coins = await market.sell(redis_client, user_id, guild_id, crates, now, await market_depth(redis_client, monopoly))
    if coins > 0:
        await add_sales(redis_client, monopoly, coins)
    return coins


async def repair(redis_client, user_id: int, with_part: bool, now: float) -> int:
    monopoly = await _require(redis_client, user_id)
    async with _lock(monopoly.id):
        monopoly = await load(redis_client, monopoly.id)
        coins = store.repair_cost(monopoly, now)
        if with_part:
            if not await inventory.remove_item(redis_client, user_id, SCRAP_METAL, 1):
                raise Refused("You don't have any Scrap Metal.")
            coins = 0
        else:
            await store.charge(redis_client, user_id, coins, "the repair")
        monopoly.shift.repaired_at = now
        monopoly.last_seen[str(user_id)] = now
        await save(redis_client, monopoly)
        return coins


async def leave(redis_client, user_id: int, now: float) -> None:
    monopoly = await _require(redis_client, user_id)
    partner = partner_of(monopoly, user_id)
    async with _lock(monopoly.id):
        monopoly = await load(redis_client, monopoly.id)
        store.gather(monopoly, now, MONOPOLY_BONUS)
        if monopoly.shift is not None:
            raise Refused("Wait for the shift to end (or fix the breakdown) before splitting up.")
        crates = store.take_stored(monopoly)
        mine = await _hand_out(redis_client, crates, user_id, partner, shares(monopoly, now)[user_id])
        await _credit(redis_client, crates, mine, user_id, partner)
        for owner in monopoly.owners:
            async with store.lock(owner):
                factory = await store.load(redis_client, owner)
                factory.monopoly_id = None
                factory.last_shift_end = max(factory.last_shift_end, now)
                await store.save(redis_client, factory)
        await redis_client.delete(_key(monopoly.id))
        await redis_client.zrem(_board_key(monopoly.guild_id), monopoly.id)
    partner_gone = now - monopoly.last_seen.get(str(partner), 0) >= MONOPOLY_IDLE_SECONDS
    await _start_cooldown(redis_client, partner, now)
    if not partner_gone:
        await _start_cooldown(redis_client, user_id, now)


async def leaderboard(redis_client, guild_id: int, limit: int = 10) -> list[tuple[Monopoly, int]]:
    board = []
    for raw_id, score in await redis_client.zrevrange(_board_key(guild_id), 0, limit - 1, withscores=True):
        monopoly = await load(redis_client, atomic.to_str(raw_id))
        if monopoly is not None:
            board.append((monopoly, int(score)))
    return board
