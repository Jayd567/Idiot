"""Per-server daily tallies of moderation actions, kept for the dashboard's
graphs and its ranking of the rowdiest members.

One Redis hash per server per local day, with fields:
  a:{action}            cases of that action
  c:{category}          cases in that category
  u:{user}:{action}     that member's cases of that action
  u:{user}:lockout      times that member hit the spam lockout
  u:{user}:score        sum of confidence x action weight
"""

import asyncio
import datetime
import logging
import time

from redis.exceptions import RedisError

from idiot.redis_client import quick_redis

log = logging.getLogger("claude-bot")

DAYS = 30
KEEP_SECONDS = 35 * 86400
ACTION_WEIGHTS = {"flag": 1, "delete": 2, "quarantine": 3}
USER_FIELDS = (*ACTION_WEIGHTS, "lockout")
WARN_EVERY_SECONDS = 300

_client = None
_pending: set[asyncio.Task] = set()
_warned_at = float("-inf")


def client():
    global _client
    if _client is None:
        _client = quick_redis()
    return _client


def day_key(guild_id: int, day: str) -> str:
    return f"dashboard:rowdy:{guild_id}:{day}"


def names_key(guild_id: int) -> str:
    return f"dashboard:rowdy-names:{guild_id}"


def _today_key(guild_id: int, now: float) -> str:
    return day_key(guild_id, datetime.date.fromtimestamp(now).isoformat())


def _day_list(now: float, days: int) -> list[str]:
    today = datetime.date.fromtimestamp(now)
    return ((today - datetime.timedelta(days=offset)).isoformat() for offset in range(days - 1, -1, -1))


async def record_case(redis, guild_id: int, user_id: int, action: str, confidence: float, category: str, now: float) -> None:
    if action not in ACTION_WEIGHTS:
        return
    key = _today_key(guild_id, now)
    category = category.strip().lower()[:40] or "unknown"
    await redis.hincrby(key, f"a:{action}", 1)
    await redis.hincrby(key, f"c:{category}", 1)
    await redis.hincrby(key, f"u:{user_id}:{action}", 1)
    await redis.hincrbyfloat(key, f"u:{user_id}:score", confidence * ACTION_WEIGHTS[action])
    await redis.expire(key, KEEP_SECONDS)


async def record_lockout(redis, guild_id: int, user_id: int, now: float) -> None:
    key = _today_key(guild_id, now)
    await redis.hincrby(key, f"u:{user_id}:lockout", 1)
    await redis.expire(key, KEEP_SECONDS)


async def remember_name(redis, guild_id: int, user_id: int, name: str) -> None:
    """The bot doesn't get the member list, so the dashboard can't look most names up later."""
    key = names_key(guild_id)
    await redis.hset(key, mapping={str(user_id): name})
    await redis.expire(key, KEEP_SECONDS)


async def names(redis, guild_id: int) -> dict[int, str]:
    raw = await redis.hgetall(names_key(guild_id))
    return {int(_decode(user)): _decode(name) for user, name in raw.items()}


def record_soon(coro) -> None:
    """Runs a write in the background, so a slow or missing Redis never holds up a reply."""
    task = asyncio.ensure_future(coro)
    _pending.add(task)
    task.add_done_callback(_finished)


def _finished(task: asyncio.Task) -> None:
    global _warned_at
    _pending.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is None:
        return
    if not isinstance(exc, (RedisError, OSError)):
        log.error("Couldn't record rowdiness", exc_info=exc)
    elif time.monotonic() - _warned_at >= WARN_EVERY_SECONDS:
        _warned_at = time.monotonic()
        log.warning("Couldn't record rowdiness, Redis is unreachable: %s", exc)


def _decode(value) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


async def read_days(redis, guild_id: int, now: float, days: int = DAYS) -> list[tuple[str, dict[str, float]]]:
    """Oldest first."""
    day_list = _day_list(now, days)
    hashes = await asyncio.gather(*(redis.hgetall(day_key(guild_id, day)) for day in day_list))
    return (
        (day, {_decode(field): float(_decode(value)) for field, value in fields.items()})
        for day, fields in zip(day_list, hashes)
    )


async def user_score(redis, guild_id: int, user_id: int, now: float) -> float:
    """One member's score over the last 30 days, as on the Rowdiness page."""
    days = await read_days(redis, guild_id, now)
    return sum(fields.get(f"u:{user_id}:score", 0.0) for _, fields in days)


def daily_actions(days_data) -> list[dict]:
    return (
        {"day": day, **{action: int(fields.get(f"a:{action}", 0)) for action in ACTION_WEIGHTS}}
        for day, fields in days_data
    )


def category_totals(days_data) -> list[dict]:
    totals: dict[str, int] = {}
    for _, fields in days_data:
        for field, value in fields.items():
            if field.startswith("c:"):
                totals[field[2:]] = totals.get(field[2:], 0) + int(value)
    ordered = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
    return [{"category": category, "count": count} for category, count in ordered]


def ranking(days_data) -> list[dict]:
    users: dict[int, dict] = {}
    for _, fields in days_data:
        for field, value in fields.items():
            if not field.startswith("u:"):
                continue
            _, user, kind = field.split(":", 2)
            entry = users.setdefault(int(user), {"user_id": int(user), "score": 0.0, **dict.fromkeys(USER_FIELDS, 0)})
            if kind == "score":
                entry["score"] += value
            elif kind in USER_FIELDS:
                entry[kind] += int(value)
    return sorted(users.values(), key=lambda entry: (-entry["score"], -entry["lockout"], entry["user_id"]))


async def forget_user(redis, guild_id: int, user_id: int, now: float) -> None:
    """Clears one member's fields. The server's totals keep their cases."""
    fields = (f"u:{user_id}:{kind}" for kind in (*USER_FIELDS, "score"))
    await asyncio.gather(*(
        redis.hdel(day_key(guild_id, day), *fields)
        for day in _day_list(now, KEEP_SECONDS // 86400)
    ))
