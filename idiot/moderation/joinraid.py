"""Spotting raids from who joins, before any of them says anything.

A raid is lots of joins in a few seconds where the accounts look farmed:
made within a few days of each other, or mostly brand new with default
avatars and names like Alex_218940128. Real people joining from a shared
link have accounts made years apart, so they don't trip it.
"""

import json
import re
import time
import uuid
from collections import deque
from dataclasses import dataclass, field

DISCORD_EPOCH_MS = 1420070400000
NEW_ACCOUNT_DAYS = 7
CLUSTER_SECONDS = 3 * 86400  # accounts made this close together look farmed
SUSPICIOUS_SHARE = 0.7
ACTIVE_SECONDS = 300  # a raid stays on this long after its last raider
PATTERN_NAME = re.compile(r"[a-z]+[_.\-]?\d{4,}", re.IGNORECASE)

BATCHES_KEPT = 20
BATCH_KEEP_SECONDS = 30 * 86400


def created_at(user_id: int) -> float:
    """Unix time the account was made, read straight from its ID."""
    return ((user_id >> 22) + DISCORD_EPOCH_MS) / 1000


@dataclass(frozen=True)
class Join:
    user_id: int
    name: str
    default_avatar: bool
    joined_at: float

    @property
    def created(self) -> float:
        return created_at(self.user_id)

    def signs(self, now: float) -> int:
        return sum((
            self.default_avatar,
            bool(PATTERN_NAME.fullmatch(self.name)),
            now - self.created < NEW_ACCOUNT_DAYS * 86400,
        ))

    def suspicious(self, now: float) -> bool:
        return self.signs(now) >= 2


def largest_cluster(joins: list[Join]) -> list[Join]:
    """The biggest group of accounts all made within CLUSTER_SECONDS of each other."""
    ordered = sorted(joins, key=lambda j: j.created)
    best: list[Join] = []
    start = 0
    for end, join in enumerate(ordered):
        while join.created - ordered[start].created > CLUSTER_SECONDS:
            start += 1
        if end - start + 1 > len(best):
            best = ordered[start:end + 1]
    return best


def find_raiders(joins: list[Join], count: int, now: float) -> list[Join]:
    """Who to treat as raiders among these recent joins, or [] if it isn't a raid."""
    if len(joins) < count:
        return []
    cluster = largest_cluster(joins)
    flagged = [j for j in joins if j.suspicious(now)]
    if len(cluster) >= count:
        ids = {j.user_id for j in cluster} | {j.user_id for j in flagged}
        return (j for j in joins if j.user_id in ids)
    if len(flagged) >= max(3, len(joins) * SUSPICIOUS_SHARE):
        return flagged
    return []


@dataclass
class _Guild:
    joins: deque = field(default_factory=lambda: deque(maxlen=500))
    active_until: float = 0.0
    raiders: set[int] = field(default_factory=set)
    cluster: tuple[float, float] | None = None  # account creation range of the raid


@dataclass(frozen=True)
class Outcome:
    started: bool
    raiders: list[Join]


class Tracker:
    def __init__(self):
        self._guilds: dict[int, _Guild] = {}

    def add(self, guild_id: int, join: Join, count: int, seconds: float) -> Outcome:
        now = join.joined_at
        guild = self._guilds.setdefault(guild_id, _Guild())
        guild.joins.append(join)
        while guild.joins and guild.joins[0].joined_at < now - seconds:
            guild.joins.popleft()

        if now < guild.active_until:
            low, high = guild.cluster or (0, -1)
            if join.suspicious(now) or low - CLUSTER_SECONDS <= join.created <= high + CLUSTER_SECONDS:
                guild.raiders.add(join.user_id)
                guild.active_until = now + ACTIVE_SECONDS
                return Outcome(False, [join])
            return Outcome(False, [])

        raiders = find_raiders(list(guild.joins), count, now)
        if not raiders:
            return Outcome(False, [])
        guild.active_until = now + ACTIVE_SECONDS
        guild.raiders = {j.user_id for j in raiders}
        created = [j.created for j in raiders]
        guild.cluster = (min(created), max(created))
        guild.joins.clear()
        return Outcome(True, raiders)

    def is_raider(self, guild_id: int, user_id: int, now: float | None = None) -> bool:
        guild = self._guilds.get(guild_id)
        now = time.time() if now is None else now
        return guild is not None and now < guild.active_until and user_id in guild.raiders

    def active(self, guild_id: int, now: float | None = None) -> bool:
        guild = self._guilds.get(guild_id)
        return guild is not None and (time.time() if now is None else now) < guild.active_until


tracker = Tracker()


# Banned batches, kept so a mod can unban anyone who was caught by mistake.

def batches_key(guild_id: int) -> str:
    return f"moderation:raid-batches:{guild_id}"


def _decode(raw) -> dict:
    return json.loads(raw.decode() if isinstance(raw, bytes) else raw)


async def save_batch(redis, guild_id: int, users: list[tuple[int, str]], now: float | None = None) -> str:
    batch = {
        "id": uuid.uuid4().hex[:12],
        "at": time.time() if now is None else now,
        "users": [{"id": str(user_id), "name": name} for user_id, name in users],
        "unbanned": [],
    }
    key = batches_key(guild_id)
    await redis.lpush(key, json.dumps(batch))
    await redis.ltrim(key, 0, BATCHES_KEPT - 1)
    await redis.expire(key, BATCH_KEEP_SECONDS)
    return batch["id"]


async def batches(redis, guild_id: int) -> list[dict]:
    """Newest first."""
    return (_decode(raw) for raw in await redis.lrange(batches_key(guild_id), 0, BATCHES_KEPT - 1))


async def mark_unbanned(redis, guild_id: int, batch_id: str, user_ids: list[str]) -> dict | None:
    key = batches_key(guild_id)
    for index, raw in enumerate(await redis.lrange(key, 0, BATCHES_KEPT - 1)):
        batch = _decode(raw)
        if batch["id"] == batch_id:
            batch["unbanned"] = sorted(set(batch["unbanned"]) | set(user_ids))
            await redis.lset(key, index, json.dumps(batch))
            return batch
    return None
