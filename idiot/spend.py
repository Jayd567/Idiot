"""What Claude calls cost, by hour and source, for the dashboard's graphs.

Calls run on worker threads and must never wait on Redis, so costs are added
up in memory and written out every few seconds by flush_forever().
"""

import asyncio
import datetime
import logging
import threading
import time

from redis.exceptions import RedisError

from idiot import notify, settings
from idiot.config import (
    PRICE_CACHE_READ_PER_MTOK,
    PRICE_CACHE_WRITE_PER_MTOK,
    PRICE_INPUT_PER_MTOK,
    PRICE_OUTPUT_PER_MTOK,
)

log = logging.getLogger("claude-bot")

SOURCES = ("mention", "reaction", "voice")
KEEP_SECONDS = 35 * 86400
FLUSH_SECONDS = 10
ERROR_LOG_EVERY_SECONDS = 300

# (epoch hour, source) -> dollars not yet written to Redis
_pending: dict[tuple[int, str], float] = {}
_lock = threading.Lock()


def usage_cost_usd(usage) -> float:
    """Dollar cost of one Messages API response, from its `usage` block."""
    if usage is None:
        return 0.0
    tokens = lambda name: getattr(usage, name, 0) or 0
    return (
        tokens("input_tokens") * PRICE_INPUT_PER_MTOK
        + tokens("output_tokens") * PRICE_OUTPUT_PER_MTOK
        + tokens("cache_creation_input_tokens") * PRICE_CACHE_WRITE_PER_MTOK
        + tokens("cache_read_input_tokens") * PRICE_CACHE_READ_PER_MTOK
    ) / 1_000_000


def record(source: str, cost_usd: float, now: float | None = None) -> None:
    if source not in SOURCES:
        raise ValueError(f"unknown spend source {source!r}")
    key = (int((time.time() if now is None else now) // 3600), source)
    with _lock:
        _pending[key] = _pending.get(key, 0.0) + cost_usd


def _local_day(timestamp: float) -> str:
    return datetime.date.fromtimestamp(timestamp).isoformat()


async def flush(redis) -> None:
    with _lock:
        batch = dict(_pending)
        _pending.clear()

    done = set()
    try:
        for (hour, source), cost in batch.items():
            hour_key = f"spend:hour:{hour}"
            day_key = f"spend:day:{_local_day(hour * 3600)}"
            await redis.hincrbyfloat(hour_key, source, cost)
            await redis.hincrbyfloat(day_key, source, cost)
            await redis.expire(hour_key, KEEP_SECONDS)
            await redis.expire(day_key, KEEP_SECONDS)
            done.add((hour, source))
    finally:
        with _lock:
            for key, cost in batch.items():
                if key not in done:
                    _pending[key] = _pending.get(key, 0.0) + cost


async def flush_forever(redis) -> None:
    last_error_log = 0.0
    while True:
        await asyncio.sleep(FLUSH_SECONDS)
        try:
            await flush(redis)
            await check_daily_limit(redis, time.time())
        except (RedisError, OSError) as exc:
            if time.monotonic() - last_error_log >= ERROR_LOG_EVERY_SECONDS:
                last_error_log = time.monotonic()
                log.warning("Couldn't save spend to Redis, keeping it in memory (%s)", exc)


def pending_since(start: float) -> float:
    """Dollars not yet in Redis, from the hour containing `start` onwards."""
    first_hour = int(start // 3600)
    with _lock:
        return sum(cost for (hour, _), cost in _pending.items() if hour >= first_hour)


def _empty() -> dict:
    return dict.fromkeys(SOURCES, 0.0)


async def _read(redis, key: str) -> dict:
    totals = _empty()
    for raw_source, raw_cost in (await redis.hgetall(key)).items():
        source = raw_source.decode() if isinstance(raw_source, bytes) else raw_source
        if source in totals:
            totals[source] = float(raw_cost)
    return totals


async def hourly_totals(redis, now: float, hours: int = 24) -> list[dict]:
    current = int(now // 3600)
    hour_list = range(current - hours + 1, current + 1)
    read = await asyncio.gather(*(_read(redis, f"spend:hour:{hour}") for hour in hour_list))
    result = [{"start": hour * 3600, **totals} for hour, totals in zip(hour_list, read)]

    with _lock:
        pending = dict(_pending)
    by_hour = {entry["start"] // 3600: entry for entry in result}
    for (hour, source), cost in pending.items():
        if hour in by_hour:
            by_hour[hour][source] += cost
    return result


async def check_daily_limit(redis, now: float) -> None:
    limit = settings.get("notify_daily_spend_usd")
    if not limit:
        return
    today = (await daily_totals(redis, now, days=1))[0]
    total = sum(today[source] for source in SOURCES)
    if total <= limit:
        return
    # In Redis rather than memory, so a restart doesn't send it again.
    key = f"dashboard:notified:daily-spend:{today['day']}"
    if await redis.setnx(key, "1"):
        await redis.expire(key, 2 * 86400)
        notify.send("daily_spend", f"Claude spend today is ${total:.2f}, over the ${limit:.2f} limit")


async def daily_totals(redis, now: float, days: int = 30) -> list[dict]:
    today = datetime.date.fromtimestamp(now)
    day_list = [(today - datetime.timedelta(days=offset)).isoformat() for offset in range(days - 1, -1, -1)]
    read = await asyncio.gather(*(_read(redis, f"spend:day:{day}") for day in day_list))
    result = [{"day": day, **totals} for day, totals in zip(day_list, read)]

    with _lock:
        pending = dict(_pending)
    by_day = {entry["day"]: entry for entry in result}
    for (hour, source), cost in pending.items():
        day = _local_day(hour * 3600)
        if day in by_day:
            by_day[day][source] += cost
    return result
