"""Moderation reading its settings per server, and the recent-cases list.

Run from the repo root: python -m unittest
"""
import asyncio
import datetime
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from idiot import notify, rowdy, settings
from idiot.moderation import engine
from tests.fake_redis import FakeRedis

NOW = datetime.datetime.now(datetime.timezone.utc)


def make_message(guild_id, content):
    author = SimpleNamespace(id=1, display_name="sam", created_at=NOW, joined_at=NOW, bot=False)
    return SimpleNamespace(
        guild=SimpleNamespace(id=guild_id), channel=SimpleNamespace(id=2), author=author,
        content=content, attachments=[], embeds=[],
    )


def allowed():
    return SimpleNamespace(action="allow", raid_bonus=0, escalating=False)


class ModerationSettingsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        settings._guild_values.clear()
        self.addCleanup(settings._guild_values.clear)
        gemini = patch.object(engine, "_gemini_client", object())
        gemini.start()
        self.addCleanup(gemini.stop)

    def test_pick_action_uses_server_thresholds(self):
        settings._guild_values[3] = {"mod_flag_threshold": 10, "mod_delete_threshold": 30, "quarantine_threshold": 50}
        self.assertEqual(engine.pick_action(35, 3), "delete")
        self.assertEqual(engine.pick_action(35, 4), "flag")
        self.assertEqual(engine.pick_action(55, 3), "quarantine")
        self.assertEqual(engine.pick_action(5, 3), "allow")

    async def test_moderation_off_skips_the_server(self):
        settings._guild_values[3] = {"moderation_enabled": False}
        with patch.object(engine, "evaluate_message", AsyncMock(return_value=allowed())) as evaluate:
            await engine.handle_message(SimpleNamespace(), make_message(3, "hi"))
        evaluate.assert_not_awaited()

    async def test_moderation_on_elsewhere_still_runs(self):
        settings._guild_values[3] = {"moderation_enabled": False}
        with patch.object(engine, "evaluate_message", AsyncMock(return_value=allowed())) as evaluate:
            await engine.handle_message(SimpleNamespace(), make_message(4, "hi"))
        evaluate.assert_awaited_once()

    async def test_evaluate_message_off_for_the_server(self):
        settings._guild_values[3] = {"moderation_enabled": False}
        result = await engine.evaluate_message("hi", guild_id=3)
        self.assertEqual((result.action, result.reasoning), ("allow", "moderation disabled"))

    async def test_saved_decision_is_indexed_per_server(self):
        redis = FakeRedis()
        with patch.object(engine, "_get_redis", AsyncMock(return_value=redis)):
            await engine._save_decision("abc123abc123", {"guild_id": 3, "action": "flag"})
            await engine._save_decision("def456def456", {"guild_id": 4, "action": "delete"})
            records = await engine.recent_decisions(3)
        self.assertEqual([r["id"] for r in records], ["abc123abc123"])
        self.assertEqual(records[0]["action"], "flag")

    async def ranked_after_saving(self, action):
        redis = FakeRedis()
        with patch.object(engine, "_get_redis", AsyncMock(return_value=redis)), \
                patch.object(rowdy, "client", return_value=redis):
            await engine._save_decision("abc123abc123", {
                "guild_id": 3, "author_id": 9, "author_name": "sam", "action": action, "confidence": 80,
                "category": "spam",
            })
            await asyncio.gather(*rowdy._pending)
        self.names = await rowdy.names(redis, 3)
        return rowdy.ranking(await rowdy.read_days(redis, 3, time.time()))

    async def test_rowdiness_write_does_not_hold_up_the_decision(self):
        # The text path deletes the message only after _save_decision returns.
        class SlowRedis(FakeRedis):
            async def hincrby(self, key, field, amount):
                await asyncio.sleep(10)

        # The engine's client retries for seconds when Redis is down; the write must not use it inline.
        with patch.object(engine, "_get_redis", AsyncMock(return_value=SlowRedis())), \
                patch.object(rowdy, "client", return_value=FakeRedis()):
            await asyncio.wait_for(engine._save_decision("abc123abc123", {
                "guild_id": 3, "author_id": 9, "action": "delete", "confidence": 80, "category": "spam",
            }), 1)
        for task in list(rowdy._pending):
            task.cancel()

    async def test_saved_decision_counts_toward_rowdiness(self):
        ranked = await self.ranked_after_saving("delete")
        self.assertEqual((ranked[0]["user_id"], ranked[0]["delete"]), (9, 1))
        self.assertEqual(self.names, {9: "sam"})

    async def test_missed_report_not_counted(self):
        self.assertEqual(await self.ranked_after_saving("missed"), [])

    async def test_counted_with_feedback_off(self):
        with patch.object(engine, "MOD_FEEDBACK_ENABLED", False):
            ranked = await self.ranked_after_saving("flag")
        self.assertEqual(ranked[0]["user_id"], 9)

    async def test_raid_alert_notifies(self):
        client = SimpleNamespace(get_guild=lambda guild_id: SimpleNamespace(name="The Idiot Zone"))
        with patch.object(engine, "_get_redis", AsyncMock(return_value=FakeRedis())), \
                patch.object(engine, "_post_to_log_channel", AsyncMock()), \
                patch.object(engine, "_last_global_raid_alert_at", 0.0), \
                patch.object(notify, "send") as send:
            for channel_id in (11, 12, 13):
                await engine._maybe_alert_global_raid(client, 3, channel_id)
        send.assert_called_once_with(
            "raid", f"Possible raid in The Idiot Zone: raid signals in 3 channels in the last {int(engine.GLOBAL_RAID_ALERT_WINDOW_SECONDS)}s",
        )

    async def test_quarantine_notifies(self):
        class Result:
            action, confidence, category, reasoning = "quarantine", 97.4, "threat", "direct threat"
            raid_bonus = 0
            escalating = consensus_ran = high_disagreement = False

            def __getattr__(self, name):
                return 0

        message = make_message(3, "i know where you live")
        message.guild.name = "The Idiot Zone"
        message.author.mention = "@sam"
        message.channel.mention = "#general"
        message.delete = AsyncMock()
        with patch.object(engine, "evaluate_message", AsyncMock(return_value=Result())), \
                patch.object(engine, "_get_redis", AsyncMock(return_value=FakeRedis())), \
                patch.object(engine, "_quarantine_member", AsyncMock(return_value=(True, "Roles removed."))), \
                patch.object(engine, "_post_to_log_channel", AsyncMock()), \
                patch.object(rowdy, "client", return_value=FakeRedis()), \
                patch.object(notify, "send") as send:
            await engine.handle_message(SimpleNamespace(), message)
        send.assert_called_once_with("quarantine", "sam was quarantined in The Idiot Zone (threat, 97%)")

    async def test_recent_decisions_without_redis_is_empty(self):
        with patch.object(engine, "_get_redis", AsyncMock(return_value=None)):
            self.assertEqual(await engine.recent_decisions(3), [])

    def test_explanation_uses_thresholds_saved_with_the_decision(self):
        text = engine._format_explanation({
            "action": "flag", "confidence": 15, "thresholds": {"flag": 10, "delete": 30, "quarantine": 50},
        })
        self.assertIn("flag threshold (10%)", text)
        self.assertIn("delete threshold (30%)", text)
