"""Casting, the keepnet and the Fish O' Pedia in Redis, and the coins and
bait they move."""
import datetime
import json
import random
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from idiot.features.economy import atomic, inventory, treasury, wallet
from idiot.features.economy.items import BAIT_WORMS, FISHING_ROD, get_item
from idiot.features.games import payout

from . import boards, bottles, data, rules, trophies
from .config import (BOTTLE_ODDS, CAST_COOLDOWN_SECONDS, GOLDEN_JERRY_ODDS, JERRY_ODDS, KEEPNET_SIZE,
                     NEW_FISH_BONUS, WATER_UNLOCKS)
from .data import Fish

BAIT_PACKS = {10: 60, 25: 125, 50: 200}
SHOWCASE_SIZE = 5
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
    trophies: list = field(default_factory=list)  # trophies.Trophy, newly earned
    found_buddy: str | None = None  # "jerry" or "golden_jerry", found on this cast
    new_waters: list = field(default_factory=list)  # waters this catch opened
    buddies: set = field(default_factory=set)  # buddies owned after this cast


@dataclass
class SellResult:
    coins: int
    trophies: list = field(default_factory=list)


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


_OLD_WATERS = {"fresh": "rivers", "salt": "coast"}  # before waters existed


def _buddies_key(user_id: int) -> str:
    return f"fishing:buddies:{user_id}"


def _stats_key(user_id: int) -> str:
    return f"fishing:stats:{user_id}"


def _baits_key(user_id: int) -> str:
    return f"fishing:baits:{user_id}"


def _trophies_key(user_id: int) -> str:
    return f"fishing:trophies:{user_id}"


def _pins_key(user_id: int) -> str:
    return f"fishing:pins:{user_id}"


def _news_key(user_id: int) -> str:
    return f"fishing:trophy-news:{user_id}"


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


async def buy_tackle(redis_client, user_id: int, item_id: str) -> list:
    """Hooks and bobbers are bought once and kept. A first one goes straight
    on the line. Returns any trophies this earned (Full Kit)."""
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
    return await _news_and_new(redis_client, user_id, time.time())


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
        water = _OLD_WATERS.get(water, water)
        if water not in data.WATERS:
            raise Refused("Pick a water from the list.")
        species = await redis_client.hlen(_dex_key(user_id))
        if water not in rules.unlocked(species):
            label, emoji = data.WATERS[water]
            raise Refused(f"{emoji} {label} opens at {WATER_UNLOCKS[water]} species. You have {species}.")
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
        await _backfill(redis_client, user_id)
        if rng.random() < rules.wary_chance(await redis_client.zcard(casts)):
            result = CastResult(None, season=season)
            result.trophies = await _news_and_new(redis_client, user_id, now)
        elif rng.random() < 1 / BOTTLE_ODDS:
            note = None
            if rng.random() < 0.5:
                note = await bottles.take_note(redis_client, guild_id, user_id, now, rng)
                if note:
                    await bottles.remember_found(redis_client, guild_id, note)
            bottle_id = uuid.uuid4().hex[:10]
            if note is None:
                await redis_client.set(_pen_key(user_id, bottle_id), "1", ex=HOUR)
            await redis_client.hincrby(_stats_key(user_id), "bottles_found", 1)
            result = CastResult(None, season=season, bottle={"id": bottle_id, "note": note})
            result.trophies = await _news_and_new(redis_client, user_id, now)
        else:
            result = await _land(redis_client, user_id, water, season, now, rng, weights, on_line)
    if result.bottle and result.bottle["note"]:
        await _note_was_found(redis_client, result.bottle["note"]["author"], now)
    if result.new_fish:
        result.bonus = await payout.pay_out(redis_client, user_id, guild_id, NEW_FISH_BONUS)
    await boards.refresh(redis_client, guild_id, user_id)
    return result


