"""Per-player buffs unlocked by consuming certain items (see items.py) or
ordering certain restaurant food (see restaurant/orders.py). Lucky
Trinket is a TIMED buff (a Redis key with a TTL -- it just stops
existing when it expires, no cleanup job needed, same idiom as
economy/quotas.py's per-day keys). ProductivityPill is a ONE-SHOT buff
instead: armed by /use, consumed (and deleted) the moment it's actually
applied to a payout, whenever that happens to be -- the TTL there is
just a safety net so an armed-and-forgotten pill doesn't sit forever.

Food Boost and Energy Boost (both from restaurant/'s /restaurant order)
are two more TIMED buffs, same idiom as Lucky Trinket, except their
fraction/cap/duration come from whichever menu item was ordered (see
restaurant/config.py's ITEM_BUFF_PROFILES) rather than fixed constants
here. They're deliberately two separate buff slots, not one: Food Boost
only ever touches gambling win payouts (same as Lucky Trinket), Energy
Boost only ever touches /work/beg/crime/mini-game/activity payouts (same
as ProductivityPill) -- ordering a drink and a heavy meal in the same
window can have both active at once, stacking additively same as Lucky
Trinket + Food Boost already do on the gambling side.
"""
from . import atomic as economy_atomic
from .config import (
    LUCKY_TRINKET_DURATION_SECONDS,
    LUCKY_TRINKET_BOOST_FRACTION,
    LUCKY_TRINKET_MAX_BONUS_PER_WIN,
    PRODUCTIVITY_PILL_ARMED_SECONDS,
    PRODUCTIVITY_PILL_BOOST_FRACTION,
    PRODUCTIVITY_PILL_MAX_BONUS_PER_USE,
)


def _lucky_key(user_id: int) -> str:
    return f"economy:buff:lucky:{user_id}"


async def activate_lucky_boost(redis_client, user_id: int) -> None:
    """Called once, when a Lucky Trinket is /use'd -- see
    economy/commands.py's use_cmd(). Re-using while already active just
    resets the timer back to the full duration, it doesn't stack."""
    await redis_client.set(_lucky_key(user_id), "1", ex=LUCKY_TRINKET_DURATION_SECONDS)


async def get_lucky_seconds_remaining(redis_client, user_id: int) -> int:
    ttl = await redis_client.ttl(_lucky_key(user_id))
    return ttl if ttl and ttl > 0 else 0


async def apply_lucky_boost(redis_client, user_id: int, amount: int) -> int:
    """Called from gambling/wagering.py's pay_winnings() for every
    gambling win -- returns `amount` unchanged if no boost is active, or
    boosted if it is. The bonus is LUCKY_TRINKET_BOOST_FRACTION of the
    win, but never more than LUCKY_TRINKET_MAX_BONUS_PER_WIN flat coins --
    see that constant's docstring in config.py for why an uncapped
    percentage here would let a huge bet turn a flat-price item into a
    payout multiplier that scales with how much someone can already
    afford to wager."""
    if amount <= 0:
        return amount
    remaining = await get_lucky_seconds_remaining(redis_client, user_id)
    if remaining <= 0:
        return amount
    bonus = min(int(round(amount * LUCKY_TRINKET_BOOST_FRACTION)), LUCKY_TRINKET_MAX_BONUS_PER_WIN)
    return amount + bonus


def _productivity_key(user_id: int) -> str:
    return f"economy:buff:productivity:{user_id}"


async def activate_productivity_boost(redis_client, user_id: int) -> None:
    """Called once, when a ProductivityPill is /use'd. Arms the flag;
    it stays armed (see PRODUCTIVITY_PILL_ARMED_SECONDS) until the next
    call to consume_productivity_boost() actually applies and clears it."""
    await redis_client.set(_productivity_key(user_id), "1", ex=PRODUCTIVITY_PILL_ARMED_SECONDS)


async def consume_productivity_boost(redis_client, user_id: int, amount: int) -> int:
    """Called from every non-gambling faucet payout path (/work, /beg,
    /crime in economy/commands.py + economy/crime.py, and games/payout.py's
    pay_out() -- which activities/ also goes through). If a ProductivityPill
    is armed, deletes the flag and returns `amount` boosted by
    PRODUCTIVITY_PILL_BOOST_FRACTION, capped at PRODUCTIVITY_PILL_MAX_BONUS_PER_USE
    flat coins (same reasoning as apply_lucky_boost()'s cap above -- most
    payouts this applies to are small, but activities/farming.py's
    cash-out sums a whole grid into one lump payout that can get large on
    a good run, and an uncapped % of that would be the same "flat item
    price, uncapped payout" problem the Lucky Trinket cap exists to
    avoid). Otherwise returns `amount` unchanged. One-shot: calling this a
    second time right after gets nothing, even if the first call's payout
    ended up being 0 for an unrelated reason (quota/treasury dry) -- that's
    an accepted edge case, not worth a rollback path for how rare it is."""
    if amount <= 0:
        return amount
    key = _productivity_key(user_id)
    armed = await redis_client.get(key)
    if not armed:
        return amount
    await redis_client.delete(key)
    bonus = min(int(round(amount * PRODUCTIVITY_PILL_BOOST_FRACTION)), PRODUCTIVITY_PILL_MAX_BONUS_PER_USE)
    return amount + bonus


def _food_key(user_id: int) -> str:
    return f"economy:buff:food:{user_id}"


