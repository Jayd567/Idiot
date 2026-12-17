"""Houses in Redis: buying, moving, selling, the safe, storage, the trophy
shelf, and property tax.

Tax is charged lazily: every call that loads a house first charges it for
the whole days since it was last charged, from the safe, then the wallet,
and whatever's left becomes house debt. A house with debt is locked --
nothing new goes in and you can't move -- until /house paytax clears it.

Coins in the safe keep track of how many are hot (see economy/hot.py), so
parking crime money in the safe doesn't make it bankable.
"""
import json
import random
from dataclasses import dataclass, field

from idiot.features.economy import atomic, buffs, fines, hot, inventory, treasury, wallet
from idiot.features.economy.config import (
    CROWBAR_ROB_SUCCESS_BONUS, ROB_FAILURE_FINE_FRACTION, ROB_FAILURE_FINE_MIN, ROB_SUCCESS_CHANCE_CAP,
)
from idiot.features.fishing import store as fishing_store
from idiot.features.fishing import trophies

from . import market, rating, rules
from .config import (
    MEALS, TANK_SIZE, UPGRADES, FLAG_UPGRADES, GREENHOUSE_BONUS, TOOLSHED_BONUS, MAID_GUARD, MAID_CHORE_BONUS,
    FLOORS, LOCATIONS, ROB_MIN_SAFE, ROB_STEAL, SAFE_CAPACITY, SAFE_PRICE, SAFE_ROB_CHANCE,
    SHELF_SLOTS, SIZE_LABELS, SIZES, STORAGE_SLOTS, WALLS,
)


class Refused(Exception):
    """A player-facing reason the action didn't happen."""


@dataclass
class House:
    location: str
    size: str
    floor: str
    walls: str
    price: int  # what the house itself cost; tax is a share of this
    paid: int  # house plus materials, including renovations
    safe_size: str = "small"
    safe_security: str = "low"
    safe_coins: int = 0
    safe_hot: int = 0
    last_tax_at: float = 0.0
    debt: int = 0
    bought_at: float = 0.0
    aquarium: bool = False
    kitchen: str = ""  # a size, or "" for none
    storage: dict = field(default_factory=dict)
    shelf: list = field(default_factory=list)
    tank: list = field(default_factory=list)  # catches, as the keepnet stores them
    upgrades: set = field(default_factory=set)  # see FLAG_UPGRADES
    hole: int = 0  # meters dug under the house
    maid_at: float = 0.0  # when the Robot Maid arrived; her day runs from then
    chores: list = field(default_factory=list)

    def maid_on(self, now: float) -> str | None:
        """The chore the maid is doing right now, if any."""
        if "maid" not in self.upgrades:
            return None
        return rules.maid_state(self.maid_at, self.chores, now)[1]

    @property
    def locked(self) -> bool:
        return self.debt > 0

    @property
    def safe_capacity(self) -> int:
        return SAFE_CAPACITY[self.safe_size]


_INTS = ("price", "paid", "safe_coins", "safe_hot", "debt")
_FLOATS = ("last_tax_at", "bought_at")
_STRS = ("location", "size", "floor", "walls", "safe_size", "safe_security")


MAIDS_KEY = "housing:maids"  # everyone with a Robot Maid, for her rounds


def house_key(user_id: int) -> str:
    return f"housing:house:{user_id}"


def _storage_key(user_id: int) -> str:
    return f"housing:storage:{user_id}"


def _shelf_key(user_id: int) -> str:
    return f"housing:shelf:{user_id}"


def _tank_key(user_id: int) -> str:
    return f"housing:tank:{user_id}"


def _lock(user_id: int):
    return atomic.lock_for(house_key(user_id))


def _locked_message(house: House) -> str:
    return f"Your house is locked until you pay {house.debt:,} in property tax (/house paytax)."


