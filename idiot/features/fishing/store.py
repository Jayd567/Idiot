"""Casting, the keepnet and the Fish O' Pedia in Redis, and the coins and
bait they move."""
import datetime
import json
import random
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from idiot.features.economy import atomic, inventory, treasury, wallet
from idiot.features.economy.items import BAIT_WORMS, FISHING_ROD, get_item
from idiot.features.games import payout

from . import bottles, rules
from .config import BOTTLE_ODDS, CAST_COOLDOWN_SECONDS, KEEPNET_SIZE, NEW_FISH_BONUS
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
    bottle: dict | None = None  # {"id", "note"}: a bottle instead of a fish; note None means empty


def _keepnet_key(user_id: int) -> str:
    return f"fishing:keepnet:{user_id}"


def _dex_key(user_id: int) -> str:
    return f"fishing:dex:{user_id}"


def _casts_key(user_id: int) -> str:
    return f"fishing:casts:{user_id}"


def _tackle_key(user_id: int) -> str:
    return f"fishing:tackle:{user_id}"


def _pen_key(user_id: int, bottle_id: str) -> str:
    """Set while an empty bottle is waiting for its finder's note."""
    return f"fishing:pen:{user_id}:{bottle_id}"


def _cooldown_key(user_id: int) -> str:
    return f"fishing:cooldown:{user_id}"


def _lock(user_id: int):
    return atomic.lock_for(f"fishing:{user_id}")


async def tackle(redis_client, user_id: int) -> rules.Tackle:
    """What's on the line. A hook or bobber that was sold or traded away
    since it went on is off the line again."""
    raw = {atomic.to_str(k): atomic.to_str(v) for k, v in (await redis_client.hgetall(_tackle_key(user_id))).items()}
    owned = await inventory.get_inventory(redis_client, user_id)
    default = rules.Tackle()
    hook, bobber = raw.get("hook") or default.hook, raw.get("bobber", default.bobber)
    if hook and not owned.get(rules.HOOK_ITEMS.get(hook, ""), 0):
        hook = default.hook
    if bobber != "none" and not owned.get(rules.BOBBER_ITEMS.get(bobber, ""), 0):
        bobber = default.bobber
    return rules.Tackle(hook, bobber, raw.get("bait", default.bait))


_SLOT_ITEMS = {"hook": rules.HOOK_ITEMS, "bobber": rules.BOBBER_ITEMS, "bait": rules.BAIT_ITEMS}


async def equip(redis_client, user_id: int, slot: str, value: str) -> rules.Tackle:
    if slot not in _SLOT_ITEMS or (value not in _SLOT_ITEMS[slot] and (slot, value) != ("bobber", "none")):
        raise Refused("That isn't a piece of tackle.")
    async with _lock(user_id):
        if (slot, value) != ("bobber", "none"):
            item_id = _SLOT_ITEMS[slot][value]
            if (await inventory.get_inventory(redis_client, user_id)).get(item_id, 0) < 1:
                some = "any" if slot == "bait" else "a"
                raise Refused(f"You don't have {some} {get_item(item_id).name}. Buy one with `/tacklebox buy`.")
        await redis_client.hset(_tackle_key(user_id), slot, value)
    return await tackle(redis_client, user_id)


async def buy_tackle(redis_client, user_id: int, item_id: str) -> None:
    """Hooks and bobbers are bought once and kept. A first one goes straight
    on the line."""
    slot = next((name for name in ("hook", "bobber") if item_id in _SLOT_ITEMS[name].values()), None)
    if slot is None:
        raise Refused("That isn't a hook or a bobber.")
    item = get_item(item_id)
    async with _lock(user_id):
        if (await inventory.get_inventory(redis_client, user_id)).get(item_id, 0) > 0:
            raise Refused(f"You already have a {item.name}.")
        if not await wallet.debit_wallet(redis_client, user_id, item.price):
            raise Refused(f"A {item.name} costs **{item.price:,}** coins.")
        await treasury.deposit_to_treasury(redis_client, item.price)
        await inventory.add_item(redis_client, user_id, item_id, 1)
        current = await tackle(redis_client, user_id)
        if getattr(current, slot) in (None, "none"):
            value = next(name for name, owned_id in _SLOT_ITEMS[slot].items() if owned_id == item_id)
            await redis_client.hset(_tackle_key(user_id), slot, value)