async def activate_food_boost(redis_client, user_id: int, boost_fraction: float, max_bonus: int, duration_seconds: int) -> None:
    """Called from restaurant/orders.py when the ordered item's buff
    profile is "gambling". Re-ordering (even a different item) while
    already active overwrites both the numbers and the timer -- same
    "doesn't stack, just resets" behavior as activate_lucky_boost()."""
    key = _food_key(user_id)
    await redis_client.hset(key, mapping={"fraction": str(boost_fraction), "max_bonus": str(max_bonus)})
    await redis_client.expire(key, duration_seconds)


async def get_food_seconds_remaining(redis_client, user_id: int) -> int:
    ttl = await redis_client.ttl(_food_key(user_id))
    return ttl if ttl and ttl > 0 else 0


async def apply_food_boost(redis_client, user_id: int, amount: int) -> int:
    """Called from gambling/wagering.py's pay_winnings(), alongside
    apply_lucky_boost() above -- both can be active at once and stack
    additively (different sources: a Lucky Trinket item vs. a snack),
    same as tax and treasury-cap logic already layering on top of each
    other. Returns `amount` unchanged if no food boost is active."""
    if amount <= 0:
        return amount
    raw = await redis_client.hgetall(_food_key(user_id))
    if not raw:
        return amount
    decoded = {economy_atomic.to_str(k): economy_atomic.to_str(v) for k, v in raw.items()}
    fraction = float(decoded["fraction"])
    max_bonus = float(decoded["max_bonus"])
    bonus = min(int(round(amount * fraction)), int(max_bonus))
    return amount + bonus


def _energy_key(user_id: int) -> str:
    return f"economy:buff:energy:{user_id}"


async def activate_energy_boost(redis_client, user_id: int, boost_fraction: float, max_bonus: int, duration_seconds: int) -> None:
    """Called from restaurant/orders.py when the ordered item's buff
    profile is "energy" -- a heavy/filling meal. Same shape as
    activate_food_boost() above, just a separate Redis key so a gambling
    boost and an energy boost from two different orders can be active at
    the same time without one overwriting the other."""
    key = _energy_key(user_id)
    await redis_client.hset(key, mapping={"fraction": str(boost_fraction), "max_bonus": str(max_bonus)})
    await redis_client.expire(key, duration_seconds)


async def get_energy_seconds_remaining(redis_client, user_id: int) -> int:
    ttl = await redis_client.ttl(_energy_key(user_id))
    return ttl if ttl and ttl > 0 else 0


async def apply_energy_boost(redis_client, user_id: int, amount: int) -> int:
    """Called from every non-gambling faucet payout path -- same call
    sites as consume_productivity_boost() (/work, /beg, /crime in
    economy/commands.py + economy/crime.py, and games/payout.py's
    pay_out()) -- alongside that one-shot pill boost, not instead of it;
    the two stack additively, same reasoning as apply_lucky_boost() and
    apply_food_boost() stacking on the gambling side. Unlike the pill,
    this is TIMED and NOT one-shot: it applies to every faucet payout
    until the duration runs out, not just the next one. Returns `amount`
    unchanged if no energy boost is active."""
    if amount <= 0:
        return amount
    raw = await redis_client.hgetall(_energy_key(user_id))
    if not raw:
        return amount
    decoded = {economy_atomic.to_str(k): economy_atomic.to_str(v) for k, v in raw.items()}
    fraction = float(decoded["fraction"])
    max_bonus = float(decoded["max_bonus"])
    bonus = min(int(round(amount * fraction)), int(max_bonus))
    return amount + bonus


# --- Meals and rest (both set by housing/) ---------------------------------

def _meal_key(user_id: int) -> str:
    return f"economy:buff:meal:{user_id}"


def _rested_key(user_id: int) -> str:
    return f"economy:buff:rested:{user_id}"


async def set_meal(redis_client, user_id: int, cut: float, duration_seconds: int) -> None:
    """A home-cooked meal: cooldowns on /work, /beg, /crime, /hunt, /dig and
    /farm are `cut` shorter until it wears off. A new meal replaces the old."""
    await redis_client.set(_meal_key(user_id), str(cut), ex=duration_seconds)


async def meal_cut(redis_client, user_id: int) -> float:
    raw = await redis_client.get(_meal_key(user_id))
    return float(economy_atomic.to_str(raw)) if raw else 0.0


async def cooldown_seconds(redis_client, user_id: int, base_seconds: int) -> int:
    return max(1, round(base_seconds * (1 - await meal_cut(redis_client, user_id))))


async def set_rested(redis_client, user_id: int, bonus: float, starts_at: float, until: float) -> None:
    """After a full night's sleep: /hunt, /dig and /farm pay `bonus` more
    from `starts_at` (when you wake up) until `until`."""
    key = _rested_key(user_id)
    await redis_client.hset(key, mapping={"bonus": str(bonus), "starts_at": str(starts_at), "until": str(until)})
    await redis_client.expireat(key, int(until) + 1)


async def clear_rested(redis_client, user_id: int) -> None:
    await redis_client.delete(_rested_key(user_id))


async def rested_until(redis_client, user_id: int, now: float) -> float | None:
    raw = await redis_client.hgetall(_rested_key(user_id))
    if not raw:
        return None
    data = {economy_atomic.to_str(k): float(economy_atomic.to_str(v)) for k, v in raw.items()}
    return data["until"] if data["starts_at"] <= now < data["until"] else None


async def apply_rested_boost(redis_client, user_id: int, amount: int, now: float) -> int:
    if amount <= 0:
        return amount
    raw = await redis_client.hgetall(_rested_key(user_id))
    if not raw:
        return amount
    data = {economy_atomic.to_str(k): float(economy_atomic.to_str(v)) for k, v in raw.items()}
    if not data["starts_at"] <= now < data["until"]:
        return amount
    return amount + round(amount * data["bonus"])
