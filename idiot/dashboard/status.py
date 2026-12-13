"""What the Overview page shows: is everything up, and what went wrong lately."""

import asyncio
import math
from dataclasses import asdict
from pathlib import Path

from idiot.dashboard.logtail import recent_problems

HEARTBEAT_KEY = "idiot-voice:heartbeat"
HEARTBEAT_FRESH_SECONDS = 30


async def collect_status(client, redis, voice_sessions: dict, guild_id: int | None,
                         started_at: float, log_path: Path, now: float) -> dict:
    latency = client.latency
    session = voice_sessions.get(guild_id)
    return {
        "bot": {
            "online": client.is_ready() and not client.is_closed(),
            "latency_ms": round(latency * 1000) if math.isfinite(latency) else None,
            "servers": len(client.guilds),
            "uptime_seconds": int(now - started_at),
        },
        **await _redis_and_bridge(redis, now),
        "call": {"channel": session.voice_client.channel.name} if session else None,
        # In a thread: it's file I/O, and this runs on the bot's event loop.
        "problems": [asdict(line) for line in await asyncio.to_thread(recent_problems, log_path)],
    }


async def _redis_and_bridge(redis, now: float) -> dict:
    try:
        await redis.ping()
        heartbeat = await redis.get(HEARTBEAT_KEY)
    # redis.asyncio raises several unrelated exception types when it's down.
    except Exception:
        return {
            "redis": {"online": False},
            "voice_bridge": {"state": "unknown", "last_seen_seconds": None},
        }

    if heartbeat is None:
        bridge = {"state": "stopped", "last_seen_seconds": None}
    else:
        age = int(now - int(heartbeat) / 1000)
        bridge = {"state": "running" if age < HEARTBEAT_FRESH_SECONDS else "stopped", "last_seen_seconds": age}
    return {"redis": {"online": True}, "voice_bridge": bridge}
