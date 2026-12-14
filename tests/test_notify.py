"""Notifications: the stored list, DMs to the owner, and the error-log hook.

Run from the repo root: python -m unittest
"""
import asyncio
import logging
import threading
import types
import unittest
from unittest import mock
from unittest.mock import AsyncMock

import discord

from idiot import notify, settings
from idiot.dashboard import config
from tests.fake_redis import FakeRedis

OWNER = 7


class FakeClient:
    def __init__(self):
        self.owner = types.SimpleNamespace(send=AsyncMock())

    def get_user(self, user_id):
        return self.owner if user_id == OWNER else None

    async def fetch_user(self, user_id):
        raise discord.NotFound(mock.Mock(status=404), "unknown user")


class NotifyTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.redis = FakeRedis()
        self.client = FakeClient()
        for patch in (
            mock.patch.object(config, "OWNER_ID", OWNER),
            mock.patch.dict(settings._values, clear=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.runner = asyncio.create_task(notify.run(self.client, self.redis))
        await asyncio.sleep(0)

    async def asyncTearDown(self):
        self.runner.cancel()
        await asyncio.gather(self.runner, return_exceptions=True)

    async def settle(self):
        for _ in range(5):
            await asyncio.sleep(0)

    async def test_stored_newest_first_and_trimmed(self):
        for i in range(205):
            notify.send("spam_lockout", f"n{i}")
        await self.settle()
        items = await notify.recent(self.redis, 300)
        self.assertEqual(len(items), 200)
        self.assertEqual((items[0]["text"], items[-1]["text"]), ("n204", "n5"))
        self.assertEqual(items[0]["kind"], "spam_lockout")

    async def test_events_match_the_settings(self):
        self.assertEqual(set(notify.EVENTS), set(settings.NOTIFY_DM_DEFAULTS))

    async def test_dm_only_when_switched_on(self):
        notify.send("spam_lockout", "someone spammed")
        notify.send("quarantine", "sam was quarantined")
        await self.settle()
        self.client.owner.send.assert_awaited_once_with("sam was quarantined")

    async def test_dm_switch_follows_the_setting(self):
        settings._values["notify_dm_spam_lockout"] = True
        settings._values["notify_dm_quarantine"] = False
        notify.send("spam_lockout", "someone spammed")
        notify.send("quarantine", "sam was quarantined")
        await self.settle()
        self.client.owner.send.assert_awaited_once_with("someone spammed")

    async def test_dm_at_most_once_a_minute_per_event(self):
        for i in range(3):
            notify.send("raid", f"raid {i}")
        notify.send("quarantine", "q")
        await self.settle()
        self.assertEqual([c.args[0] for c in self.client.owner.send.await_args_list], ["raid 0", "q"])
        self.assertEqual(len(await notify.recent(self.redis)), 4)

    async def test_every_spend_cap_is_dmed(self):
        # Already sent at most once per server per day and once per week.
        notify.send("spend_cap", "daily cap in Main")
        notify.send("spend_cap", "weekly cap")
        await self.settle()
        self.assertEqual([c.args[0] for c in self.client.owner.send.await_args_list], ["daily cap in Main", "weekly cap"])

    async def test_no_owner_no_dm(self):
        with mock.patch.object(config, "OWNER_ID", None):
            notify.send("raid", "raid")
            await self.settle()
        self.client.owner.send.assert_not_awaited()
        self.assertEqual(len(await notify.recent(self.redis)), 1)

    async def test_closed_dms_are_a_warning(self):
        self.client.owner.send.side_effect = discord.Forbidden(mock.Mock(status=403), "Cannot send messages to this user")
        with self.assertLogs("claude-bot", "WARNING"):
            notify.send("raid", "raid")
            await self.settle()
        notify.send("quarantine", "q")
        await self.settle()
        self.assertEqual(len(await notify.recent(self.redis)), 2)

    async def test_network_trouble_during_a_dm_keeps_it_running(self):
        self.client.owner.send.side_effect = OSError("connection reset")
        with self.assertLogs("claude-bot", "WARNING"):
            notify.send("raid", "raid")
            await self.settle()
        self.client.owner.send.side_effect = asyncio.TimeoutError()
        notify.send("quarantine", "quarantine")
        await self.settle()
        notify.send("spam_lockout", "still listening")
        await self.settle()
        self.assertFalse(self.runner.done())
        self.assertEqual((await notify.recent(self.redis))[0]["text"], "still listening")

    async def test_redis_down_still_dms(self):
        self.redis.lpush = AsyncMock(side_effect=ConnectionError("down"))
        notify.send("raid", "raid")
        await self.settle()
        self.client.owner.send.assert_awaited_once_with("raid")

    async def test_log_errors_throttled(self):
        # Not assertLogs: it stops records reaching the root logger, where the hook is.
        log = logging.getLogger("claude-bot")
        log.warning("just a warning")
        log.error("first\nsecond line")
        log.error("again")
        await self.settle()
        items = await notify.recent(self.redis)
        self.assertEqual([(i["kind"], i["text"]) for i in items], [("log_error", "claude-bot: first")])

    async def test_notify_failures_never_log_errors(self):
        self.redis.lpush = AsyncMock(side_effect=ConnectionError("down"))
        self.client.owner.send.side_effect = discord.HTTPException(mock.Mock(status=500), "boom")
        with self.assertNoLogs("claude-bot", "ERROR"):
            notify.send("raid", "raid")
            await self.settle()

    async def test_send_from_another_thread(self):
        thread = threading.Thread(target=notify.send, args=("spam_lockout", "from a thread"))
        thread.start()
        thread.join()
        await self.settle()
        self.assertEqual((await notify.recent(self.redis))[0]["text"], "from a thread")

    async def test_unread_counts_after_read_marker(self):
        notify.send("spam_lockout", "old")
        await self.settle()
        await notify.mark_read(self.redis, (await notify.recent(self.redis))[0]["at"] + 0.001)
        await asyncio.sleep(0.01)
        notify.send("spam_lockout", "new")
        await self.settle()
        self.assertEqual(await notify.unread_count(self.redis), 1)


class NotStartedTest(unittest.TestCase):
    def test_send_before_start_is_dropped(self):
        with mock.patch.object(notify, "_loop", None):
            notify.send("raid", "nobody listening")


if __name__ == "__main__":
    unittest.main()