async def buy_bait(redis_client, user_id: int, pack: int, bait: str = BAIT_WORMS) -> int:
    """Buys a pack and returns how much of that bait the player now has. If
    the bait on the line has run out, the new one replaces it."""
    if pack not in BAIT_PACKS:
        raise Refused("Bait comes in packs of 10, 25 or 50.")
    if bait not in rules.BAIT_ITEMS.values():
        raise Refused("That isn't bait.")
    price = BAIT_PACKS[pack]
    async with _lock(user_id):
        if not await wallet.debit_wallet(redis_client, user_id, price):
            raise Refused(f"A pack of {pack} costs **{price:,}** coins.")
        await treasury.deposit_to_treasury(redis_client, price)
        current = rules.BAIT_ITEMS[(await tackle(redis_client, user_id)).bait]
        if (await inventory.get_inventory(redis_client, user_id)).get(current, 0) < 1:
            name = next(name for name, item_id in rules.BAIT_ITEMS.items() if item_id == bait)
            await redis_client.hset(_tackle_key(user_id), "bait", name)
        await inventory.add_item(redis_client, user_id, bait, pack)
        return (await inventory.get_inventory(redis_client, user_id)).get(bait, 0)


async def dex(redis_client, user_id: int) -> dict[str, dict]:
    raw = await redis_client.hgetall(_dex_key(user_id))
    return {atomic.to_str(k): json.loads(atomic.to_str(v)) for k, v in raw.items()}


async def keepnet(redis_client, user_id: int) -> list[dict]:
    return [json.loads(atomic.to_str(raw)) for raw in await redis_client.lrange(_keepnet_key(user_id), 0, -1)]


async def cast(redis_client, user_id: int, guild_id: int, water: str, hemisphere: str, now: float,
               rng: random.Random = random, weights: Callable[[Fish], float] | None = None) -> CastResult:
    async with _lock(user_id):
        owned = await inventory.get_inventory(redis_client, user_id)
        on_line = await tackle(redis_client, user_id)
        bait = rules.BAIT_ITEMS[on_line.bait]
        out_of_bait = (f"You're out of {get_item(bait).name}. Buy more with `/tacklebox buy` "
                       "or switch with `/tacklebox equip`.")
        if owned.get(FISHING_ROD, 0) < 1:
            raise Refused("You need a 🎣 **Fishing Rod** first: `/shop buy fishing_rod` (1,000 coins).")
        if owned.get(bait, 0) < 1:
            raise Refused(out_of_bait)
        if await redis_client.llen(_keepnet_key(user_id)) >= KEEPNET_SIZE:
            raise Refused(f"Your keepnet is full ({KEEPNET_SIZE} fish). Sell some with `/keepnet`.")
        ready_at = await redis_client.get(_cooldown_key(user_id))
        if ready_at is not None and now < float(atomic.to_str(ready_at)):
            wait = float(atomic.to_str(ready_at)) - now
            raise Refused(f"Your line's still out. Cast again in {max(1, round(wait))}s.")
        if not await inventory.remove_item(redis_client, user_id, bait, 1):
            raise Refused(out_of_bait)
        await redis_client.set(_cooldown_key(user_id), str(now + CAST_COOLDOWN_SECONDS), ex=CAST_COOLDOWN_SECONDS + 60)

        casts = _casts_key(user_id)
        await redis_client.zadd(casts, {f"{now}:{uuid.uuid4().hex[:6]}": now})
        await redis_client.zremrangebyscore(casts, 0, now - HOUR)
        await redis_client.expire(casts, HOUR)
        season = rules.season_now(datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date(), hemisphere)
        if rng.random() < rules.wary_chance(await redis_client.zcard(casts)):
            return CastResult(None, season=season)
        if rng.random() < 1 / BOTTLE_ODDS:
            note = None
            if rng.random() < 0.5:
                note = await bottles.take_note(redis_client, guild_id, user_id, now, rng)
                if note:
                    await bottles.remember_found(redis_client, guild_id, note)
            bottle_id = uuid.uuid4().hex[:10]
            if note is None:
                await redis_client.set(_pen_key(user_id, bottle_id), "1", ex=HOUR)
            return CastResult(None, season=season, bottle={"id": bottle_id, "note": note})

        catch = rules.roll_catch(water, season, rng, weights or rules.tackle_weight(on_line))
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


async def write_note(redis_client, guild_id: int, user_id: int, bottle_id: str, text: str, now: float) -> str:
    """Puts a note in an empty bottle the player fished up. A refused note
    leaves the bottle open for another try."""
    text, why = await bottles.check_note(text, guild_id)
    if why:
        raise Refused(why)
    async with _lock(user_id):
        pen = _pen_key(user_id, bottle_id)
        if not await redis_client.delete(pen):
            raise Refused("That bottle's already been sent off.")
        try:
            return await bottles.add_note(redis_client, guild_id, user_id, text, now)
        except bottles.Refused as refused:
            await redis_client.set(pen, "1", ex=HOUR)
            raise Refused(str(refused)) from None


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
