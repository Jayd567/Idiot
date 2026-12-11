"""Hourly per-user spending limit on @mentions, measured in real API cost."""

import time

from idiot.config import (
    PRICE_CACHE_READ_PER_MTOK,
    PRICE_CACHE_WRITE_PER_MTOK,
    PRICE_INPUT_PER_MTOK,
    PRICE_OUTPUT_PER_MTOK,
)

# user_id -> [hour_bucket, dollars_spent_this_hour, already_told_them_this_hour]
# In-memory on purpose: a bot restart just gives everyone a fresh hour.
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
