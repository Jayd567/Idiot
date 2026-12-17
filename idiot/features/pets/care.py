"""Pure(ish) pet logic: adopting, feeding/washing/playing, computing
current stats, and detecting abandonment. The only economy/ touchpoint is
adopt() debiting the purchase price -- everything else here is just
Redis hash reads/writes and arithmetic on timestamps, no discord.py.

A pet's whole state lives in one Redis hash per user
(`pets:owned:<user_id>`) with four fields: species, fed_at, washed_at,
played_at (all unix timestamps, as strings). There's deliberately no
background loop decaying these -- every stat is just `100 * (1 -
elapsed_hours / STAT_DECAY_HOURS)`, computed fresh from that timestamp
whenever anyone actually asks (see compute_stats()), the same "do the
math from a stored timestamp instead of ticking a loop" idea as
economy/quotas.py's daily reset.
"""
import time
from dataclasses import dataclass

from idiot.features.economy import atomic as economy_atomic
from idiot.features.economy import wallet as economy_wallet
from idiot.features.economy import treasury as economy_treasury
from idiot.features.economy import inventory as economy_inventory
from idiot.features.economy.items import COLLAR, LEASH, MICROCHIP

from .config import (
    PET_SPECIES,
    CARE_ACTION_COOLDOWN_HOURS,
    STAT_DECAY_HOURS,
    ABANDON_GRACE_HOURS,
    HOME_HAPPINESS_SLOWDOWN,
)
from .items import CARE_ITEMS

_ACTION_FIELDS = {"feed": "fed_at", "wash": "washed_at", "play": "played_at"}


def _pet_key(user_id: int) -> str:
    return f"pets:owned:{user_id}"


@dataclass
class PetRecord:
    species_key: str
    adopted_at: float
    fed_at: float
    washed_at: float
    played_at: float
    chipped: bool = False
    sheltered: bool = False  # the owner has a house

    def decay_hours(self, stat: str) -> float:
        if stat == "happiness" and self.sheltered:
            return STAT_DECAY_HOURS * HOME_HAPPINESS_SLOWDOWN
        return STAT_DECAY_HOURS

    @property
    def species(self):
        return PET_SPECIES[self.species_key]


async def _read_record(redis_client, user_id: int) -> PetRecord | None:
    raw = await redis_client.hgetall(_pet_key(user_id))
    if not raw:
        return None
    # redis.asyncio returns bytes for both keys and values by default
    # (this package doesn't set decode_responses=True, matching
    # economy/atomic.py's to_str() convention).
    data = {economy_atomic.to_str(k): economy_atomic.to_str(v) for k, v in raw.items()}
    species_key = data.get("species")
    if species_key not in PET_SPECIES:
        return None
    return PetRecord(
        species_key=species_key,
        adopted_at=float(data.get("adopted_at", 0)),
        fed_at=float(data.get("fed_at", 0)),
        washed_at=float(data.get("washed_at", 0)),
        played_at=float(data.get("played_at", 0)),
        chipped=data.get("chipped") == "1",
        # housing/ depends on pets/, not the other way round, so this reads
        # the house key directly instead of importing housing.store.
        sheltered=bool(await redis_client.exists(f"housing:house:{user_id}")),
    )


def compute_stats(record: PetRecord, now: float) -> dict[str, int]:
    """Returns {"hunger": 0-100, "cleanliness": 0-100, "happiness": 0-100}
    -- each is 100 right after its matching action and linearly decays to
    0 over STAT_DECAY_HOURS. A maintenance-free species (Rock) is always
    100/100/100 -- it never needed the action in the first place."""
    if record.species.maintenance_free:
        return {"hunger": 100, "cleanliness": 100, "happiness": 100}

    def _decayed(last_at: float, stat: str) -> int:
        elapsed_hours = max(0.0, (now - last_at) / 3600.0)
        remaining = 100.0 * (1.0 - elapsed_hours / record.decay_hours(stat))
        # round(), not int()/truncation -- a pet fed a fraction of a
        # second ago should read 100, not 99, and one right on the edge
        # of hitting 0 should still round down to 0 rather than clinging
        # to 1 forever.
        return max(0, min(100, round(remaining)))

    return {
        "hunger": _decayed(record.fed_at, "hunger"),
        "cleanliness": _decayed(record.washed_at, "cleanliness"),
        "happiness": _decayed(record.played_at, "happiness"),
    }


