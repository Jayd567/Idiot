import asyncio
import datetime
import time
import unittest

from idiot import rowdy
from tests.fake_redis import FakeRedis

NOW = time.mktime((2026, 12, 13, 12, 0, 0, 0, 0, -1))
TODAY = "2026-12-13"


class DeadRedis:
    async def hincrby(self, key, field, amount):
        raise ConnectionError("down")

    async def hincrbyfloat(self, key, field, amount):
        raise ConnectionError("down")

    async def expire(self, key, seconds):
        raise ConnectionError("down")


class RowdyTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.redis = FakeRedis()

    async def days(self, guild_id=1):
        return await rowdy.read_days(self.redis, guild_id, NOW)

    async def test_case_adds_to_counts_and_score(self):
        await rowdy.record_case(self.redis, 1, 42, "delete", 80, "Harassment", NOW)
        await rowdy.record_case(self.redis, 1, 42, "flag", 30, "spam", NOW)
        days = await self.days()
        self.assertEqual(len(days), 30)
        self.assertEqual(rowdy.daily_actions(days)[-1], {"day": TODAY, "flag": 1, "delete": 1, "quarantine": 0})
        self.assertEqual(
            rowdy.category_totals(days),
            [{"category": "harassment", "count": 1}, {"category": "spam", "count": 1}],
        )
        self.assertEqual(
            rowdy.ranking(days),
            [{"user_id": 42, "score": 190.0, "flag": 1, "delete": 1, "quarantine": 0, "lockout": 0}],
        )

    async def test_ranking_orders_by_score_then_lockouts(self):
        await rowdy.record_case(self.redis, 1, 1, "flag", 50, "spam", NOW)
        await rowdy.record_lockout(self.redis, 1, 2, NOW)
        await rowdy.record_lockout(self.redis, 1, 2, NOW)
        await rowdy.record_case(self.redis, 1, 3, "delete", 40, "spam", NOW)
        ranked = rowdy.ranking(await self.days())
        self.assertEqual([user["user_id"] for user in ranked], [3, 1, 2])
        self.assertEqual(ranked[2]["lockout"], 2)
        self.assertEqual(ranked[2]["score"], 0)

    async def test_servers_are_kept_apart(self):
        await rowdy.record_case(self.redis, 1, 42, "flag", 50, "spam", NOW)
        self.assertEqual(rowdy.ranking(await self.days(2)), [])

    async def test_allow_and_missed_are_ignored(self):
        await rowdy.record_case(self.redis, 1, 42, "allow", 5, "none", NOW)
        await rowdy.record_case(self.redis, 1, 42, "missed", 0, "spam", NOW)
        self.assertEqual(self.redis.data, {})

    async def test_old_days_drop_out(self):
        await rowdy.record_case(self.redis, 1, 42, "flag", 50, "spam", NOW - 31 * 86400)
        await rowdy.record_case(self.redis, 1, 7, "flag", 50, "spam", NOW - 29 * 86400)
        days = await self.days()
        self.assertEqual([user["user_id"] for user in rowdy.ranking(days)], [7])
        self.assertEqual(days[0][0], (datetime.date(2026, 12, 13) - datetime.timedelta(days=29)).isoformat())

    async def test_category_is_trimmed(self):
        await rowdy.record_case(self.redis, 1, 42, "flag", 30, "  " + "X" * 60, NOW)
        await rowdy.record_case(self.redis, 1, 42, "flag", 30, "", NOW)
        categories = [entry["category"] for entry in rowdy.category_totals(await self.days())]
        self.assertEqual(sorted(categories), sorted(["x" * 40, "unknown"]))

    async def test_reads_bytes_from_real_redis(self):
        self.redis.data[rowdy.day_key(1, TODAY)] = {b"a:flag": b"2", b"u:5:score": b"12.5", b"u:5:flag": b"2"}
        days = await self.days()
        self.assertEqual(rowdy.daily_actions(days)[-1]["flag"], 2)
        self.assertEqual(rowdy.ranking(days)[0]["score"], 12.5)

    async def test_names_are_remembered(self):
        await rowdy.remember_name(self.redis, 1, 42, "sam")
        await rowdy.remember_name(self.redis, 1, 42, "sam (new nick)")
        await rowdy.remember_name(self.redis, 1, 7, "riley")
        await rowdy.remember_name(self.redis, 2, 9, "other server")
        self.assertEqual(await rowdy.names(self.redis, 1), {42: "sam (new nick)", 7: "riley"})

    async def test_forget_user_keeps_totals(self):
        await rowdy.record_case(self.redis, 1, 42, "flag", 50, "spam", NOW)
        await rowdy.record_lockout(self.redis, 1, 42, NOW - 3 * 86400)
        await rowdy.record_case(self.redis, 1, 9, "flag", 50, "spam", NOW)
        await rowdy.forget_user(self.redis, 1, 42, NOW)
        days = await self.days()
        self.assertEqual([user["user_id"] for user in rowdy.ranking(days)], [9])
        self.assertEqual(rowdy.daily_actions(days)[-1]["flag"], 2)

    async def test_record_with_redis_down_does_not_raise(self):
        rowdy._warned_at = float("-inf")
        with self.assertLogs("claude-bot", "WARNING"):
            rowdy.record_soon(rowdy.record_case(DeadRedis(), 1, 42, "flag", 30, "spam", NOW))
            for _ in range(3):
                await asyncio.sleep(0)
        self.assertEqual(rowdy._pending, set())


if __name__ == "__main__":
    unittest.main()
