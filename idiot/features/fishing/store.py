"""Casting, the keepnet and the Fish O' Pedia in Redis, and the coins and
bait they move."""
import datetime
import json
import random
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from idiot.features.economy import atomic, inventory, treasury, wallet
from idiot.features.economy.items import BAIT_WORMS, FISHING_ROD
from idiot.features.games import payout

from . import rules
from .config import CAST_COOLDOWN_SECONDS, KEEPNET_SIZE, NEW_FISH_BONUS
from .data import Fish

BAIT_PACKS = {10: 60, 25: 125, 50: 200}
HOUR = 3600


class Refused(Exception):
    """A cast or sale that can't happen, with the reason for the player.
    Nothing has been taken when this is raised."""


@dataclass
class CastResult:
    catch: rules.Catch | None  # None when nothing bit
    catch_id: str | None = None
    new_fish: bool = False
    new_golden: bool = False
    old_record: float | None = None
    bonus: int = 0
    dex_count: int = 0
    season: str = ""


def _keepnet_key(user_id: int) -> str:
    return f"fishing:keepnet:{user_id}"


def _dex_key(user_id: int) -> str:
    return f"fishing:dex:{user_id}"


def _casts_key(user_id: int) -> str:
    return f"fishing:casts:{user_id}"


def _cooldown_key(user_id: int) -> str:
    return f"fishing:cooldown:{user_id}"


def _lock(user_id: int):
    return atomic.lock_for(f"fishing:{user_id}")


async def buy_bait(redis_client, user_id: int, pack: int, bait: str = BAIT_WORMS) -> int:
    """Buys a pack and returns how much of that bait the player now has."""
    if pack not in BAIT_PACKS:
        raise Refused("Bait comes in packs of 10, 25 or 50.")
    price = BAIT_PACKS[pack]
    if not await wallet.debit_wallet(redis_client, user_id, price):
        raise Refused(f"A pack of {pack} costs **{price:,}** coins.")
    await treasury.deposit_to_treasury(redis_client, price)
    await inventory.add_item(redis_client, user_id, bait, pack)
    return (await inventory.get_inventory(redis_client, user_id)).get(bait, 0)


async def dex(redis_client, user_id: int) -> dict[str, dict]:
    raw = await redis_client.hgetall(_dex_key(user_id))
    return {atomic.to_str(k): json.loads(atomic.to_str(v)) for k, v in raw.items()}


async def keepnet(redis_client, user_id: int) -> list[dict]:
    return [json.loads(atomic.to_str(raw)) for raw in await redis_client.lrange(_keepnet_key(user_id), 0, -1)]


async def cast(redis_client, user_id: int, guild_id: int, water: str, hemisphere: str, now: float,
               rng: random.Random = random, weights: Callable[[Fish], float] | None = None,
               bait: str = BAIT_WORMS) -> CastResult:
    async with _lock(user_id):
        owned = await inventory.get_inventory(redis_client, user_id)
        if owned.get(FISHING_ROD, 0) < 1:
            raise Refused("You need a 🎣 **Fishing Rod** first: `/shop buy fishing_rod` (1,000 coins).")
        if owned.get(bait, 0) < 1:
            raise Refused("You're out of bait. Get a pack with `/tacklebox buy`.")
        if await redis_client.llen(_keepnet_key(user_id)) >= KEEPNET_SIZE:
            raise Refused(f"Your keepnet is full ({KEEPNET_SIZE} fish). Sell some with `/keepnet`.")
        ready_at = await redis_client.get(_cooldown_key(user_id))
        if ready_at is not None and now < float(atomic.to_str(ready_at)):
            wait = float(atomic.to_str(ready_at)) - now
            raise Refused(f"Your line's still out. Cast again in {max(1, round(wait))}s.")
        if not await inventory.remove_item(redis_client, user_id, bait, 1):
            raise Refused("You're out of bait. Get a pack with `/tacklebox buy`.")
        await redis_client.set(_cooldown_key(user_id), str(now + CAST_COOLDOWN_SECONDS), ex=CAST_COOLDOWN_SECONDS + 60)

        casts = _casts_key(user_id)
        await redis_client.zadd(casts, {f"{now}:{uuid.uuid4().hex[:6]}": now})
        await redis_client.zremrangebyscore(casts, 0, now - HOUR)
        await redis_client.expire(casts, HOUR)
        season = rules.season_now(datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date(), hemisphere)
        if rng.random() < rules.wary_chance(await redis_client.zcard(casts)):
            return CastResult(None, season=season)

        catch = rules.roll_catch(water, season, rng, weights or (lambda fish: 1.0))
        catch_id = uuid.uuid4().hex[:10]
        await redis_client.rpush(_keepnet_key(user_id), json.dumps({
            "id": catch_id, "fish": catch.fish_id, "size": catch.size, "kg": catch.kg,
            "golden": catch.golden, "value": catch.value, "at": now,
        }))

        raw = await redis_client.hget(_dex_key(user_id), catch.fish_id)
        entry = json.loads(atomic.to_str(raw)) if raw else None
        result = CastResult(catch, catch_id, season=season)
        if entry is None:
            entry = {"caught": 0, "golden": 0, "record_kg": 0.0, "first": now}
            result.new_fish = True
        elif catch.kg > entry["record_kg"]:
            result.old_record = entry["record_kg"]
        entry["caught"] += 1
        if catch.golden:
            result.new_golden = entry["golden"] == 0
            entry["golden"] += 1
        entry["record_kg"] = max(entry["record_kg"], catch.kg)
        await redis_client.hset(_dex_key(user_id), catch.fish_id, json.dumps(entry))
        result.dex_count = await redis_client.hlen(_dex_key(user_id))

    if result.new_fish:
        result.bonus = await payout.pay_out(redis_client, user_id, guild_id, NEW_FISH_BONUS)
    return result


async def sell(redis_client, user_id: int, guild_id: int, catch_id: str | None) -> int:
    """Sells one fish by its catch id, or the whole keepnet when catch_id is
    None. Fish only leave the keepnet once the payout has gone through."""
    async with _lock(user_id):
        key = _keepnet_key(user_id)
        raws = await redis_client.lrange(key, 0, -1)
        chosen = [raw for raw in raws if catch_id is None or json.loads(atomic.to_str(raw))["id"] == catch_id]
        if not chosen:
            return 0
        total = sum(json.loads(atomic.to_str(raw))["value"] for raw in chosen)
        paid = await payout.pay_out(redis_client, user_id, guild_id, total)
        if not paid:
            return 0
        for raw in chosen:
            await redis_client.lrem(key, 1, raw)
        return paid