def _abandonment_reason(record: PetRecord, now: float) -> str | None:
    """Returns which need (if any) has been sitting at 0 long enough
    (STAT_DECAY_HOURS to hit 0, plus ABANDON_GRACE_HOURS of being ignored
    there) to make the pet leave -- None if it's still safe. A
    microchipped pet (see use_microchip() below) never leaves, no matter
    how neglected -- that's the whole point of the item."""
    if record.species.maintenance_free or record.chipped:
        return None
    checks = (("hunger", record.fed_at), ("cleanliness", record.washed_at), ("happiness", record.played_at))
    for label, last_at in checks:
        if now - last_at >= (record.decay_hours(label) + ABANDON_GRACE_HOURS) * 3600.0:
            return label
    return None


_DEPARTURE_FLAVOR = {
    "hunger": "starving and neglected, {name} finally wandered off looking for food and never came back.",
    "cleanliness": "filthy and miserable, {name} ran away rather than live like that another day.",
    "happiness": "bored and lonely for far too long, {name} lost all trust in you and left for good.",
}


async def get_pet(redis_client, user_id: int) -> tuple[PetRecord | None, str | None]:
    """Returns (record, departure_message). departure_message is set (and
    the pet's Redis record deleted) exactly when this call is the one
    that discovers the pet has been neglected long enough to be gone --
    every abandonment check happens lazily, right here, rather than on a
    background loop."""
    record = await _read_record(redis_client, user_id)
    if record is None:
        return None, None
    now = time.time()
    reason = _abandonment_reason(record, now)
    if reason is not None:
        await redis_client.delete(_pet_key(user_id))
        message = _DEPARTURE_FLAVOR[reason].format(name=f"your {record.species.name}")
        return None, message
    return record, None



async def tend(redis_client, user_id: int, now: float) -> bool:
    """Feeds, washes and plays with the pet all at once, skipping the usual
    cooldowns (a house's Robot Maid does this). False if there's no pet."""
    record, _departure_message = await get_pet(redis_client, user_id)
    if record is None:
        return False
    await redis_client.hset(_pet_key(user_id), mapping={"fed_at": now, "washed_at": now, "played_at": now})
    return True

@dataclass
class AdoptResult:
    outcome: str  # "unknown_species", "already_have_pet", "insufficient_funds", "success"
    species_label: str = ""
    price: int = 0


async def adopt(redis_client, user_id: int, guild_id: int, species_key: str) -> AdoptResult:
    species = PET_SPECIES.get(species_key)
    if species is None:
        return AdoptResult(outcome="unknown_species")

    existing, _departure_message = await get_pet(redis_client, user_id)
    if existing is not None:
        return AdoptResult(outcome="already_have_pet", species_label=existing.species.name)

    debited = await economy_wallet.debit_wallet(redis_client, user_id, species.price)
    if not debited:
        return AdoptResult(outcome="insufficient_funds", species_label=species.name, price=species.price)

    # A straightforward one-time purchase from the bot, not a player --
    # same sink shape as an item purchase: wallet -> treasury.
    await economy_treasury.deposit_to_treasury(redis_client, species.price)

    now = time.time()
    await redis_client.hset(
        _pet_key(user_id),
        mapping={
            "species": species_key,
            "adopted_at": str(now),
            "fed_at": str(now),
            "washed_at": str(now),
            "played_at": str(now),
        },
    )
    return AdoptResult(outcome="success", species_label=species.name, price=species.price)


async def release(redis_client, user_id: int) -> bool:
    """Voluntarily give up your current pet. Returns False if you didn't
    have one to begin with."""
    existing, _departure_message = await get_pet(redis_client, user_id)
    if existing is None:
        return False
    await redis_client.delete(_pet_key(user_id))
    return True


@dataclass
class CareResult:
    outcome: str  # "no_pet", "no_maintenance_needed", "cooldown", "success"
    cooldown_remaining_seconds: int = 0