async def _read(redis_client, user_id: int) -> House | None:
    raw = await redis_client.hgetall(house_key(user_id))
    if not raw:
        return None
    data = {atomic.to_str(k): atomic.to_str(v) for k, v in raw.items()}
    values = {name: data[name] for name in _STRS}
    values.update({name: int(data.get(name, 0)) for name in _INTS})
    values.update({name: float(data.get(name, 0)) for name in _FLOATS})
    values["aquarium"] = data.get("aquarium") == "1"
    values["kitchen"] = data.get("kitchen", "")
    values["upgrades"] = {name for name in data.get("upgrades", "").split(",") if name}
    values["hole"] = int(data.get("hole", 0))
    values["maid_at"] = float(data.get("maid_at", 0))
    values["chores"] = [name for name in data.get("chores", "").split(",") if name]
    values["tank"] = [json.loads(atomic.to_str(raw)) for raw in await redis_client.lrange(_tank_key(user_id), 0, -1)]
    storage = await redis_client.hgetall(_storage_key(user_id))
    values["storage"] = {atomic.to_str(k): int(v) for k, v in storage.items() if int(v) > 0}
    values["shelf"] = [atomic.to_str(t) for t in await redis_client.lrange(_shelf_key(user_id), 0, -1)]
    return House(**values)


async def _save(redis_client, user_id: int, house: House) -> None:
    mapping = {name: getattr(house, name) for name in (*_STRS, *_INTS, *_FLOATS)}
    mapping.update(aquarium=int(house.aquarium), kitchen=house.kitchen, upgrades=",".join(sorted(house.upgrades)),
                   hole=house.hole, maid_at=house.maid_at, chores=",".join(house.chores))
    await redis_client.hset(house_key(user_id), mapping=mapping)


async def _charge_tax(redis_client, user_id: int, house: House, now: float) -> None:
    due, charged_until = rules.tax_due(house.price, house.last_tax_at, now)
    if due <= 0:
        return
    from_safe = min(house.safe_coins, due)
    house.safe_hot -= min(house.safe_hot, from_safe)
    house.safe_coins -= from_safe
    rest = due - from_safe
    from_wallet = min(max(0, await wallet.get_balance(redis_client, user_id)), rest)
    if from_wallet and not await wallet.debit_wallet(redis_client, user_id, from_wallet):
        from_wallet = 0
    house.debt += rest - from_wallet
    house.last_tax_at = charged_until
    if from_safe + from_wallet:
        await treasury.deposit_to_treasury(redis_client, from_safe + from_wallet)
    await _save(redis_client, user_id, house)


async def _load(redis_client, user_id: int, now: float) -> House | None:
    """Reads the house and charges any tax due. Caller holds the lock."""
    house = await _read(redis_client, user_id)
    if house is not None:
        await _charge_tax(redis_client, user_id, house, now)
    return house


async def _require(redis_client, user_id: int, now: float, unlocked: bool = False) -> House:
    house = await _load(redis_client, user_id, now)
    if house is None:
        raise Refused("You don't own a house. Buy one with /house buy.")
    if unlocked and house.locked:
        raise Refused(_locked_message(house))
    return house


async def _pay_out_safe(redis_client, user_id: int, house: House, amount: int) -> None:
    """Moves `amount` from the safe to the wallet, hot coins first."""
    if amount <= 0:
        return
    hot_out = min(house.safe_hot, amount)
    house.safe_coins -= amount
    house.safe_hot -= hot_out
    await wallet.credit_wallet(redis_client, user_id, amount)
    await hot.add(redis_client, user_id, hot_out)


async def get(redis_client, user_id: int, now: float) -> House | None:
    async with _lock(user_id):
        return await _load(redis_client, user_id, now)


def _check_choices(location: str, size: str, floor: str, walls: str) -> None:
    if location not in LOCATIONS or size not in SIZES or floor not in FLOORS or walls not in WALLS:
        raise Refused("Pick a location, size, floor and walls from the list.")


async def appraise(redis_client, house: House, now: float) -> tuple[int, int, int]:
    """(rating, what the house is worth at today's prices, what it sells for).
    The sale price is the worth scaled by the rating, less any unpaid tax."""
    tiers = [trophies.BY_ID[t].tier for t in house.shelf if t in trophies.BY_ID]
    score = rating.score(house, tiers, house.tank)
    worth = (await market.price(redis_client, house.location, house.size, now)
             + rules.material_price(house.floor, house.walls, house.size))
    return score, worth, max(0, round(worth * rating.sale_multiplier(score)) - house.debt)


async def quote(redis_client, user_id: int, location: str, size: str, floor: str, walls: str, now: float) -> tuple[int, int]:
    """(what the new house costs, what the current one sells back for)."""
    _check_choices(location, size, floor, walls)
    house = await get(redis_client, user_id, now)
    cost = await market.price(redis_client, location, size, now) + rules.material_price(floor, walls, size)
    refund = (await appraise(redis_client, house, now))[2] if house else 0
    return cost, refund


