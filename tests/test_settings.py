"""Rate-limit settings the dashboard can change.

Run from the repo root: python -m unittest
"""
import unittest

from idiot import config, settings
from idiot.chat import budget
from tests.fake_redis import FakeRedis


class SettingsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        settings._values.clear()
        self.addCleanup(settings._values.clear)

    def test_defaults_match_config(self):
        self.assertEqual(settings.get("mention_spam_max"), config.MENTION_SPAM_MAX)
        self.assertEqual(settings.get("mention_hourly_budget_usd"), config.MENTION_HOURLY_BUDGET_USD)

    def test_validate_rejects_each_bad_field(self):
        clean, errors = settings.validate({
            "mention_hourly_budget_usd": -1,
            "mention_spam_max": 10_000,
            "mention_spam_window_seconds": "abc",
            "mention_budget_exempt_user_ids": ["12", "x"],
            "nope": 1,
        })
        self.assertEqual(set(errors), {
            "mention_hourly_budget_usd", "mention_spam_max", "mention_spam_window_seconds",
            "mention_budget_exempt_user_ids", "nope",
        })
        self.assertEqual(clean, {})

    def test_validate_cleans_types(self):
        clean, errors = settings.validate({
            "mention_hourly_budget_usd": "0.10",
            "mention_budget_exempt_user_ids": ["12", 34],
        })
        self.assertEqual(errors, {})
        self.assertEqual(clean, {"mention_hourly_budget_usd": 0.10, "mention_budget_exempt_user_ids": [12, 34]})

    def test_booleans_are_not_numbers(self):
        _, errors = settings.validate({"mention_spam_max": True, "mention_hourly_budget_usd": float("nan")})
        self.assertEqual(set(errors), {"mention_spam_max", "mention_hourly_budget_usd"})

    async def test_save_then_load_round_trip(self):
        redis = FakeRedis()
        await settings.save(redis, {"mention_spam_max": 8})
        settings._values.clear()
        await settings.load(redis)
        self.assertEqual(settings.get("mention_spam_max"), 8)

    async def test_bad_save_changes_nothing(self):
        redis = FakeRedis()
        with self.assertRaises(settings.SettingsError):
            await settings.save(redis, {"mention_spam_max": 8, "mention_spam_window_seconds": 1})
        self.assertEqual(settings.get("mention_spam_max"), config.MENTION_SPAM_MAX)
        self.assertEqual(await redis.hgetall(settings.KEY), {})

    async def test_corrupt_stored_value_is_skipped(self):
        redis = FakeRedis()
        await redis.hset(settings.KEY, mapping={"mention_spam_max": "not json", "mention_spam_window_seconds": "30"})
        with self.assertLogs("claude-bot", "WARNING"):
            await settings.load(redis)
        self.assertEqual(settings.get("mention_spam_max"), config.MENTION_SPAM_MAX)
        self.assertEqual(settings.get("mention_spam_window_seconds"), 30)

    async def test_spam_check_uses_saved_lockout(self):
        await settings.save(FakeRedis(), {"mention_spam_lockout_seconds": 60})
        budget._recent_mentions.clear()
        budget._spam_lockout_until.clear()
        spam_max = settings.get("mention_spam_max")
        for i in range(spam_max):
            budget.check_spam(1, now=i)
        self.assertEqual(budget.check_spam(1, now=spam_max + 61), (False, False))


if __name__ == "__main__":
    unittest.main()