async def perform_care(redis_client, user_id: int, action: str) -> CareResult:
    field = _ACTION_FIELDS[action]  # commands.py only ever passes a valid action
    record, _departure_message = await get_pet(redis_client, user_id)
    if record is None:
        return CareResult(outcome="no_pet")
    if record.species.maintenance_free:
        return CareResult(outcome="no_maintenance_needed")

    last_at = getattr(record, field)
    now = time.time()
    elapsed_seconds = now - last_at
    cooldown_seconds = CARE_ACTION_COOLDOWN_HOURS * 3600.0
    if elapsed_seconds < cooldown_seconds:
        return CareResult(outcome="cooldown", cooldown_remaining_seconds=int(cooldown_seconds - elapsed_seconds))

    await redis_client.hset(_pet_key(user_id), field, str(now))
    return CareResult(outcome="success")


@dataclass
class UseItemResult:
    # "no_pet", "unknown_item", "wrong_species", "not_owned", "success"
    outcome: str
    bonus_action: str | None = None


async def use_care_item(redis_client, user_id: int, item_id: str) -> UseItemResult:
    """Consumes one Kibble/Water/Toys/Catnip/Dog Treats/Cat Treats to
    instantly reset the matching care action's timestamp -- bypassing
    its cooldown entirely, unlike perform_care() above which enforces
    it. See pets/items.py's CARE_ITEMS for which item maps to which
    action/species/bonus."""
    care_item = CARE_ITEMS.get(item_id)
    if care_item is None:
        return UseItemResult(outcome="unknown_item")

    record, _departure_message = await get_pet(redis_client, user_id)
    if record is None:
        return UseItemResult(outcome="no_pet")
    if care_item.species is not None and record.species_key != care_item.species:
        return UseItemResult(outcome="wrong_species")

    taken = await economy_inventory.remove_item(redis_client, user_id, item_id, 1)
    if not taken:
        return UseItemResult(outcome="not_owned")

    now = time.time()
    mapping = {_ACTION_FIELDS[care_item.action]: str(now)}
    if care_item.bonus_action is not None:
        mapping[_ACTION_FIELDS[care_item.bonus_action]] = str(now)
    await redis_client.hset(_pet_key(user_id), mapping=mapping)
    return UseItemResult(outcome="success", bonus_action=care_item.bonus_action)


@dataclass
class MicrochipResult:
    outcome: str  # "no_pet", "already_chipped", "not_owned", "success"


async def use_microchip(redis_client, user_id: int) -> MicrochipResult:
    """Consumes one Microchipping item to permanently flag the CURRENT
    pet as immune to abandonment (see _abandonment_reason() above) --
    releasing this pet and adopting a new one starts over un-chipped."""
    record, _departure_message = await get_pet(redis_client, user_id)
    if record is None:
        return MicrochipResult(outcome="no_pet")
    if record.chipped:
        return MicrochipResult(outcome="already_chipped")

    taken = await economy_inventory.remove_item(redis_client, user_id, MICROCHIP, 1)
    if not taken:
        return MicrochipResult(outcome="not_owned")

    await redis_client.hset(_pet_key(user_id), "chipped", "1")
    return MicrochipResult(outcome="success")


@dataclass
class WalkResult:
    outcome: str  # "no_pet", "no_maintenance_needed", "missing_gear", "success"


async def walk(redis_client, user_id: int) -> WalkResult:
    """Requires owning BOTH a Collar and a Leash (neither consumed --
    they're permanent gear, checked the same way economy/commands.py
    checks activities/'s tool ownership). Refreshes happiness the same
    as a play session; doesn't bypass anything else, so it's a nice-to-
    have alternate way to play rather than a strictly-better one."""
    record, _departure_message = await get_pet(redis_client, user_id)
    if record is None:
        return WalkResult(outcome="no_pet")
    if record.species.maintenance_free:
        return WalkResult(outcome="no_maintenance_needed")

    owned = await economy_inventory.get_inventory(redis_client, user_id)
    if owned.get(COLLAR, 0) < 1 or owned.get(LEASH, 0) < 1:
        return WalkResult(outcome="missing_gear")

    await redis_client.hset(_pet_key(user_id), "played_at", str(time.time()))
    return WalkResult(outcome="success")