async def buy(redis_client, user_id: int, location: str, size: str, floor: str, walls: str, now: float) -> House:
    """Buys a house. If one is already owned this is a move: the old one
    sells, and the safe, storage and shelf come along."""
    _check_choices(location, size, floor, walls)
    async with _lock(user_id):
        old = await _load(redis_client, user_id, now)
        if old is not None:
            if old.locked:
                raise Refused(_locked_message(old))
            if (old.location, old.size, old.floor, old.walls) == (location, size, floor, walls):
                raise Refused("That's the house you already live in.")
        price = await market.price(redis_client, location, size, now)
        cost = price + rules.material_price(floor, walls, size)
        refund = (await appraise(redis_client, old, now))[2] if old else 0
        net = cost - refund
        if net > 0:
            if not await wallet.debit_wallet(redis_client, user_id, net):
                have = await wallet.get_balance(redis_client, user_id)
                extra = f" after {refund:,} back for your current house" if refund else ""
                raise Refused(f"That costs {net:,} coins{extra}. You have {have:,}.")
            await treasury.deposit_to_treasury(redis_client, net)
        elif net < 0:
            if not await treasury.withdraw_from_treasury(redis_client, -net):
                raise Refused("The treasury can't cover your refund right now. Try again later.")
            await wallet.credit_wallet(redis_client, user_id, -net)

        house = House(location, size, floor, walls, price=price, paid=cost, last_tax_at=now, bought_at=now)
        if old is not None:
            await _move_in(redis_client, user_id, old, house)
            await market.record_trade(redis_client, old.location, "sell", now)
        await market.record_trade(redis_client, location, "buy", now)
        await _save(redis_client, user_id, house)
        return await _read(redis_client, user_id)


async def _move_in(redis_client, user_id: int, old: House, house: House) -> None:
    house.safe_security = old.safe_security
    house.safe_size = old.safe_size if rules.safe_fits(old.safe_size, house.size) else house.size
    house.safe_coins, house.safe_hot = old.safe_coins, old.safe_hot
    await _pay_out_safe(redis_client, user_id, house, max(0, house.safe_coins - house.safe_capacity))

    house.aquarium, house.tank = old.aquarium, old.tank
    # Everything you bought comes along; the hole stays with the old house.
    house.upgrades, house.maid_at, house.chores = set(old.upgrades), old.maid_at, list(old.chores)
    if old.kitchen:
        house.kitchen = old.kitchen if rules.safe_fits(old.kitchen, house.size) else house.size

    slots = STORAGE_SLOTS[house.size]
    for item_id in sorted(old.storage)[slots:]:
        qty = old.storage[item_id]
        await redis_client.hdel(_storage_key(user_id), item_id)
        await inventory.add_item(redis_client, user_id, item_id, qty)


async def sell(redis_client, user_id: int, now: float) -> int:
    """Sells the house at today's price, scaled by its rating. Unpaid tax
    comes off. Returns what the player got for the house itself."""
    async with _lock(user_id):
        house = await _require(redis_client, user_id, now)
        payout = (await appraise(redis_client, house, now))[2]
        if payout and not await treasury.withdraw_from_treasury(redis_client, payout):
            raise Refused("The treasury can't cover your refund right now. Try again later.")
        if payout:
            await wallet.credit_wallet(redis_client, user_id, payout)
        await _pay_out_safe(redis_client, user_id, house, house.safe_coins)
        for item_id, qty in house.storage.items():
            await inventory.add_item(redis_client, user_id, item_id, qty)
        # The fish don't come with the money: they're gone with the house.
        await redis_client.delete(house_key(user_id), _storage_key(user_id), _shelf_key(user_id), _tank_key(user_id))
        await redis_client.srem(MAIDS_KEY, str(user_id))
        await market.record_trade(redis_client, house.location, "sell", now)
        return payout


