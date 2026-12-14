"""Jay's own server list, as Discord gave it at login.

The dashboard needs it to offer servers to add Idiot to. It's kept in
Redis too so a restart doesn't empty the list until the next login.
"""

import json
import logging

from redis.exceptions import RedisError

from idiot.dashboard.config import SESSION_SECONDS

log = logging.getLogger("claude-bot")

KEY = "dashboard:owner-guilds"

_guilds: list[dict] | None = None


async def save(redis, guilds: list[dict]) -> None:
    global _guilds
    _guilds = guilds
    try:
        await redis.set(KEY, json.dumps(guilds), ex=SESSION_SECONDS)
    except (RedisError, OSError) as exc:
        log.warning("Couldn't save your server list to Redis: %s", exc)


async def get(redis) -> list[dict] | None:
    global _guilds
    if _guilds is None:
        try:
            raw = await redis.get(KEY)
        except (RedisError, OSError):
            return None
        if raw is not None:
            _guilds = json.loads(raw)
    return _guilds
