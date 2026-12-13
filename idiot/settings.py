"""Rate-limit settings the dashboard can change while the bot runs.

Defaults come from idiot/config.py. Saved values live in Redis and in memory,
so the bot reads them without waiting on anything.
"""

import asyncio
import json
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass

from redis.exceptions import RedisError

from idiot import config

log = logging.getLogger("claude-bot")

KEY = "dashboard:settings:global"
RETRY_SECONDS = 30


class SettingsError(Exception):
    def __init__(self, errors: dict[str, str]):
        super().__init__(errors)
        self.errors = errors


@dataclass(frozen=True)
class Field:
    default: object
    parse: Callable[[object], object]


def _money(value) -> float:
    if isinstance(value, bool):
        raise ValueError("must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError("must be a number") from None
    if math.isnan(number) or not 0 <= number <= 10:
        raise ValueError("must be between 0 and 10")
    return number


def _whole(low: int, high: int) -> Callable[[object], int]:
    def parse(value) -> int:
        if isinstance(value, bool) or not str(value).strip().isdigit():
            raise ValueError("must be a whole number")
        number = int(str(value).strip())
        if not low <= number <= high:
            raise ValueError(f"must be between {low} and {high}")
        return number
    return parse


def _user_ids(value) -> list[int]:
    if not isinstance(value, list):
        raise ValueError("must be a list of user IDs")
    if not all(not isinstance(v, bool) and str(v).strip().isdigit() for v in value):
        raise ValueError("user IDs are numbers only")
    return [int(str(v).strip()) for v in value]


FIELDS = {
    "mention_hourly_budget_usd": Field(config.MENTION_HOURLY_BUDGET_USD, _money),
    "mention_budget_exempt_user_ids": Field(sorted(config.MENTION_BUDGET_EXEMPT_USER_IDS), _user_ids),
    "mention_spam_max": Field(config.MENTION_SPAM_MAX, _whole(2, 100)),
    "mention_spam_window_seconds": Field(config.MENTION_SPAM_WINDOW_SECONDS, _whole(10, 3600)),
    "mention_spam_lockout_seconds": Field(config.MENTION_SPAM_LOCKOUT_SECONDS, _whole(60, 86400)),
}

# Only values that were saved; anything missing falls back to its default.
_values: dict[str, object] = {}


def get(name: str):
    return _values.get(name, FIELDS[name].default)


def current() -> dict:
    return {name: get(name) for name in FIELDS}


def validate(values: dict) -> tuple[dict, dict]:
    clean, errors = {}, {}
    for name, value in values.items():
        if name not in FIELDS:
            errors[name] = "unknown setting"
            continue
        try:
            clean[name] = FIELDS[name].parse(value)
        except ValueError as exc:
            errors[name] = str(exc)
    return ({} if errors else clean), errors


async def save(redis, values: dict) -> dict:
    clean, errors = validate(values)
    if errors:
        raise SettingsError(errors)
    await redis.hset(KEY, mapping={name: json.dumps(value) for name, value in clean.items()})
    _values.update(clean)
    return current()


async def load(redis) -> None:
    for raw_name, raw_value in (await redis.hgetall(KEY)).items():
        name = raw_name.decode() if isinstance(raw_name, bytes) else raw_name
        if name not in FIELDS:
            continue
        try:
            _values[name] = FIELDS[name].parse(json.loads(raw_value))
        except ValueError:
            log.warning("Ignoring saved setting %s=%r, it isn't valid", name, raw_value)


async def load_forever(redis) -> None:
    while True:
        try:
            await load(redis)
            return
        except (RedisError, OSError) as exc:
            log.warning("Couldn't load dashboard settings, using defaults for now (%s)", exc)
            await asyncio.sleep(RETRY_SECONDS)
