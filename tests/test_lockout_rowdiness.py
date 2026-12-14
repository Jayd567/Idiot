"""A spam lockout counts toward the member's rowdiness on that server.

Run from the repo root: python -m unittest
"""
import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from idiot import rowdy
from idiot.chat import handler
from tests.fake_redis import FakeRedis


def mention(guild_id):
    me = handler.client.user
    return SimpleNamespace(
        author=SimpleNamespace(id=5, bot=False), mentions=[me],
        guild=SimpleNamespace(id=guild_id) if guild_id else None, reply=AsyncMock(),
    )


class LockoutRowdinessTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.redis = FakeRedis()
        patches = [
            patch.object(handler.client, "_connection", SimpleNamespace(user=SimpleNamespace(id=1))),
            patch.object(handler, "check_spam", return_value=(True, True)),
            patch.object(handler, "spam_lockout_minutes_left", return_value=25),
            patch.object(rowdy, "client", return_value=self.redis),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        engine = patch("idiot.moderation.engine.hook_on_message")
        engine.start()
        self.addCleanup(engine.stop)

    async def test_lockout_is_recorded_for_the_server(self):
        await handler.on_message(mention(3))
        await asyncio.sleep(0.05)
        ranked = rowdy.ranking(await rowdy.read_days(self.redis, 3, time.time()))
        self.assertEqual((ranked[0]["user_id"], ranked[0]["lockout"]), (5, 1))

    async def test_lockout_in_dms_is_not_recorded(self):
        await handler.on_message(mention(None))
        await asyncio.sleep(0.05)
        self.assertEqual(self.redis.data, {})


if __name__ == "__main__":
    unittest.main()
