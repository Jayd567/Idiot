"""Shared Redis access + the in-process locking model this whole package
relies on for safety.

Every money-moving operation here follows a check-then-act pattern (read
a balance, verify it's enough, then write the new value) that is NOT
safe to run concurrently against the same key without a lock -- two
`/work` calls racing on GLOBAL_TREASURY could both read the same balance
and both succeed, effectively printing coins out of nowhere.

We guard against that with a plain `asyncio.Lock` per resource key,
rather than Redis-side transactions (WATCH/MULTI or a Lua/EVAL script).
That is a deliberate, NARROWER guarantee: it only protects against races
within this one bot process, not races between multiple processes
sharing the same Redis. That's fine here because the bot is the only
process that ever writes to any `economy:*` key -- idiot-voice never
touches the economy. If this ever grows into a multi-process deployment
(e.g. sharding the bot), swap these locks for real Redis-side
atomicity instead; a Lua script is the standard tool for that.
"""
import asyncio
import collections
import datetime

from .config import REDIS_URL

_redis_client = None


async def get_redis():
    """Lazily create the Redis client, same pattern as moderation.py's
    _get_redis() -- returns None (rather than
    raising) if the `redis` package isn't installed, so importing this
    package never breaks an install that doesn't have it, and callers just
    treat "no Redis" as "the economy game is unavailable right now"."""
    global _redis_client
    if _redis_client is None:
        try:
            import redis.asyncio as aioredis
        except ImportError:
            return None
        _redis_client = aioredis.from_url(REDIS_URL)
    return _redis_client


_locks: "collections.defaultdict[str, asyncio.Lock]" = collections.defaultdict(asyncio.Lock)


def lock_for(key: str) -> asyncio.Lock:
    """One lock per distinct resource key (e.g. one specific user's
    wallet, or the global treasury), created lazily and reused -- so
    unrelated resources (two different users' wallets) never block each
    other, only genuine contention on the SAME key ever serializes."""
    return _locks[key]


def to_str(value) -> str:
    """redis.asyncio returns bytes for everything by default (this
    package doesn't set decode_responses=True, matching moderation.py's
    existing Redis client) -- this is the one place that knows that."""
    return value.decode() if isinstance(value, (bytes, bytearray)) else value


async def get_int(redis_client, key: str, default: int = 0) -> int:
    raw = await redis_client.get(key)
    if raw is None:
        return default
    return int(raw)


async def try_debit(redis_client, key: str, amount: int) -> bool:
    """Subtract `amount` from the integer at `key`, but only if the
    current value is >= amount; otherwise leaves it untouched and
    returns False. Callers MUST already hold lock_for(key) (or a lock
    covering every key touched in the same critical section) -- this
    function does no locking of its own, it's the primitive the locked
    callers build on."""
    if amount < 0:
        raise ValueError("amount must be >= 0")
    if amount == 0:
        return True
    current = await get_int(redis_client, key)
    if current < amount:
        return False
    await redis_client.set(key, current - amount)
    return True


async def credit(redis_client, key: str, amount: int) -> None:
    """Add `amount` to the integer at `key`. Redis's own INCRBY is
    already atomic on its own, so unlike try_debit this doesn't strictly
    need the caller to hold a lock for correctness -- callers still
    typically hold one anyway, to keep a whole read-modify-write sequence
    (e.g. "credit here, debit there") consistent as a unit."""
    if amount < 0:
        raise ValueError("amount must be >= 0")
    if amount == 0:
        return
    await redis_client.incrby(key, amount)


def seconds_until_utc_midnight() -> int:
    now = datetime.datetime.now(datetime.timezone.utc)
    tomorrow = (now + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((tomorrow - now).total_seconds()))
