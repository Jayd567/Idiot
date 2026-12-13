"""Hourly per-user spending limit on @mentions, measured in real API cost."""

import time

from idiot.config import (
    MENTION_SPAM_LOCKOUT_SECONDS,
    MENTION_SPAM_MAX,
    MENTION_SPAM_WINDOW_SECONDS,
    PRICE_CACHE_READ_PER_MTOK,
    PRICE_CACHE_WRITE_PER_MTOK,
    PRICE_INPUT_PER_MTOK,
    PRICE_OUTPUT_PER_MTOK,
)

# user_id -> [hour_bucket, dollars_spent_this_hour, already_told_them_this_hour]
# In-memory on purpose: a bot restart just gives everyone a fresh hour.
# beep boop does not compute teehee also ts stops people from fucking spamming this shit so my MONEY DOESNT GET FUCKING DRAINED FUCK YOU AMOGH
_mention_spend: dict[int, list] = {}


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


def mention_bucket(user_id: int) -> list:
    hour = int(time.time() // 3600)
    entry = _mention_spend.get(user_id)
    if entry is None or entry[0] != hour:
        entry = [hour, 0.0, False]
        _mention_spend[user_id] = entry
    return entry


def record_mention_spend(user_id: int, cost_usd: float) -> None:
    mention_bucket(user_id)[1] += cost_usd


# user_id -> timestamps of their recent @mentions (within the spam window)
# AMOGH MAKKAD IS THE REASON FOR THIS FUCKING FEATURE FUCK YOU AMOGH
_recent_mentions: dict[int, list[float]] = {}
# user_id -> time their spam lockout ends
_spam_lockout_until: dict[int, float] = {}


def check_spam(user_id: int, now: float | None = None) -> tuple[bool, bool]:
    """Record one @mention and say whether to ignore it.

    Returns (locked_out, just_locked). `just_locked` is True only for the
    mention that tripped the lockout, so the caller can explain once.
    """
    now = time.time() if now is None else now
    if _spam_lockout_until.get(user_id, 0) > now:
        return True, False

    window_start = now - MENTION_SPAM_WINDOW_SECONDS
    recent = [t for t in _recent_mentions.get(user_id, []) if t > window_start]
    recent.append(now)
    if len(recent) >= MENTION_SPAM_MAX:
        _spam_lockout_until[user_id] = now + MENTION_SPAM_LOCKOUT_SECONDS
        _recent_mentions.pop(user_id, None)
        return True, True
    _recent_mentions[user_id] = recent
    return False, False


def spam_lockout_minutes_left(user_id: int, now: float | None = None) -> int:
    now = time.time() if now is None else now
    return max(1, int((_spam_lockout_until.get(user_id, 0) - now) // 60))
