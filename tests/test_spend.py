"""Recording what each Claude call costs.

Run from the repo root: python -m unittest
"""
import asyncio
import threading
import time
import types
import unittest
from unittest import mock

from idiot import claude, config, notify, settings, spend
from tests.fake_redis import FakeRedis
from tests.test_dashboard_status import DeadRedis

HOUR = 3600 * 500_000  # a whole hour, long ago
HOUR_KEY = f"spend:hour:{HOUR // 3600}"


class SpendTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for state in (spend._pending, spend._flushed):
            state.clear()
            self.addCleanup(state.clear)

    async def test_record_then_flush(self):
        redis = FakeRedis()
        spend.record("mention", 0.25, now=HOUR + 10)
        spend.record("mention", 0.25, now=HOUR + 20)
        spend.record("voice", 1.0, now=HOUR + 30)
        await spend.flush(redis)
        self.assertEqual(await redis.hgetall(HOUR_KEY), {"mention": 0.5, "voice": 1.0})
        day_key = "spend:day:" + time.strftime("%Y-%m-%d", time.localtime(HOUR))
        self.assertEqual(await redis.hgetall(day_key), {"mention": 0.5, "voice": 1.0})
        self.assertEqual(spend._pending, {})

    def test_unknown_source(self):
        with self.assertRaises(ValueError):
            spend.record("gemini", 1.0)

    async def test_redis_down_keeps_pending(self):
        spend.record("reaction", 0.1, now=HOUR)
        with self.assertRaises(ConnectionError):
            await spend.flush(DeadRedis())
        redis = FakeRedis()
        await spend.flush(redis)
        self.assertEqual(await redis.hgetall(HOUR_KEY), {"reaction": 0.1})

    async def test_hourly_totals_include_pending_and_fill_gaps(self):
        redis = FakeRedis()
        now = HOUR + 100
        spend.record("mention", 1.0, now=now - 3600)
        await spend.flush(redis)
        spend.record("voice", 2.0, now=now)
        totals = await spend.hourly_totals(redis, now, hours=3)
        self.assertEqual([t["start"] for t in totals], [HOUR - 7200, HOUR - 3600, HOUR])
        self.assertEqual([(t["mention"], t["voice"]) for t in totals], [(0, 0), (1.0, 0), (0, 2.0)])

    async def test_daily_totals(self):
        redis = FakeRedis()
        now = time.time()
        spend.record("reaction", 0.5, now=now)
        await spend.flush(redis)
        spend.record("reaction", 0.25, now=now)
        totals = await spend.daily_totals(redis, now, days=2)
        self.assertEqual(len(totals), 2)
        self.assertEqual(totals[-1]["day"], time.strftime("%Y-%m-%d", time.localtime(now)))
        self.assertEqual(totals[-1]["reaction"], 0.75)

    def test_record_is_thread_safe(self):
        def work():
            for _ in range(1000):
                spend.record("voice", 0.01, now=HOUR)
        threads = [threading.Thread(target=work) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertAlmostEqual(spend._pending[(HOUR // 3600, "voice")], 80.0)


class SlowRedis(FakeRedis):
    async def hgetall(self, key):
        await asyncio.sleep(0.05)
        return await super().hgetall(key)


class DailyLimitTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for state in (spend._pending, spend._flushed):
            state.clear()
            self.addCleanup(state.clear)
        patch = mock.patch.dict(settings._values, {"notify_daily_spend_usd": 5.0})
        patch.start()
        self.addCleanup(patch.stop)

    async def test_daily_spend_once_per_day(self):
        redis = FakeRedis()
        now = time.time()
        spend.record("mention", 6.0, now=now)
        with mock.patch.object(notify, "send") as send:
            await spend.check_daily_limit(redis, now)
            await spend.check_daily_limit(redis, now)
            # A restart forgets everything in memory, but not what's in Redis.
            spend._pending.clear()
            await spend.flush(redis)
            await spend.check_daily_limit(redis, now)
        send.assert_called_once_with("daily_spend", "Claude spend today is $6.00, over the $5.00 limit")

    async def test_under_the_limit_is_quiet(self):
        spend.record("mention", 4.99, now=time.time())
        with mock.patch.object(notify, "send") as send:
            await spend.check_daily_limit(FakeRedis(), time.time())
        send.assert_not_called()

    async def test_daily_spend_off_at_zero(self):
        settings._values["notify_daily_spend_usd"] = 0.0
        spend.record("mention", 6.0, now=time.time())
        with mock.patch.object(notify, "send") as send:
            await spend.check_daily_limit(FakeRedis(), time.time())
        send.assert_not_called()


class TotalsSpeedTest(unittest.IsolatedAsyncioTestCase):
    async def test_reads_all_keys_at_once(self):
        started = time.monotonic()
        await spend.hourly_totals(SlowRedis(), time.time())
        await spend.daily_totals(SlowRedis(), time.time())
        # One after another this would take 54 x 0.05 s = 2.7 s.
        self.assertLess(time.monotonic() - started, 0.5)


class CreateMessageTest(unittest.TestCase):
    def setUp(self):
        for state in (spend._pending, spend._flushed):
            state.clear()
            self.addCleanup(state.clear)

    def test_records_cost(self):
        usage = types.SimpleNamespace(
            input_tokens=1_000_000, output_tokens=0, cache_creation_input_tokens=0, cache_read_input_tokens=0,
        )
        response = types.SimpleNamespace(usage=usage)
        with mock.patch.object(claude.client_anthropic.messages, "create", return_value=response):
            self.assertIs(claude.create_message("reaction", None, model="m", max_tokens=1, messages=[]), response)
        self.assertAlmostEqual(sum(spend._pending.values()), config.PRICE_INPUT_PER_MTOK)

    def test_failed_call_records_nothing(self):
        with mock.patch.object(claude.client_anthropic.messages, "create", side_effect=RuntimeError("api down")):
            with self.assertRaises(RuntimeError):
                claude.create_message("mention", None, model="m", max_tokens=1, messages=[])
        self.assertEqual(spend._pending, {})


if __name__ == "__main__":
    unittest.main()
