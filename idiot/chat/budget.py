"""Hourly per-user spending limit on @mentions, measured in real API cost."""

import time

from idiot import settings

# user_id -> [hour_bucket, dollars_spent_this_hour, already_told_them_this_hour]
# In-memory on purpose: a bot restart just gives everyone a fresh hour.
# beep boop does not compute teehee also ts stops people from fucking spamming this shit so my MONEY DOESNT GET FUCKING DRAINED FUCK YOU AMOGH
_mention_spend: dict[int, list] = {}


def mention_bucket(user_id: int) -> list:
    hour = int(time.time() // 3600)
    entry = _mention_spend.get(user_id)
    if entry is None or entry[0] != hour:
        entry = [hour, 0.0, False]
        _mention_spend[user_id] = entry
    return entry


def record_mention_spend(user_id: int, cost_usd: float) -> None:
    mention_bucket(user_id)[1] += cost_usd


def mention_spend_this_hour(now: float | None = None) -> dict[int, float]:
    hour = int((time.time() if now is None else now) // 3600)
    return {user_id: entry[1] for user_id, entry in _mention_spend.items() if entry[0] == hour}


def reset_mention_spend(user_id: int) -> None:
    _mention_spend.pop(user_id, None)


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

    window_start = now - settings.get("mention_spam_window_seconds")
    recent = [t for t in _recent_mentions.get(user_id, []) if t > window_start]
    recent.append(now)
    if len(recent) >= settings.get("mention_spam_max"):
        _spam_lockout_until[user_id] = now + settings.get("mention_spam_lockout_seconds")
        _recent_mentions.pop(user_id, None)
        return True, True
    _recent_mentions[user_id] = recent
    return False, False


def active_lockouts(now: float | None = None) -> dict[int, int]:
    now = time.time() if now is None else now
    for user_id in [u for u, until in _spam_lockout_until.items() if until <= now]:
        del _spam_lockout_until[user_id]
    return {user_id: int(until - now) for user_id, until in _spam_lockout_until.items()}


def unlock(user_id: int) -> None:
    _spam_lockout_until.pop(user_id, None)
    _recent_mentions.pop(user_id, None)


def spam_lockout_minutes_left(user_id: int, now: float | None = None) -> int:
    now = time.time() if now is None else now
    return max(1, int((_spam_lockout_until.get(user_id, 0) - now) // 60))