async def renovate(redis_client, user_id: int, floor: str | None, walls: str | None, now: float) -> tuple[House, int]:
    """New floors and/or walls. The old ones aren't refunded. Returns the
    house and what it cost."""
    if (floor is not None and floor not in FLOORS) or (walls is not None and walls not in WALLS):
        raise Refused("Pick a floor and walls from the list.")
    async with _lock(user_id):
        house = await _require(redis_client, user_id, now, unlocked=True)
        new_floor = floor if floor not in (None, house.floor) else None
        new_walls = walls if walls not in (None, house.walls) else None
        if new_floor is None and new_walls is None:
            raise Refused("That's what your house already has.")
        mult = SIZES[house.size]
        cost = round(((FLOORS[new_floor][1] if new_floor else 0) + (WALLS[new_walls][1] if new_walls else 0)) * mult)
        if cost and not await wallet.debit_wallet(redis_client, user_id, cost):
            raise Refused(f"That costs {cost:,} coins. You have {await wallet.get_balance(redis_client, user_id):,}.")
        if cost:
            await treasury.deposit_to_treasury(redis_client, cost)
        house.floor = new_floor or house.floor
        house.walls = new_walls or house.walls
        house.paid += cost
        await _save(redis_client, user_id, house)
        return house, cost


async def deposit(redis_client, user_id: int, amount: int, now: float) -> House:
    if amount <= 0:
        raise Refused("Deposit at least 1 coin.")
    async with _lock(user_id):
        house = await _require(redis_client, user_id, now, unlocked=True)
        room = house.safe_capacity - house.safe_coins
        if amount > room:
            raise Refused(f"Your safe only has room for {room:,} more coins.")
        hot_before = await hot.get(redis_client, user_id)
        if not await wallet.debit_wallet(redis_client, user_id, amount):
            raise Refused(f"You don't have {amount:,} coins in your wallet.")
        house.safe_coins += amount
        house.safe_hot += max(0, hot_before - await hot.get(redis_client, user_id))
        await _save(redis_client, user_id, house)
        return house


async def withdraw(redis_client, user_id: int, amount: int, now: float) -> House:
    if amount <= 0:
        raise Refused("Withdraw at least 1 coin.")
    async with _lock(user_id):
        house = await _require(redis_client, user_id, now)
        if amount > house.safe_coins:
            raise Refused(f"Your safe only has {house.safe_coins:,} coins.")
        await _pay_out_safe(redis_client, user_id, house, amount)
        await _save(redis_client, user_id, house)
        return house


async def set_safe(redis_client, user_id: int, size: str, security: str, now: float) -> House:
    if (size, security) not in SAFE_PRICE:
        raise Refused("Pick a safe size and security level from the list.")
    async with _lock(user_id):
        house = await _require(redis_client, user_id, now, unlocked=True)
        if not rules.safe_fits(size, house.size):
            raise Refused(f"A {SIZE_LABELS[size].lower()} safe won't fit in a {SIZE_LABELS[house.size].lower()} house.")
        if (size, security) == (house.safe_size, house.safe_security):
            raise Refused("That's the safe you already have.")
        price = SAFE_PRICE[(size, security)]
        if price and not await wallet.debit_wallet(redis_client, user_id, price):
            raise Refused(f"That safe costs {price:,} coins. You have {await wallet.get_balance(redis_client, user_id):,}.")
        if price:
            await treasury.deposit_to_treasury(redis_client, price)
        house.safe_size, house.safe_security = size, security
        await _pay_out_safe(redis_client, user_id, house, max(0, house.safe_coins - house.safe_capacity))
        await _save(redis_client, user_id, house)
        return house


async def store_item(redis_client, user_id: int, item_id: str, qty: int, now: float) -> House:
    if qty <= 0:
        raise Refused("Store at least 1.")
    async with _lock(user_id):
        house = await _require(redis_client, user_id, now, unlocked=True)
        slots = STORAGE_SLOTS[house.size]
        if item_id not in house.storage and len(house.storage) >= slots:
            raise Refused(f"Your storage is full ({slots} slots). Take something out first.")
        if not await inventory.remove_item(redis_client, user_id, item_id, qty):
            raise Refused(f"You don't have {qty:,} of that.")
        await redis_client.hincrby(_storage_key(user_id), item_id, qty)
        house.storage[item_id] = house.storage.get(item_id, 0) + qty
        return house


