"""The punishment ladder for deleted messages.

1st offense in 24 hours: the message is deleted and the author gets a warning DM.
2nd: a 10 minute timeout.
3rd, or a rowdiness score over the server's limit: a 24 hour timeout and a mod alert.
"""

import time
from dataclasses import dataclass

WINDOW_SECONDS = 24 * 3600


@dataclass(frozen=True)
class Step:
    offense: int
    timeout_seconds: int
    alert_mods: bool

    @property
    def label(self) -> str:
        seconds = self.timeout_seconds
        if not seconds:
            return "warned"
        for size, unit in ((3600, "hour"), (60, "minute"), (1, "second")):
            if seconds >= size:
                count = seconds // size
                return f"timed out for {count} {unit}{'' if count == 1 else 's'}"


def pick(offenses: int, rowdy_score: float, rowdy_limit: int) -> Step:
    """offenses counts this one too."""
    if offenses >= 3 or (rowdy_limit and rowdy_score >= rowdy_limit):
        return Step(offenses, 24 * 3600, True)
    if offenses == 2:
        return Step(offenses, 10 * 60, False)
    return Step(offenses, 0, False)


def warning(step: Step, guild_name: str, reason: str) -> str:
    text = f"Your message in {guild_name} was removed: {reason}."
    if step.timeout_seconds:
        return f"{text} You've been {step.label}."
    return f"{text} Another one in the next 24 hours gets you a 10 minute timeout."


def offenses_key(guild_id: int, user_id: int) -> str:
    return f"moderation:offenses:{guild_id}:{user_id}"


async def record_offense(redis, guild_id: int, user_id: int, case: str, now: float | None = None) -> int:
    """Returns how many offenses this member has in the last 24 hours, this one included."""
    now = time.time() if now is None else now
    key = offenses_key(guild_id, user_id)
    await redis.zadd(key, {case: now})
    await redis.zremrangebyscore(key, "-inf", now - WINDOW_SECONDS)
    await redis.expire(key, WINDOW_SECONDS)
    return int(await redis.zcard(key))
