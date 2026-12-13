"""Redis for the dashboard and its background jobs: gives up fast when Redis is down."""

import os

import redis.asyncio as aioredis


def quick_redis(url: str | None = None):
    url = url or os.environ.get("REDIS_URL", "redis://localhost:6379")
    # The defaults retry for about 4 s per command when Redis is unreachable.
    return aioredis.from_url(url, socket_connect_timeout=0.5, socket_timeout=1, retry=None)
