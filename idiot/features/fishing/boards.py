"""Per-server fishing leaderboards. Fishing progress is saved per player, so
a server's boards rank the players who fish there by their overall numbers.
A player's scores are refreshed whenever they fish, sell or buy tackle in
that server."""
from idiot.features.economy import atomic

from . import data, trophies

BOARDS: dict[str, tuple[str, str]] = {
    "species": ("Species", "📖"),
    "caught": ("Fish caught", "🎣"),
    "golden": ("Golden fish", "✨"),
    "heaviest": ("Heaviest catch", "🐋"),
    "trophies": ("Trophies", "🏆"),
}


def _key(guild_id: int, board: str) -> str:
    return f"fishing:board:{guild_id}:{board}"


def scores(p: trophies.Progress, trophy_count: int) -> dict[str, float]:
    return {
        "species": sum(1 for fid in p.dex if fid in data.FISH),
        "caught": sum(entry["caught"] for entry in p.dex.values()),
        "golden": sum(entry["golden"] for entry in p.dex.values()),
        "heaviest": max((entry["record_kg"] for entry in p.dex.values()), default=0.0),
        "trophies": trophy_count,
    }


async def refresh(redis_client, guild_id: int, user_id: int) -> None:
    from . import store  # store calls back into here
    progress = await store.snapshot(redis_client, user_id)
    earned = await redis_client.hlen(store._trophies_key(user_id))
    for board, score in scores(progress, earned).items():
        await redis_client.zadd(_key(guild_id, board), {str(user_id): score})


async def top(redis_client, guild_id: int, board: str, limit: int = 10) -> list[tuple[int, float]]:
    raw = await redis_client.zrevrange(_key(guild_id, board), 0, limit - 1, withscores=True)
    return ((int(atomic.to_str(member)), float(score)) for member, score in raw)


async def rank(redis_client, guild_id: int, board: str, user_id: int) -> tuple[int | None, int]:
    key = _key(guild_id, board)
    place = await redis_client.zrevrank(key, str(user_id))
    return (None if place is None else place + 1), await redis_client.zcard(key)


async def drop(redis_client, guild_id: int, user_id: int) -> None:
    for board in BOARDS:
        await redis_client.zrem(_key(guild_id, board), str(user_id))
