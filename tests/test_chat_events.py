"""What the chat handler records and reports: spam lockouts and spent budgets.

Run from the repo root: python -m unittest
"""
import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from idiot import notify, rowdy
from idiot.chat import handler
from tests.fake_redis import FakeRedis


def mention(guild_id):
    me = handler.client.user
    return SimpleNamespace(
        author=SimpleNamespace(id=5, bot=False, display_name="sam"), mentions=[me],
        guild=SimpleNamespace(id=guild_id, name="The Idiot Zone") if guild_id else None, reply=AsyncMock(), add_reaction=AsyncMock(),
    )


class ChatEventsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.redis = FakeRedis()
        patches = [
            patch.object(handler.client, "_connection", SimpleNamespace(user=SimpleNamespace(id=1))),
            patch.object(handler, "check_spam", return_value=(True, True)),
            patch.object(notify, "send"),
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
        self.assertEqual(await rowdy.names(self.redis, 3), {5: "sam"})

    async def test_lockout_notifies(self):
        await handler.on_message(mention(3))
        notify.send.assert_called_once_with("spam_lockout", "sam was locked out for spamming @Idiot in The Idiot Zone")

    async def test_over_budget_notifies_once(self):
        bucket = [0, 99.0, False]
        with patch.object(handler, "check_spam", return_value=(False, False)), \
                patch.object(handler, "mention_bucket", return_value=bucket):
            await handler.on_message(mention(3))
            await handler.on_message(mention(3))
        notify.send.assert_called_once_with("over_budget", "sam used up their hourly budget in The Idiot Zone")

    async def test_lockout_in_dms_is_not_recorded(self):
        await handler.on_message(mention(None))
        await asyncio.sleep(0.05)
        self.assertEqual(self.redis.data, {})


if __name__ == "__main__":
    unittest.main()
