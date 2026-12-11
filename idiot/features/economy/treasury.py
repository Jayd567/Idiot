"""The global treasury + frozen vault: the fixed-supply core of the
economy. See config.py for TOTAL_SUPPLY / INITIAL_CIRCULATION.

Invariant that must hold after every single operation anywhere in this
whole package:

    treasury + vault + sum(every wallet) + sum(coins escrowed in market
    listings) == TOTAL_SUPPLY, always.

Nothing anywhere creates or destroys a coin -- every credit() call in
this package (wallet.py, market.py, ...) has a matching debit() call
somewhere else, and vice versa. If you add a new command or sink/faucet,
that invariant is the thing to double check before shipping it.
"""
import time

from . import atomic
from .config import (
    TOTAL_SUPPLY,
    INITIAL_CIRCULATION,
    INITIAL_VAULT,
    WORK_BASE_REWARD,
    ECONOMY_SCALAR_FLOOR,
    ECONOMY_SCALAR_CEILING,
)

TREASURY_KEY = "economy:treasury"
VAULT_KEY = "economy:vault"
INIT_FLAG_KEY = "economy:initialized"
SCALAR_HISTORY_KEY = "economy:scalar_history"

TREASURY_LOCK_NAME = "economy:lock:treasury"
VAULT_LOCK_NAME = "economy:lock:vault"

# How many scalar snapshots to keep around (newest first) -- generous
# relative to the default 10-minute vault-drop-loop check interval that
# actually records them (see vault_drops.py), enough for several days of
# history regardless of how that interval's tuned. Cheap to keep this
# many: each entry is just a short "timestamp:scalar" string.
SCALAR_HISTORY_MAX_ENTRIES = 2000


async def ensure_initialized(redis_client) -> None:
    """The Day-One Split: seed the treasury/vault exactly once, ever.
    Uses SETNX (set-if-not-already-set) so this is safe to call on every
    single bot startup without ever re-seeding -- and silently wiping out
    -- a treasury/vault that's already been played with."""
    seeded = await redis_client.setnx(INIT_FLAG_KEY, "1")
    if seeded:
        await redis_client.set(TREASURY_KEY, INITIAL_CIRCULATION)
        await redis_client.set(VAULT_KEY, INITIAL_VAULT)


async def get_treasury_balance(redis_client) -> int:
    return await atomic.get_int(redis_client, TREASURY_KEY)


async def get_vault_balance(redis_client) -> int:
    return await atomic.get_int(redis_client, VAULT_KEY)


async def withdraw_from_treasury(redis_client, amount: int) -> bool:
    """A faucet paying a player out: subtract from the treasury. Returns
    False (the payout should NOT happen) if the treasury can't cover it
    -- the network is broke, players just have to wait on a vault drop
    (see vault_drops.py)."""
    async with atomic.lock_for(TREASURY_LOCK_NAME):
        return await atomic.try_debit(redis_client, TREASURY_KEY, amount)


async def deposit_to_treasury(redis_client, amount: int) -> None:
    """A sink: item-purchase taxes, robbery fines, transaction taxes --
    coins leaving a player's wallet via anything in this package always
    land back here, never anywhere else."""
    async with atomic.lock_for(TREASURY_LOCK_NAME):
        await atomic.credit(redis_client, TREASURY_KEY, amount)


async def get_total_active_circulation(redis_client) -> int:
    """Every coin that isn't frozen in the vault or sitting in the
    treasury itself -- i.e. everything actually out in the wild (player
    wallets + coins escrowed in market listings). Can be read as 0 or
    even negative right after ensure_initialized() seeds a fresh network
    (vault + treasury == TOTAL_SUPPLY at that instant); get_economy_scalar
    below treats that the same as any other degenerate denominator."""
    vault = await get_vault_balance(redis_client)
    treasury_balance = await get_treasury_balance(redis_client)
    return TOTAL_SUPPLY - vault - treasury_balance


async def get_economy_scalar(redis_client) -> float:
    """The dynamic system scalar every faucet payout gets multiplied by:
    Global Treasury balance / Total Active Circulation. A treasury that's
    flush relative to what's actually in players' hands scales rewards
    up; a treasury that's been drained down relative to circulation
    scales them down. Replaces the old fixed per-guild claims-halving
    curve with one number reacting to the whole network's actual state.

    Floored at ECONOMY_SCALAR_FLOOR so a drained treasury can never scale
    a payout all the way to zero. Any lookup failure (Redis down, a bad
    read, a zero/negative circulation denominator) falls back to 1.0 --
    an unscaled, "normal" payout -- rather than letting a faucet command
    crash outright."""
    try:
        treasury_balance = await get_treasury_balance(redis_client)
        active_circulation = await get_total_active_circulation(redis_client)
        if treasury_balance is None or active_circulation is None:
            return 1.0
        if active_circulation <= 0:
            return 1.0
        scalar = treasury_balance / active_circulation
    except Exception:
        return 1.0
    return min(ECONOMY_SCALAR_CEILING, max(ECONOMY_SCALAR_FLOOR, scalar))


async def get_current_work_reward(redis_client) -> int:
    """Current /work payout: the flat WORK_BASE_REWARD baseline scaled by
    the dynamic economy scalar above."""
    scalar = await get_economy_scalar(redis_client)
    return max(1, int(WORK_BASE_REWARD * scalar))


async def record_scalar_snapshot(redis_client) -> None:
    """Appends the current economy scalar (with a timestamp) to a capped
    history list -- called once per tick of vault_drops.py's background
    loop, not from any player-facing command, so this is the only writer
    and there's no lock/race to worry about. Newest entry always ends up
    at index 0 (LPUSH), and the list is trimmed back down to
    SCALAR_HISTORY_MAX_ENTRIES every time so it can never grow
    unbounded."""
    scalar = await get_economy_scalar(redis_client)
    await redis_client.lpush(SCALAR_HISTORY_KEY, f"{time.time()}:{scalar}")
    await redis_client.ltrim(SCALAR_HISTORY_KEY, 0, SCALAR_HISTORY_MAX_ENTRIES - 1)


async def get_scalar_trend(redis_client, lookback_seconds: int = 3600) -> tuple[float, float | None]:
    """Returns (current_scalar, scalar_from_about_`lookback_seconds`_ago).
    The second value is None if there isn't at least that much history
    yet (a freshly started bot, or record_scalar_snapshot() hasn't run
    enough times). Scans newest-to-oldest (matching LPUSH's ordering) for
    the first entry old enough to satisfy the lookback -- i.e. the
    reading closest to, but not more recent than, `lookback_seconds` ago."""
    current = await get_economy_scalar(redis_client)
    cutoff = time.time() - lookback_seconds
    raw_entries = await redis_client.lrange(SCALAR_HISTORY_KEY, 0, SCALAR_HISTORY_MAX_ENTRIES - 1)
    for raw_entry in raw_entries:
        entry = atomic.to_str(raw_entry)
        ts_str, _, scalar_str = entry.partition(":")
        try:
            ts = float(ts_str)
            if ts <= cutoff:
                return current, float(scalar_str)
        except ValueError:
            continue
    return current, None