async def _land(redis_client, user_id: int, water: str, season: str, now: float, rng: random.Random,
                weights: Callable[[Fish], float], on_line: rules.Tackle) -> CastResult:
    """A fish bit: into the keepnet and the Fish O' Pedia, then a roll for
    any fishing buddy not found yet. Runs under the player's lock."""
    owned = await buddies(redis_client, user_id)
    if weights is None:
        tackle_w = rules.tackle_weight(on_line)
        caught = {atomic.to_str(k) for k in await redis_client.hkeys(_dex_key(user_id))}
        buddy_w = rules.buddy_weight(owned, caught)
        weights = lambda fish: tackle_w(fish) * buddy_w(fish)  # noqa: E731
    catch = rules.roll_catch(water, season, rng, weights, rules.golden_chance(owned))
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
        result.new_waters = rules.newly_unlocked(result.dex_count - 1, result.dex_count)
    await _count_catch(redis_client, user_id, catch, on_line)
    for buddy, odds in (("jerry", JERRY_ODDS), ("golden_jerry", GOLDEN_JERRY_ODDS)):
        if buddy not in owned and rng.random() < 1 / odds:
            await redis_client.sadd(_buddies_key(user_id), buddy)
            owned.add(buddy)
            result.found_buddy = buddy  # Golden Jerry is rolled last, so he wins the announcement
    result.buddies = owned
    result.trophies = await _news_and_new(redis_client, user_id, now)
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


async def sell(redis_client, user_id: int, guild_id: int, catch_id: str | None,
               now: float | None = None) -> SellResult:
    """Sells one fish by its catch id, or the whole keepnet when catch_id is
    None. Fish only leave the keepnet once the payout has gone through."""
    async with _lock(user_id):
        await _backfill(redis_client, user_id)
        key = _keepnet_key(user_id)
        raws = await redis_client.lrange(key, 0, -1)
        chosen = [raw for raw in raws if catch_id is None or json.loads(atomic.to_str(raw))["id"] == catch_id]
        if not chosen:
            return SellResult(0)
        values = [json.loads(atomic.to_str(raw))["value"] for raw in chosen]
        paid = await payout.pay_out(redis_client, user_id, guild_id, sum(values))
        if not paid:
            return SellResult(0)
        for raw in chosen:
            await redis_client.lrem(key, 1, raw)
        stats = _stats_key(user_id)
        await redis_client.hincrby(stats, "sale_coins", paid)
        await _raise_to(redis_client, stats, "best_sale", max(values))
        await _raise_to(redis_client, stats, "best_sell_count", len(chosen))
        sold = SellResult(paid, await _news_and_new(redis_client, user_id, time.time() if now is None else now))
    await boards.refresh(redis_client, guild_id, user_id)
    return sold



async def take_catch(redis_client, user_id: int, catch_id: str) -> dict | None:
    """Takes one fish out of the keepnet without selling it (a house
    aquarium uses this). Returns the catch, or None if it isn't there."""
    async with _lock(user_id):
        key = _keepnet_key(user_id)
        for raw in await redis_client.lrange(key, 0, -1):
            catch = json.loads(atomic.to_str(raw))
            if catch["id"] == catch_id:
                await redis_client.lrem(key, 1, raw)
                return catch
    return None


async def return_catch(redis_client, user_id: int, catch: dict) -> bool:
    """Puts a fish back in the keepnet. False if the keepnet is full."""
    async with _lock(user_id):
        key = _keepnet_key(user_id)
        if await redis_client.llen(key) >= KEEPNET_SIZE:
            return False
        await redis_client.rpush(key, json.dumps(catch))
        return True

# --- Trophies -------------------------------------------------------------------------

async def snapshot(redis_client, user_id: int) -> trophies.Progress:
    dex = {atomic.to_str(k): json.loads(atomic.to_str(v))
           for k, v in (await redis_client.hgetall(_dex_key(user_id))).items()}
    stats = {atomic.to_str(k): float(atomic.to_str(v))
             for k, v in (await redis_client.hgetall(_stats_key(user_id))).items()}
    baits = frozenset(atomic.to_str(b) for b in await redis_client.smembers(_baits_key(user_id)))
    owned = await inventory.get_inventory(redis_client, user_id)
    keepnet = [json.loads(atomic.to_str(raw)) for raw in await redis_client.lrange(_keepnet_key(user_id), 0, -1)]
    return trophies.Progress(dex, stats, baits, owned, keepnet)


async def _backfill(redis_client, user_id: int) -> None:
    """The first time a player is checked, Record and Huge fish already in
    their keepnet start the size counters, so fish caught before trophies
    existed count too. Runs once per player."""
    stats = _stats_key(user_id)
    if not await redis_client.hsetnx(stats, "backfilled", 1):
        return
    keepnet = [json.loads(atomic.to_str(raw)) for raw in await redis_client.lrange(_keepnet_key(user_id), 0, -1)]
    record = sum(1 for c in keepnet if c.get("size") == "Record")
    huge = sum(1 for c in keepnet if c.get("size") in ("Huge", "Record"))
    if record:
        await redis_client.hincrby(stats, "record_catches", record)
    if huge:
        await redis_client.hincrby(stats, "huge_catches", huge)
    smallest = min((c["kg"] for c in keepnet if c.get("kg", 0) > 0), default=0)
    if smallest:
        await redis_client.hset(stats, "smallest_kg", smallest)