async def take_item(redis_client, user_id: int, item_id: str, qty: int, now: float) -> House:
    if qty <= 0:
        raise Refused("Take at least 1.")
    async with _lock(user_id):
        house = await _require(redis_client, user_id, now)
        if house.storage.get(item_id, 0) < qty:
            raise Refused(f"You only have {house.storage.get(item_id, 0):,} of that stored.")
        left = await redis_client.hincrby(_storage_key(user_id), item_id, -qty)
        if left <= 0:
            await redis_client.hdel(_storage_key(user_id), item_id)
        await inventory.add_item(redis_client, user_id, item_id, qty)
        house.storage[item_id] = left
        if left <= 0:
            del house.storage[item_id]
        return house


async def shelve(redis_client, user_id: int, trophy_id: str, now: float) -> House:
    async with _lock(user_id):
        house = await _require(redis_client, user_id, now, unlocked=True)
        if trophy_id not in trophies.BY_ID:
            raise Refused("That isn't a trophy. Pick one from the suggestions.")
        if trophy_id not in await fishing_store.earned_ids(redis_client, user_id):
            raise Refused("You haven't earned that one yet.")
        if trophy_id in house.shelf:
            raise Refused("That one's already on your shelf.")
        if len(house.shelf) >= SHELF_SLOTS:
            raise Refused(f"Your shelf holds {SHELF_SLOTS} trophies. Take one down first.")
        await redis_client.rpush(_shelf_key(user_id), trophy_id)
        house.shelf.append(trophy_id)
        return house


async def unshelve(redis_client, user_id: int, trophy_id: str, now: float) -> House:
    async with _lock(user_id):
        house = await _require(redis_client, user_id, now)
        if not await redis_client.lrem(_shelf_key(user_id), 0, trophy_id):
            raise Refused("That one isn't on your shelf.")
        house.shelf.remove(trophy_id)
        return house


async def pay_tax(redis_client, user_id: int, now: float) -> int:
    """Pays as much house debt as the wallet covers. Returns the amount paid."""
    async with _lock(user_id):
        house = await _require(redis_client, user_id, now)
        if not house.debt:
            raise Refused("You don't owe any property tax.")
        amount = min(house.debt, max(0, await wallet.get_balance(redis_client, user_id)))
        if not amount or not await wallet.debit_wallet(redis_client, user_id, amount):
            raise Refused(f"You owe {house.debt:,} in property tax and your wallet is empty.")
        await treasury.deposit_to_treasury(redis_client, amount)
        house.debt -= amount
        await _save(redis_client, user_id, house)
        return amount


@dataclass
class RobOutcome:
    outcome: str  # "no_house", "too_little", "success", "failure"
    amount: int = 0  # coins stolen, or the fine
    debt: int = 0


async def rob(redis_client, robber_id: int, victim_id: int, now: float,
              rng: random.Random, crowbar: bool) -> RobOutcome:
    """One go at someone's safe. Cooldown, the robber's debt and pet defense
    are checked by the command first, same as /rob."""
    async with _lock(victim_id):
        house = await _load(redis_client, victim_id, now)
        if house is None:
            return RobOutcome("no_house")
        if house.safe_coins < ROB_MIN_SAFE:
            return RobOutcome("too_little")
        chance = SAFE_ROB_CHANCE[house.safe_security] + (CROWBAR_ROB_SUCCESS_BONUS if crowbar else 0.0)
        if house.maid_on(now) == "guard":
            chance -= MAID_GUARD
        if rng.random() < min(ROB_SUCCESS_CHANCE_CAP, chance):
            amount = max(1, int(house.safe_coins * rng.uniform(*ROB_STEAL)))
            house.safe_hot -= min(house.safe_hot, amount)
            house.safe_coins -= amount
            await _save(redis_client, victim_id, house)
            await wallet.credit_wallet(redis_client, robber_id, amount)
            await hot.add(redis_client, robber_id, amount)
            return RobOutcome("success", amount)
    fine = await fines.charge(redis_client, robber_id, ROB_FAILURE_FINE_FRACTION, ROB_FAILURE_FINE_MIN)
    return RobOutcome("failure", fine.amount, fine.debt)



# --- Upgrades ---------------------------------------------------------------

