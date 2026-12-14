"""Rate-limit settings the dashboard can change.

Run from the repo root: python -m unittest
"""
import json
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

    async def test_weekly_cap_below_daily_is_refused(self):
        redis = FakeRedis()
        with self.assertRaises(settings.SettingsError) as caught:
            await settings.save(redis, {"daily_server_cap_usd": 2, "weekly_cap_usd": 1.5})
        self.assertEqual(caught.exception.errors, {"weekly_cap_usd": "Must be at least the daily cap per server"})
        await settings.save(redis, {"daily_server_cap_usd": 2, "weekly_cap_usd": 0})
        self.assertEqual(settings.get("weekly_cap_usd"), 0)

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


class GuildSettingsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        settings._values.clear()
        settings._guild_values.clear()
        self.addCleanup(settings._values.clear)
        self.addCleanup(settings._guild_values.clear)

    async def test_guild_get_without_saved_values_uses_defaults(self):
        self.assertIs(settings.guild_get(1, "chat_enabled"), True)
        self.assertEqual(settings.guild_get(None, "mod_flag_threshold"), config.MODERATION_FLAG_THRESHOLD)

    async def test_save_guild_is_per_server(self):
        redis = FakeRedis()
        await settings.save_guild(redis, 1, {"group_gambling": False})
        self.assertIs(settings.guild_get(1, "group_gambling"), False)
        self.assertIs(settings.guild_get(2, "group_gambling"), True)
        self.assertEqual(json.loads((await redis.hgetall("dashboard:settings:1"))["group_gambling"]), False)

    async def test_switches_must_be_true_or_false(self):
        with self.assertRaises(settings.SettingsError) as caught:
            await settings.save_guild(FakeRedis(), 1, {"chat_enabled": "no"})
        self.assertIn("chat_enabled", caught.exception.errors)

    async def test_chance_and_voice_validated(self):
        _, errors = settings.validate({"text_spillover_chance": 1.5, "tts_voice": "nope"}, settings.GUILD_FIELDS)
        self.assertEqual(set(errors), {"text_spillover_chance", "tts_voice"})

    async def test_threshold_order_checked_against_saved_values(self):
        redis = FakeRedis()
        await settings.save_guild(redis, 1, {"mod_delete_threshold": 50, "quarantine_threshold": 90})
        with self.assertRaises(settings.SettingsError) as caught:
            await settings.save_guild(redis, 1, {"mod_flag_threshold": 80})
        self.assertEqual(caught.exception.errors, {"mod_flag_threshold": "must be at or below the delete threshold"})
        self.assertEqual(settings.guild_get(1, "mod_flag_threshold"), config.MODERATION_FLAG_THRESHOLD)

    async def test_threshold_error_only_on_the_field_that_changed(self):
        values = {"mod_flag_threshold": config.MODERATION_FLAG_THRESHOLD, "mod_delete_threshold": 10,
                  "quarantine_threshold": config.QUARANTINE_THRESHOLD}
        with self.assertRaises(settings.SettingsError) as caught:
            await settings.save_guild(FakeRedis(), 1, values)
        self.assertEqual(set(caught.exception.errors), {"mod_delete_threshold"})

    async def test_load_reads_every_server(self):
        redis = FakeRedis()
        await redis.hset("dashboard:settings:7", mapping={"voice_enabled": "false"})
        await redis.hset("dashboard:settings:global", mapping={"mention_spam_max": "9"})
        await settings.load(redis)
        self.assertIs(settings.guild_get(7, "voice_enabled"), False)
        self.assertEqual(settings.get("mention_spam_max"), 9)
