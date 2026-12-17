"""Factories in Redis, and everything that moves coins or items for them.

Nothing here runs on a timer. A shift stores when it started and when (if
ever) it breaks down, and progress() works out the rest from the clock, so
a bot restart in the middle of a shift changes nothing.

Monopolies (monopoly.py) run shifts the same way, so the shift helpers
below take any record with the `Works` fields, not just a Factory.
"""
import json
import math
import random
import time
from dataclasses import asdict, dataclass, field

from idiot.features.economy import atomic, inventory, treasury, wallet
from idiot.features.economy.items import CRATE_TIERS, SCRAP_METAL

from . import modifier_list, shifts
from .config import REPAIR_FRACTION, REPAIR_MIN
from .modifiers import Context, Effects, resolve

try:  # a house workbench repairs factories (see _auto_repair)
    from idiot.features.housing import store as housing_store
    from idiot.features.housing.config import WORKBENCH_DISCOUNT
except Exception:
    housing_store = None


class Refused(Exception):
    """Raised with a message for the player when an action isn't allowed.
    Nothing has been charged when this is raised."""


@dataclass
class Shift:
    workers: int
    hours: int
    tier: int
    cost: int
    start: float
    breakdown_at: float | None
    repaired_at: float | None = None
    paid_by: int = 0
    # Modifier effects, fixed when the shift starts so swapping can't change it.
    output: float = 1.0
    quality: float = 0.0
    repair: float = 1.0
    tiredness_cut: int = 0
    shifted: int = 0  # crates moved a star up or down by `quality` so far

    @property
    def length(self) -> float:
        return self.hours * shifts.HOUR

    def ends_at(self) -> float:
        """When it finished or will finish, assuming any breakdown is fixed now."""
        if self.breakdown_at is None:
            return self.start + self.length
        if self.repaired_at is None:
            return float("inf")
        return self.repaired_at + self.length - self.breakdown_at


@dataclass
class Works:
    """What a factory and a monopoly share: one crew, one shift at a time."""

    tiredness: int = 0
    last_shift_end: float = 0.0
    shift: Shift | None = None
    stored: dict = field(default_factory=dict)  # star tier -> crates waiting
    collected_from_shift: int = 0


@dataclass
class Factory(Works):
    owner_id: int = 0
    name: str | None = None
    size: str = "small"
    rename_allowed: bool = False
    monopoly_id: str | None = None
    equipped: list = field(default_factory=lambda: [None, None, None])  # modifier ids
    lifetime_crates: int = 0
    next_milestone: int = 250
    milestones_hit: int = 0


@dataclass
class Progress:
    state: str  # "idle", "running", "broken" or "done"
    made: int
    ready: int
    seconds_left: float


def key(owner_id: int) -> str:
    return f"factory:{owner_id}"


def lock(owner_id: int):
    return atomic.lock_for(key(owner_id))


def to_json(record) -> str:
    return json.dumps(asdict(record))


def from_json(cls, raw):
    data = json.loads(atomic.to_str(raw))
    if data.get("shift"):
        data["shift"] = Shift(**data["shift"])
    data["stored"] = {int(tier): count for tier, count in data.get("stored", {}).items()}
    return cls(**data)


async def load(redis_client, owner_id: int, now: float | None = None) -> Factory | None:
    raw = await redis_client.get(key(owner_id))
    if raw is None:
        return None
    factory = from_json(Factory, raw)
    await _auto_repair(redis_client, factory, time.time() if now is None else now)
    return factory


async def _auto_repair(redis_client, factory: Factory, now: float) -> None:
    """A house workbench fixes a broken-down factory the moment it breaks,
    for less than a normal repair, so the shift never sits idle. Only for a
    factory on its own (a monopoly's shift is shared), and only if the owner
    can pay; otherwise it waits for /factory repair like before."""
    shift = factory.shift
    if housing_store is None or factory.monopoly_id or shift is None or shift.repaired_at is not None:
        return
    if progress(factory, now).state != "broken":
        return
    if not await housing_store.has_upgrade(redis_client, factory.owner_id, "workbench"):
        return
    coins = round(repair_cost(factory, now) * (1 - WORKBENCH_DISCOUNT))
    if not await wallet.debit_wallet(redis_client, factory.owner_id, coins):
        return
    await treasury.deposit_to_treasury(redis_client, coins)
    shift.repaired_at = shift.start + shift.breakdown_at
    await save(redis_client, factory)


async def save(redis_client, factory: Factory) -> None:
    await redis_client.set(key(factory.owner_id), to_json(factory))


async def _require(redis_client, owner_id: int) -> Factory:
    factory = await load(redis_client, owner_id)
    if factory is None:
        raise Refused("You don't have a factory yet. Build one with `/factory build`.")
    return factory


