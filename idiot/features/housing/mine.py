"""/house mine: dig under your own house. Every dig goes a meter deeper,
the deeper finds are older and worth more, and the hole drags the house
rating down until you pay to fill it."""
import random
from dataclasses import dataclass

from idiot.features.economy import atomic, treasury, wallet
from idiot.features.games import payout

from . import store
from .config import FILL_COST_PER_METER, MINE_COOLDOWN
from .store import Refused


@dataclass(frozen=True)
class Find:
    label: str
    emoji: str
    min_depth: int
    weight: float
    low: int
    high: int


FINDS = [
    Find("Just rock", "🪨", 0, 25, 0, 0),
    Find("Old glass bottle", "🍾", 0, 30, 20, 40),
    Find("Rusty horseshoe", "🧲", 0, 25, 30, 60),
    Find("Musket ball", "⚫", 0, 20, 50, 90),
    Find("Arrowhead", "🏹", 5, 15, 100, 180),
    Find("Roman coin", "🪙", 5, 15, 150, 250),
    Find("WWII helmet", "🪖", 5, 12, 200, 350),
    Find("Cannonball", "💣", 15, 8, 350, 600),
    Find("Fossil", "🦴", 15, 8, 400, 700),
    Find("Knight's sword", "⚔️", 30, 3, 1_200, 1_800),
    Find("Dinosaur skull", "🦖", 30, 1, 3_000, 5_000),
]


@dataclass
class MineResult:
    find: Find
    coins: int
    depth: int


def available(depth: int) -> list[Find]:
    return (find for find in FINDS if find.min_depth <= depth)


def _cooldown_key(user_id: int) -> str:
    return f"housing:mine_cd:{user_id}"


def _finds_key(user_id: int) -> str:
    return f"housing:finds:{user_id}"


async def dig(redis_client, user_id: int, guild_id: int, now: float, rng: random.Random) -> MineResult:
    async with store._lock(user_id):
        house = await store._require(redis_client, user_id, now, unlocked=True)
        if "mine" not in house.upgrades:
            raise Refused("You need a mine first (/house upgrade).")
        wait = await redis_client.ttl(_cooldown_key(user_id))
        if wait and wait > 0:
            raise Refused(f"Your arms need a rest. Dig again in {wait // 60}m {wait % 60}s.")
        await redis_client.set(_cooldown_key(user_id), "1", ex=MINE_COOLDOWN)
        house.hole += 1
        await store._save(redis_client, user_id, house)
    pool = available(house.hole)
    find = rng.choices(pool, weights=[f.weight for f in pool])[0]
    coins = 0
    if find.high:
        coins = await payout.pay_out(redis_client, user_id, guild_id, rng.randint(find.low, find.high))
    await redis_client.hincrby(_finds_key(user_id), find.label, 1)
    return MineResult(find, coins, house.hole)


async def fill(redis_client, user_id: int, now: float) -> tuple[int, int]:
    """Fills the whole hole back in. Returns (meters, coins paid)."""
    async with store._lock(user_id):
        house = await store._require(redis_client, user_id, now)
        if not house.hole:
            raise Refused("There's no hole to fill.")
        cost = house.hole * FILL_COST_PER_METER
        if not await wallet.debit_wallet(redis_client, user_id, cost):
            raise Refused(f"Filling {house.hole} m costs {cost:,} coins. You have "
                          f"{await wallet.get_balance(redis_client, user_id):,}.")
        await treasury.deposit_to_treasury(redis_client, cost)
        meters, house.hole = house.hole, 0
        await store._save(redis_client, user_id, house)
        return meters, cost


async def finds(redis_client, user_id: int) -> dict[str, int]:
    raw = await redis_client.hgetall(_finds_key(user_id))
    return {atomic.to_str(k): int(v) for k, v in raw.items()}
