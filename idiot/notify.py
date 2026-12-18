"""Notifications for the dashboard's bell, and DMs to its owner.

send() can be called from anywhere, including worker threads and logging
handlers: it only queues the event for run(), which stores it in Redis and
DMs the owner if that event's switch is on.
"""

import asyncio
import json
import logging
import time
import uuid

import discord
from redis.exceptions import RedisError

from idiot import settings
from idiot.dashboard import config

log = logging.getLogger("claude-bot")

EVENTS = {
    "spam_lockout": "Spam lockout",
    "over_budget": "Over the hourly budget",
    "daily_spend": "Daily spend over the limit",
    "spend_cap": "Spend cap reached",
    "raid": "Raid alert",
    "quarantine": "Quarantine",
    "log_error": "Error in the log",
}
KEY = "dashboard:notifications"
READ_KEY = "dashboard:notifications:read_at"
KEPT = 200
DM_GAP_SECONDS = 60
# Sent at most once per server per day and once per week already.
NO_DM_GAP = {"spend_cap"}
ERROR_GAP_SECONDS = 300
WARN_EVERY_SECONDS = 300

_loop: asyncio.AbstractEventLoop | None = None
_queue: asyncio.Queue | None = None


def send(kind: str, text: str) -> None:
    loop = _loop
    if loop is None or loop.is_closed():
        return
    item = {"id": uuid.uuid4().hex[:12], "kind": kind, "text": text, "at": time.time()}
    loop.call_soon_threadsafe(_queue.put_nowait, item)


class _ErrorHook(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.last_sent = float("-inf")

    def emit(self, record: logging.LogRecord) -> None:
        if time.monotonic() - self.last_sent < ERROR_GAP_SECONDS:
            return
        self.last_sent = time.monotonic()
        first_line = record.getMessage().split("\n", 1)[0]
        send("log_error", f"{record.name}: {first_line}"[:300])


class _Warnings:
    """One warning per kind of trouble every few minutes. Never at ERROR,
    since errors in the log turn into notifications themselves."""

    def __init__(self):
        self.last = {}

    def warn(self, what: str, exc: Exception) -> None:
        if time.monotonic() - self.last.get(what, float("-inf")) >= WARN_EVERY_SECONDS:
            self.last[what] = time.monotonic()
            log.warning("Notifications: %s (%s)", what, exc)


async def _dm_owner(client, text: str) -> None:
    user = client.get_user(config.OWNER_ID) or await client.fetch_user(config.OWNER_ID)
    await user.send(text)


async def run(client, redis) -> None:
    global _loop, _queue
    _queue = asyncio.Queue()
    _loop = asyncio.get_running_loop()
    hook = _ErrorHook()
    logging.getLogger().addHandler(hook)
    last_dm: dict[str, float] = {}
    warnings = _Warnings()
    try:
        while True:
            item = await _queue.get()
            try:
                await redis.lpush(KEY, json.dumps(item))
                await redis.ltrim(KEY, 0, KEPT - 1)
            except (RedisError, OSError) as exc:
                warnings.warn("couldn't save to Redis", exc)

            kind = item["kind"]
            if config.OWNER_ID is None or not settings.get(f"notify_dm_{kind}"):
                continue
            if kind not in NO_DM_GAP and time.monotonic() - last_dm.get(kind, float("-inf")) < DM_GAP_SECONDS:
                continue
            last_dm[kind] = time.monotonic()
            try:
                await _dm_owner(client, item["text"])
            except discord.HTTPException as exc:
                warnings.warn("couldn't DM the owner, are DMs from server members allowed?", exc)
            except (OSError, asyncio.TimeoutError) as exc:
                warnings.warn("couldn't reach Discord to DM the owner", exc)
    finally:
        logging.getLogger().removeHandler(hook)
        _loop = None


async def recent(redis, limit: int = 50) -> list[dict]:
    return (json.loads(raw) for raw in await redis.lrange(KEY, 0, limit - 1))


async def unread_count(redis) -> int:
    read_at = float(await redis.get(READ_KEY) or 0)
    return sum(1 for item in await recent(redis, KEPT) if item["at"] > read_at)


async def mark_read(redis, now: float) -> None:
    await redis.set(READ_KEY, str(now))