async def charge(redis_client, user_id: int, coins: int, what: str) -> None:
    if coins <= 0:
        return
    if not await wallet.debit_wallet(redis_client, user_id, coins):
        raise Refused(f"You need **{coins:,}** coins for {what}.")
    await treasury.deposit_to_treasury(redis_client, coins)


# --- Modifiers --------------------------------------------------------------


def equipped_effects(factory: Factory, ctx: Context) -> Effects:
    mods = [modifier_list.get(mod_id) for mod_id in factory.equipped if mod_id]
    return resolve([(mod, factory.size) for mod in mods if mod], ctx)


def shift_context(factory: Factory, workers: int, hours: int) -> tuple[Context, int]:
    """The context a shift's modifiers are judged in, and the crew limit
    before modifier crew (which only ever depends on factory size)."""
    base = shifts.SIZES[factory.size].max_crew
    crew = int(equipped_effects(factory, Context(size=factory.size)).crew)
    return Context(hours=hours, workers=workers, max_crew=base + crew, size=factory.size), base


# --- Shifts (shared with monopolies) --------------------------------------


def progress(works: Works, now: float, bonus: float = 1.0) -> Progress:
    shift = works.shift
    if shift is None:
        return Progress("idle", 0, 0, 0.0)
    worked = shifts.worked_seconds(shift.start, shift.hours, shift.breakdown_at, shift.repaired_at, now)
    made = shifts.crates_made(shift.workers, shift.hours, worked, bonus * shift.output)
    ready = made - works.collected_from_shift
    if worked >= shift.length:
        return Progress("done", made, ready, 0.0)
    if shift.breakdown_at is not None and shift.repaired_at is None and worked >= shift.breakdown_at:
        return Progress("broken", made, ready, shift.length - worked)
    return Progress("running", made, ready, shift.length - worked)


def gather(works: Works, now: float, bonus: float = 1.0) -> None:
    """Moves crates made so far into `stored`, and closes the shift if it's over."""
    shift = works.shift
    if shift is None:
        return
    current = progress(works, now, bonus)
    if current.ready > 0:
        moved, tier = 0, shift.tier
        if shift.quality:
            # A share of crates moves a star; counted against the whole shift so
            # gathering often or rarely gives the same result.
            target = math.floor(current.made * abs(shift.quality))
            moved = min(current.ready, max(0, target - shift.shifted))
            shift.shifted = max(shift.shifted, target)
            tier = min(3, shift.tier + 1) if shift.quality > 0 else max(1, shift.tier - 1)
        if tier == shift.tier:
            moved = 0
        works.stored[shift.tier] = works.stored.get(shift.tier, 0) + current.ready - moved
        if moved:
            works.stored[tier] = works.stored.get(tier, 0) + moved
        works.collected_from_shift = current.made
    if current.state == "done":
        added = max(0, shifts.SHIFTS[shift.hours].tiredness_added - shift.tiredness_cut)
        works.tiredness = min(shifts.MAX_TIREDNESS, works.tiredness + added)
        works.last_shift_end = shift.ends_at()
        works.shift = None
        works.collected_from_shift = 0


def take_stored(works: Works) -> dict[int, int]:
    crates = {tier: count for tier, count in works.stored.items() if count > 0}
    works.stored = {}
    return crates


def begin_shift(works: Works, workers: int, hours: int, max_crew: int, scalar: float, now: float,
                rng: random.Random, bonus: float = 1.0, effects: Effects | None = None) -> int:
    """Sets up a new shift on `works` and returns what it costs. Charge
    before saving; on a failed charge, drop the changed record. `max_crew`
    is before modifiers; `effects` adds any modifier crew."""
    effects = effects or Effects()
    max_crew += int(effects.crew)
    if hours not in shifts.SHIFTS:
        raise Refused("A shift is 2, 4, 6 or 8 hours.")
    if not 1 <= workers <= max_crew:
        raise Refused(f"Your crew can be 1 to {max_crew} workers.")
    gather(works, now, bonus)
    if works.shift is not None:
        state = progress(works, now, bonus).state
        raise Refused("It's broken down. Fix it with `/factory repair` first." if state == "broken"
                      else "A shift is already running.")
    works.tiredness = shifts.rested(works.tiredness, now - works.last_shift_end, effects.mult("rest"))
    cost = shifts.shift_cost(workers, hours, scalar, effects.mult("wages"), effects.mult("supplies"))
    works.shift = Shift(
        workers=workers,
        hours=hours,
        tier=shifts.tier_for(hours, works.tiredness),
        cost=cost,
        start=now,
        breakdown_at=shifts.roll_breakdown(hours, works.tiredness, rng, effects.mult("breakdowns")),
        output=effects.mult("output"),
        quality=effects.quality,
        repair=effects.mult("repair"),
        tiredness_cut=int(effects.tiredness),
    )
    works.collected_from_shift = 0
    return cost