async def buy_upgrade(redis_client, user_id: int, key: str, now: float) -> House:
    if key not in UPGRADES:
        raise Refused("Pick an upgrade from the list.")
    label, price = UPGRADES[key]
    async with _lock(user_id):
        house = await _require(redis_client, user_id, now, unlocked=True)
        if key == "aquarium":
            if house.aquarium:
                raise Refused("You already have an aquarium.")
        elif key in FLAG_UPGRADES:
            if key in house.upgrades:
                raise Refused(f"You already have a {label}.")
        else:
            size = key.removeprefix("kitchen_")
            if not rules.safe_fits(size, house.size):
                raise Refused(f"A {label.lower()} won't fit in a {SIZE_LABELS[house.size].lower()} house.")
            if house.kitchen == size:
                raise Refused(f"You already have a {label.lower()}.")
        if not await wallet.debit_wallet(redis_client, user_id, price):
            raise Refused(f"The {label.lower()} costs {price:,} coins. You have {await wallet.get_balance(redis_client, user_id):,}.")
        await treasury.deposit_to_treasury(redis_client, price)
        if key == "aquarium":
            house.aquarium = True
        elif key in FLAG_UPGRADES:
            house.upgrades.add(key)
            if key == "maid":
                house.maid_at = now
                await redis_client.sadd(MAIDS_KEY, str(user_id))
        else:
            house.kitchen = key.removeprefix("kitchen_")
        await _save(redis_client, user_id, house)
        return house


async def has_aquarium(redis_client, user_id: int) -> bool:
    return await redis_client.hget(house_key(user_id), "aquarium") in (b"1", "1")


async def tank_add(redis_client, user_id: int, catch_id: str, now: float) -> House:
    async with _lock(user_id):
        house = await _require(redis_client, user_id, now)
        if not house.aquarium:
            raise Refused("You need an aquarium first (/house upgrade).")
        if len(house.tank) >= TANK_SIZE:
            raise Refused(f"Your tank holds {TANK_SIZE} fish. Take one out with /house aquarium first.")
        catch = await fishing_store.take_catch(redis_client, user_id, catch_id)
        if catch is None:
            raise Refused("That fish isn't in your keepnet anymore.")
        await redis_client.rpush(_tank_key(user_id), json.dumps(catch))
        house.tank.append(catch)
        return house


async def tank_remove(redis_client, user_id: int, catch_id: str, now: float) -> House:
    """Puts a fish back in the keepnet."""
    async with _lock(user_id):
        house = await _require(redis_client, user_id, now)
        catch = next((c for c in house.tank if c["id"] == catch_id), None)
        if catch is None:
            raise Refused("That fish isn't in your tank.")
        if not await fishing_store.return_catch(redis_client, user_id, catch):
            raise Refused("Your keepnet is full. Sell some fish first.")
        await redis_client.lrem(_tank_key(user_id), 1, json.dumps(catch))
        house.tank.remove(catch)
        return house


async def kitchen_fits(redis_client, user_id: int, animal: str) -> bool:
    meal = MEALS.get(animal)
    if meal is None:
        return False
    kitchen = atomic.to_str(await redis_client.hget(house_key(user_id), "kitchen") or "")
    return bool(kitchen) and rules.safe_fits(meal[2], kitchen)


async def cook(redis_client, user_id: int, animal: str, now: float) -> tuple[float, int]:
    """Butchers and eats a hunted animal. Returns (cooldown cut, seconds)."""
    if not await kitchen_fits(redis_client, user_id, animal):
        raise Refused("That won't fit in your kitchen.")
    cut, seconds, _ = MEALS[animal]
    await buffs.set_meal(redis_client, user_id, cut, seconds)
    return cut, seconds



@dataclass(frozen=True)
class Perks:
    """What a house does for /farm and /dig."""

    greenhouse: bool = False
    toolshed: bool = False
    farm_bonus: float = 0.0
    dig_bonus: float = 0.0


async def perks(redis_client, user_id: int, now: float) -> Perks:
    house = await get(redis_client, user_id, now)
    if house is None:
        return Perks()
    greenhouse, toolshed = "greenhouse" in house.upgrades, "toolshed" in house.upgrades
    chore = house.maid_on(now)
    farm = (GREENHOUSE_BONUS + (MAID_CHORE_BONUS if chore == "garden" else 0.0)) if greenhouse else 0.0
    dig = (TOOLSHED_BONUS + (MAID_CHORE_BONUS if chore == "tools" else 0.0)) if toolshed else 0.0
    return Perks(greenhouse, toolshed, round(farm, 4), round(dig, 4))


async def has_upgrade(redis_client, user_id: int, name: str) -> bool:
    raw = await redis_client.hget(house_key(user_id), "upgrades")
    return name in atomic.to_str(raw or "").split(",")
