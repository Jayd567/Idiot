"""Numbered cases, one count per server: #1, #2, #3...

Each case points at the stored decision record (see engine._save_decision),
and every member has a list of their own cases from the last 30 days.
"""

import time

KEEP_SECONDS = 30 * 86400


def next_key(guild_id: int) -> str:
    return f"moderation:case-next:{guild_id}"


def case_key(guild_id: int, number: int) -> str:
    return f"moderation:case:{guild_id}:{number}"


def user_key(guild_id: int, user_id: int) -> str:
    return f"moderation:user-cases:{guild_id}:{user_id}"


def _text(value) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


async def open_case(redis, guild_id: int, user_id: int | None, decision_id: str, now: float | None = None) -> int:
    now = time.time() if now is None else now
    number = int(await redis.incr(next_key(guild_id)))
    await redis.set(case_key(guild_id, number), decision_id, ex=KEEP_SECONDS)
    if user_id is not None:
        key = user_key(guild_id, user_id)
        await redis.zadd(key, {str(number): now})
        await redis.zremrangebyscore(key, "-inf", now - KEEP_SECONDS)
        await redis.expire(key, KEEP_SECONDS)
    return number


async def decision_id(redis, guild_id: int, number: int) -> str | None:
    raw = await redis.get(case_key(guild_id, number))
    return _text(raw) if raw is not None else None


async def user_cases(redis, guild_id: int, user_id: int, since: float) -> list[int]:
    """Case numbers since then, oldest first."""
    raw = await redis.zrangebyscore(user_key(guild_id, user_id), since, "+inf")
    return [int(_text(number)) for number in raw]