def repair_cost(works: Works, now: float) -> int:
    if works.shift is None or progress(works, now).state != "broken":
        raise Refused("Nothing's broken.")
    return max(REPAIR_MIN, round(works.shift.cost * REPAIR_FRACTION * works.shift.repair))


def is_busy(works: Works, now: float) -> bool:
    return progress(works, now).state in ("running", "broken")


# --- Factory actions ---------------------------------------------------------


async def build(redis_client, owner_id: int, name: str, now: float) -> Factory:
    async with lock(owner_id):
        if await load(redis_client, owner_id) is not None:
            raise Refused("You already have a factory.")
        size = shifts.SIZES["small"]
        await charge(redis_client, owner_id, size.price, "a Small factory")
        factory = Factory(owner_id=owner_id, name=name, size="small", last_shift_end=now)
        await save(redis_client, factory)
        return factory


async def upgrade(redis_client, owner_id: int, now: float) -> Factory:
    async with lock(owner_id):
        factory = await _require(redis_client, owner_id)
        discount = equipped_effects(factory, Context(size=factory.size)).mult("upgrade")
        step = shifts.upgrade_cost(factory.size, discount)
        if step is None:
            raise Refused("Your factory is already Large.")
        if factory.monopoly_id or is_busy(factory, now):
            raise Refused("You can't upgrade during a shift or while it's part of a monopoly.")
        size, coins, materials = step
        owned = await inventory.get_inventory(redis_client, owner_id)
        missing = {item: qty - owned.get(item, 0) for item, qty in materials.items() if owned.get(item, 0) < qty}
        if missing:
            short = ", ".join(f"{qty} more {item.replace('_', ' ')}" for item, qty in missing.items())
            raise Refused(f"You need {short} to build a {shifts.SIZES[size].name} factory.")
        await charge(redis_client, owner_id, coins, f"the {shifts.SIZES[size].name} upgrade")
        for item, qty in materials.items():
            if not await inventory.remove_item(redis_client, owner_id, item, qty):
                # Spent elsewhere in the meantime: undo the charge.
                await treasury.withdraw_from_treasury(redis_client, coins)
                await wallet.credit_wallet(redis_client, owner_id, coins)
                raise Refused("Your materials changed while upgrading. Try again.")
        factory.size = size
        await save(redis_client, factory)
        return factory


async def start(redis_client, owner_id: int, workers: int, hours: int, scalar: float, now: float,
                rng: random.Random = random) -> Factory:
    async with lock(owner_id):
        factory = await _require(redis_client, owner_id)
        if factory.monopoly_id:
            raise Refused("Your factory is part of a monopoly, so it runs as one.")
        ctx, base_crew = shift_context(factory, workers, hours)
        effects = equipped_effects(factory, ctx)
        cost = begin_shift(factory, workers, hours, base_crew, scalar, now, rng, effects=effects)
        await charge(redis_client, owner_id, cost, "this shift's wages and supplies")
        factory.shift.paid_by = owner_id
        await save(redis_client, factory)
        return factory


async def collect(redis_client, owner_id: int, now: float) -> dict[int, int]:
    """Moves every finished crate into the owner's inventory and returns
    how many of each star tier moved."""
    async with lock(owner_id):
        factory = await _require(redis_client, owner_id)
        gather(factory, now)
        crates = take_stored(factory)
        factory.lifetime_crates += sum(crates.values())
        await save(redis_client, factory)
    for tier, count in crates.items():
        await inventory.add_item(redis_client, owner_id, CRATE_TIERS[tier], count)
    return crates


async def repair(redis_client, owner_id: int, with_part: bool, now: float) -> int:
    """Returns the coins charged (0 when a Scrap Metal was used)."""
    async with lock(owner_id):
        factory = await _require(redis_client, owner_id)
        coins = repair_cost(factory, now)
        if with_part:
            if not await inventory.remove_item(redis_client, owner_id, SCRAP_METAL, 1):
                raise Refused("You don't have any Scrap Metal.")
            coins = 0
        else:
            await charge(redis_client, owner_id, coins, "the repair")
        factory.shift.repaired_at = now
        await save(redis_client, factory)
        return coins


async def reset_name(redis_client, owner_id: int) -> None:
    async with lock(owner_id):
        factory = await _require(redis_client, owner_id)
        factory.name = None
        factory.rename_allowed = True
        await save(redis_client, factory)


async def rename(redis_client, owner_id: int, name: str) -> None:
    async with lock(owner_id):
        factory = await _require(redis_client, owner_id)
        if not factory.rename_allowed:
            raise Refused("Factory names are permanent. Only a server admin can reset one.")
        factory.name = name
        factory.rename_allowed = False
        await save(redis_client, factory)
