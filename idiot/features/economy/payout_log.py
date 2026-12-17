"""A running log of what /work and factory crate sales pay out, network-wide,
in hourly buckets. Other packages read it to see when lots of earned money is
flooding in (house prices do, see housing/market.py)."""
HOUR = 3_600
KEEP_HOURS = 8 * 24


def _bucket_key(hour: int) -> str:
    return f"economy:payouts:{hour}"


async def record(redis_client, amount: int, now: float) -> None:
    if amount <= 0:
        return
    key = _bucket_key(int(now // HOUR))
    await redis_client.incrby(key, amount)
    await redis_client.expire(key, KEEP_HOURS * HOUR)


async def totals(redis_client, now: float) -> tuple[int, int]:
    """(paid out in the last 24 hours, paid out in the 7 days before that)."""
    hour = int(now // HOUR)
    keys = [_bucket_key(hour - back) for back in range(KEEP_HOURS)]
    values = [int(v or 0) for v in await redis_client.mget(keys)]
    return sum(values[:24]), sum(values[24:])
