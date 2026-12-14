"""Overview status: bot, Redis, voice bridge, active call.

Run from the repo root: python -m unittest
"""
import types
import unittest
from pathlib import Path

from idiot.dashboard.status import HEARTBEAT_KEY, collect_status
from tests.fake_redis import FakeRedis

MISSING = Path("no/such/bot.log")


class FakeClient:
    def __init__(self, ready=True, latency=0.042, guilds=3):
        self._ready, self.latency, self.guilds = ready, latency, [object()] * guilds

    def is_ready(self):
        return self._ready

    def is_closed(self):
        return False


class DeadRedis:
    async def ping(self):
        raise ConnectionError("down")

    async def lrange(self, key, start, stop):
        raise ConnectionError("down")

    async def get(self, key):
        raise ConnectionError("down")

    async def hincrbyfloat(self, key, field, amount):
        raise ConnectionError("down")

    async def hgetall(self, key):
        raise ConnectionError("down")

    async def hset(self, key, mapping):
        raise ConnectionError("down")


def call_in(channel_name):
    channel = types.SimpleNamespace(name=channel_name)
    return types.SimpleNamespace(voice_client=types.SimpleNamespace(channel=channel))


class StatusTest(unittest.IsolatedAsyncioTestCase):
    async def test_all_up(self):
        redis = FakeRedis()
        await redis.set(HEARTBEAT_KEY, str(995 * 1000))
        s = await collect_status(FakeClient(), redis, {}, None, started_at=900, log_path=MISSING, now=1000)
        self.assertEqual(s["bot"], {"online": True, "latency_ms": 42, "servers": 3, "uptime_seconds": 100})
        self.assertEqual(s["redis"], {"online": True})
        self.assertEqual(s["voice_bridge"], {"state": "running", "last_seen_seconds": 5})
        self.assertIsNone(s["call"])
        self.assertEqual(s["problems"], [])

    async def test_stale_heartbeat(self):
        redis = FakeRedis()
        await redis.set(HEARTBEAT_KEY, str(900 * 1000))
        s = await collect_status(FakeClient(), redis, {}, None, 900, MISSING, now=1000)
        self.assertEqual(s["voice_bridge"], {"state": "stopped", "last_seen_seconds": 100})

    async def test_no_heartbeat_ever(self):
        s = await collect_status(FakeClient(), FakeRedis(), {}, None, 900, MISSING, now=1000)
        self.assertEqual(s["voice_bridge"], {"state": "stopped", "last_seen_seconds": None})

    async def test_redis_down(self):
        s = await collect_status(FakeClient(), DeadRedis(), {}, None, 900, MISSING, now=1000)
        self.assertEqual(s["redis"], {"online": False})
        self.assertEqual(s["voice_bridge"], {"state": "unknown", "last_seen_seconds": None})

    async def test_not_connected_yet(self):
        s = await collect_status(FakeClient(ready=False, latency=float("inf")), FakeRedis(), {}, None, 900, MISSING, now=1000)
        self.assertEqual((s["bot"]["online"], s["bot"]["latency_ms"]), (False, None))

    async def test_active_call_only_for_selected_guild(self):
        sessions = {5: call_in("General")}
        here = await collect_status(FakeClient(), FakeRedis(), sessions, 5, 900, MISSING, now=1000)
        elsewhere = await collect_status(FakeClient(), FakeRedis(), sessions, 6, 900, MISSING, now=1000)
        self.assertEqual((here["call"], elsewhere["call"]), ({"channel": "General"}, None))


if __name__ == "__main__":
    unittest.main()
