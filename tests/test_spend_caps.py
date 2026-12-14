"""The daily cap per server and the weekly cap across all servers.

Run from the repo root: python -m unittest
"""
import datetime
import time
import types
import unittest
from unittest import mock

from idiot import claude, notify, settings, spend
from tests.fake_redis import FakeRedis

WEDNESDAY_NOON = datetime.datetime(2026, 12, 16, 12).timestamp()
MONDAY_MORNING = datetime.datetime(2026, 12, 14, 0, 30).timestamp()
LAST_SUNDAY = datetime.datetime(2026, 12, 13, 23, 0).timestamp()
DAY = 86400


class SpendCapsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for patch in (
            mock.patch.dict(settings._values, {"daily_server_cap_usd": 1.0, "weekly_cap_usd": 4.0}, clear=True),
            mock.patch.object(spend, "_totals", spend.Totals()),
            mock.patch.object(spend, "_notified", set()),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        for state in (spend._pending, spend._server_pending, spend._flushed, spend._server_flushed):
            state.clear()
            self.addCleanup(state.clear)
        self.redis = FakeRedis()

    async def spent(self, guild_id, dollars, now=WEDNESDAY_NOON, flush=True):
        spend.record("mention", dollars, now=now, guild_id=guild_id)
        if flush:
            await spend.flush(self.redis)
            await spend.refresh_totals(self.redis, WEDNESDAY_NOON)

    async def test_daily_cap_is_per_server(self):
        await self.spent(1, 1.0)
        await self.spent(2, 0.4)
        self.assertEqual(spend.cap_reached(1, WEDNESDAY_NOON), "day")
        self.assertIsNone(spend.cap_reached(2, WEDNESDAY_NOON))
        self.assertEqual(spend.server_spend_today(WEDNESDAY_NOON), {1: 1.0, 2: 0.4})

    async def test_weekly_cap_covers_everything(self):
        for guild_id, day in ((1, 0), (2, 1), (3, 2), (None, 2)):
            await self.spent(guild_id, 0.99, now=MONDAY_MORNING + day * DAY)
        self.assertIsNone(spend.cap_reached(4, WEDNESDAY_NOON))
        await self.spent(None, 0.05)
        self.assertEqual(spend.cap_reached(4, WEDNESDAY_NOON), "week")
        self.assertAlmostEqual(spend.spent_this_week(WEDNESDAY_NOON), 4.01)

    async def test_dms_count_only_toward_the_week(self):
        await self.spent(None, 2.0)
        self.assertIsNone(spend.cap_reached(None, WEDNESDAY_NOON))
        self.assertIsNone(spend.cap_reached(1, WEDNESDAY_NOON))
        self.assertEqual(spend.spent_this_week(WEDNESDAY_NOON), 2.0)
        self.assertEqual(spend.server_spend_today(WEDNESDAY_NOON), {})

    async def test_unflushed_spend_counts(self):
        await self.spent(1, 0.6)
        await self.spent(1, 0.6, flush=False)
        self.assertEqual(spend.cap_reached(1, WEDNESDAY_NOON), "day")
        self.assertAlmostEqual(spend.spent_this_week(WEDNESDAY_NOON), 1.2)

    async def test_flushed_spend_counts_when_the_refresh_fails(self):
        await self.spent(1, 0.5)
        spend.record("mention", 0.6, now=WEDNESDAY_NOON, guild_id=1)
        await spend.flush(self.redis)
        self.redis.hgetall = mock.AsyncMock(side_effect=ConnectionError("down"))
        with self.assertRaises(ConnectionError):
            await spend.refresh_totals(self.redis, WEDNESDAY_NOON)
        self.assertEqual(spend.cap_reached(1, WEDNESDAY_NOON), "day")
        self.assertAlmostEqual(spend.spent_this_week(WEDNESDAY_NOON), 1.1)

    async def test_totals_survive_a_restart(self):
        await self.spent(1, 1.5)
        spend._totals = spend.Totals()
        self.assertIsNone(spend.cap_reached(1, WEDNESDAY_NOON))
        await spend.refresh_totals(self.redis, WEDNESDAY_NOON)
        self.assertEqual(spend.cap_reached(1, WEDNESDAY_NOON), "day")

    async def test_new_day_starts_at_zero(self):
        await self.spent(1, 1.0)
        tomorrow = WEDNESDAY_NOON + DAY
        self.assertIsNone(spend.cap_reached(1, tomorrow))
        self.assertEqual(spend.spent_today(1, tomorrow), 0)
        self.assertEqual(spend.spent_this_week(tomorrow), 1.0)

    async def test_week_starts_monday(self):
        self.assertEqual(spend.week_start(WEDNESDAY_NOON), datetime.datetime(2026, 12, 14).timestamp())
        await self.spent(None, 3.9, now=LAST_SUNDAY)
        await self.spent(None, 0.5)
        self.assertEqual(spend.spent_this_week(WEDNESDAY_NOON), 0.5)

    async def test_zero_turns_a_cap_off(self):
        await self.spent(1, 9.0)
        settings._values.update(daily_server_cap_usd=0, weekly_cap_usd=0)
        self.assertIsNone(spend.cap_reached(1, WEDNESDAY_NOON))

    async def test_create_message_refuses_past_a_cap(self):
        await self.spent(1, 1.0)
        api = mock.Mock()
        with mock.patch.object(claude, "client_anthropic", api), mock.patch("time.time", return_value=WEDNESDAY_NOON):
            with self.assertRaises(spend.CapReached) as caught:
                claude.create_message("mention", 1, model="m", max_tokens=1, messages=[])
            self.assertEqual(caught.exception.period, "day")
            api.messages.create.return_value = types.SimpleNamespace(usage=None)
            claude.create_message("mention", 2, model="m", max_tokens=1, messages=[])
        api.messages.create.assert_called_once()

    async def test_charged_to_its_server(self):
        api = mock.Mock()
        api.messages.create.return_value = types.SimpleNamespace(
            usage=types.SimpleNamespace(input_tokens=1_000_000, output_tokens=0),
        )
        with mock.patch.object(claude, "client_anthropic", api):
            claude.create_message("reaction", 7, model="m", max_tokens=1, messages=[])
        self.assertGreater(spend.server_spend_today(time.time()).get(7, 0), 0)

    async def test_cap_notified_once(self):
        await self.spent(1, 1.0)
        await self.spent(None, 3.5)
        with mock.patch.object(notify, "send") as send:
            for _ in range(2):
                spend.check_caps(WEDNESDAY_NOON, {1: "Main"}.get)
        self.assertEqual([call.args for call in send.call_args_list], [
            ("spend_cap", "Idiot hit the $4.00 weekly cap, so he's quiet everywhere until Monday"),
            ("spend_cap", "Idiot hit the $1.00 daily cap in Main, so he's quiet there until midnight"),
        ])


if __name__ == "__main__":
    unittest.main()
