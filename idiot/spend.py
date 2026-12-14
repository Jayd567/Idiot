"""What Claude calls cost, by hour and source and by server per day, and the spend caps.

Calls run on worker threads and must never wait on Redis, so costs are added
up in memory and written out every few seconds by flush_forever(). The caps
read what Redis held at the last flush plus what hasn't been written yet.
"""

import asyncio
import datetime
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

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
# (local day, server id) -> dollars not yet written to Redis. DMs have no server.
_server_pending: dict[tuple[str, int], float] = {}
# Written to Redis but not yet read back by refresh_totals(), so the caps still count them.
_flushed: dict[tuple[int, str], float] = {}
_server_flushed: dict[tuple[str, int], float] = {}
_lock = threading.Lock()


class CapReached(Exception):
    def __init__(self, period: str):
        super().__init__(f"{period} spend cap reached")
        self.period = period


@dataclass
class Totals:
    """What Redis held at the last refresh."""
    day: str | None = None
    servers: dict[int, float] = field(default_factory=dict)
    week_start: float | None = None
    week: float = 0.0


_totals = Totals()
# Caps already notified about: ("week", week start) or ("day", day, server id).
_notified: set[tuple] = set()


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


def record(source: str, cost_usd: float, now: float | None = None, guild_id: int | None = None) -> None:
    if source not in SOURCES:
        raise ValueError(f"unknown spend source {source!r}")
    now = time.time() if now is None else now
    key = (int(now // 3600), source)
    with _lock:
        _pending[key] = _pending.get(key, 0.0) + cost_usd
        if guild_id is not None:
            server_key = (_local_day(now), guild_id)
            _server_pending[server_key] = _server_pending.get(server_key, 0.0) + cost_usd


def _local_day(timestamp: float) -> str:
    return datetime.date.fromtimestamp(timestamp).isoformat()


def _sort_out(batch: dict, done: set, pending: dict, flushed: dict) -> None:
    for key, cost in batch.items():
        target = flushed if key in done else pending
        target[key] = target.get(key, 0.0) + cost


async def flush(redis) -> None:
    with _lock:
        batch, server_batch = dict(_pending), dict(_server_pending)
        _pending.clear()
        _server_pending.clear()

    done, server_done = set(), set()
    try:
        for (hour, source), cost in batch.items():
            hour_key = f"spend:hour:{hour}"
            day_key = f"spend:day:{_local_day(hour * 3600)}"
            await redis.hincrbyfloat(hour_key, source, cost)
            await redis.hincrbyfloat(day_key, source, cost)
            await redis.expire(hour_key, KEEP_SECONDS)
            await redis.expire(day_key, KEEP_SECONDS)
            done.add((hour, source))
        for (day, guild_id), cost in server_batch.items():
            server_key = f"spend:server-day:{day}"
            await redis.hincrbyfloat(server_key, str(guild_id), cost)
            await redis.expire(server_key, KEEP_SECONDS)
            server_done.add((day, guild_id))
    finally:
        with _lock:
            _sort_out(batch, done, _pending, _flushed)
            _sort_out(server_batch, server_done, _server_pending, _server_flushed)


async def flush_forever(redis, guild_name: Callable[[int], str]) -> None:
    last_error_log = 0.0
    while True:
        try:
            await flush(redis)
            await refresh_totals(redis, time.time())
            await check_daily_limit(redis, time.time())
        except (RedisError, OSError) as exc:
            if time.monotonic() - last_error_log >= ERROR_LOG_EVERY_SECONDS:
                last_error_log = time.monotonic()
                log.warning("Couldn't save spend to Redis, keeping it in memory (%s)", exc)
        check_caps(time.time(), guild_name)
        await asyncio.sleep(FLUSH_SECONDS)


def week_start(now: float) -> float:
    """Monday 00:00, local time."""
    today = datetime.date.fromtimestamp(now)
    monday = today - datetime.timedelta(days=today.weekday())
    return datetime.datetime.combine(monday, datetime.time()).timestamp()


async def refresh_totals(redis, now: float) -> None:
    global _totals
    today = datetime.date.fromtimestamp(now)
    monday = datetime.date.fromtimestamp(week_start(now))
    week_days = [(monday + datetime.timedelta(days=i)).isoformat() for i in range((today - monday).days + 1)]
    servers = await redis.hgetall(f"spend:server-day:{today.isoformat()}")
    days = await asyncio.gather(*(_read(redis, f"spend:day:{day}") for day in week_days))
    with _lock:
        _flushed.clear()
        _server_flushed.clear()
    _totals = Totals(
        day=today.isoformat(),
        servers={int(_text(guild_id)): float(cost) for guild_id, cost in servers.items()},
        week_start=week_start(now),
        week=sum(sum(totals.values()) for totals in days),
    )


def server_spend_today(now: float) -> dict[int, float]:
    today = _local_day(now)
    spent = dict(_totals.servers) if _totals.day == today else {}
    with _lock:
        for (day, guild_id), cost in [*_server_pending.items(), *_server_flushed.items()]:
            if day == today:
                spent[guild_id] = spent.get(guild_id, 0.0) + cost
    return spent


def spent_today(guild_id: int, now: float) -> float:
    return server_spend_today(now).get(guild_id, 0.0)


def spent_this_week(now: float) -> float:
    start = week_start(now)
    saved = _totals.week if _totals.week_start == start else 0.0
    with _lock:
        flushed = sum(cost for (hour, _), cost in _flushed.items() if hour >= int(start // 3600))
    return saved + flushed + pending_since(start)


def cap_reached(guild_id: int | None, now: float) -> str | None:
    """"week", "day" or None. DMs have no daily cap."""
    weekly = settings.get("weekly_cap_usd")
    if weekly and spent_this_week(now) >= weekly:
        return "week"
    daily = settings.get("daily_server_cap_usd")
    if daily and guild_id is not None and spent_today(guild_id, now) >= daily:
        return "day"
    return None


def _first_time(key: tuple) -> bool:
    if key in _notified:
        return False
    _notified.add(key)
    return True


def check_caps(now: float, guild_name: Callable[[int], str]) -> None:
    weekly = settings.get("weekly_cap_usd")
    if weekly and spent_this_week(now) >= weekly and _first_time(("week", week_start(now))):
        notify.send("spend_cap", f"Idiot hit the ${weekly:.2f} weekly cap, so he's quiet everywhere until Monday")
    daily = settings.get("daily_server_cap_usd")
    if not daily:
        return
    today = _local_day(now)
    for guild_id, spent in server_spend_today(now).items():
        if spent >= daily and _first_time(("day", today, guild_id)):
            notify.send(
                "spend_cap",
                f"Idiot hit the ${daily:.2f} daily cap in {guild_name(guild_id)}, so he's quiet there until midnight",
            )


def pending_since(start: float) -> float:
    """Dollars not yet in Redis, from the hour containing `start` onwards."""
    first_hour = int(start // 3600)
    with _lock:
        return sum(cost for (hour, _), cost in _pending.items() if hour >= first_hour)


def _empty() -> dict:
    return dict.fromkeys(SOURCES, 0.0)


def _text(raw) -> str:
    return raw.decode() if isinstance(raw, bytes) else raw


async def _read(redis, key: str) -> dict:
    totals = _empty()
    for raw_source, raw_cost in (await redis.hgetall(key)).items():
        source = _text(raw_source)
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