async def _raise_to(redis_client, key: str, field_name: str, value: float) -> None:
    current = await redis_client.hget(key, field_name)
    if current is None or float(atomic.to_str(current)) < value:
        await redis_client.hset(key, field_name, value)


async def _count_catch(redis_client, user_id: int, catch: rules.Catch, on_line: rules.Tackle) -> None:
    stats = _stats_key(user_id)
    if catch.size == "Record":
        await redis_client.hincrby(stats, "record_catches", 1)
    if catch.size in ("Huge", "Record"):
        await redis_client.hincrby(stats, "huge_catches", 1)
    if rules.matches(on_line, data.FISH[catch.fish_id]) == 3:
        await redis_client.hincrby(stats, "full_matches", 1)
    await redis_client.sadd(_baits_key(user_id), on_line.bait)
    current = await redis_client.hget(stats, "smallest_kg")
    if catch.kg > 0 and (current is None or catch.kg < float(atomic.to_str(current))):
        await redis_client.hset(stats, "smallest_kg", catch.kg)


async def check_trophies(redis_client, user_id: int, now: float) -> list[trophies.Trophy]:
    """Saves and returns the trophies the player has newly earned. A trophy
    is only ever returned once (HSETNX decides)."""
    await _backfill(redis_client, user_id)
    have = {atomic.to_str(k) for k in await redis_client.hkeys(_trophies_key(user_id))}
    fresh = trophies.earned(await snapshot(redis_client, user_id)) - have
    new = []
    for trophy in trophies.TROPHIES:
        if trophy.id in fresh and await redis_client.hsetnx(_trophies_key(user_id), trophy.id, now):
            new.append(trophy)
    return new


async def take_news(redis_client, user_id: int) -> list[trophies.Trophy]:
    """Trophies earned while the player wasn't there (their note was found)."""
    key = _news_key(user_id)
    ids = [atomic.to_str(i) for i in await redis_client.lrange(key, 0, -1)]
    if ids:
        await redis_client.delete(key)
    return [trophies.BY_ID[i] for i in ids if i in trophies.BY_ID]


async def _news_and_new(redis_client, user_id: int, now: float) -> list[trophies.Trophy]:
    return await take_news(redis_client, user_id) + await check_trophies(redis_client, user_id, now)


async def _note_was_found(redis_client, author_id: int, now: float) -> None:
    async with _lock(author_id):
        await redis_client.hincrby(_stats_key(author_id), "notes_found", 1)
        for trophy in await check_trophies(redis_client, author_id, now):
            await redis_client.rpush(_news_key(author_id), trophy.id)


async def earned_ids(redis_client, user_id: int) -> set[str]:
    """Saved trophies plus any the player's progress already earns but that
    haven't been announced yet (so a showcase is never behind)."""
    saved = {atomic.to_str(k) for k in await redis_client.hkeys(_trophies_key(user_id))}
    return saved | trophies.earned(await snapshot(redis_client, user_id))


async def pins(redis_client, user_id: int) -> list[str]:
    return [atomic.to_str(p) for p in await redis_client.lrange(_pins_key(user_id), 0, -1)]


async def pin(redis_client, user_id: int, trophy_id: str) -> None:
    if trophy_id not in trophies.BY_ID:
        raise Refused("That isn't a trophy. Pick one from the suggestions.")
    if trophy_id not in await earned_ids(redis_client, user_id):
        raise Refused("You haven't earned that one yet.")
    key = _pins_key(user_id)
    async with _lock(user_id):
        await redis_client.lrem(key, 0, trophy_id)
        await redis_client.rpush(key, trophy_id)
        await redis_client.ltrim(key, -SHOWCASE_SIZE, -1)


async def unpin(redis_client, user_id: int, trophy_id: str) -> None:
    if not await redis_client.lrem(_pins_key(user_id), 0, trophy_id):
        raise Refused("That one isn't pinned.")


async def buddies(redis_client, user_id: int) -> set[str]:
    return {atomic.to_str(b) for b in await redis_client.smembers(_buddies_key(user_id))}

