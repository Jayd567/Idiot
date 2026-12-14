"""What the chat handler records and reports: spam lockouts, spent budgets and spend caps.

Run from the repo root: python -m unittest
"""
import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from idiot import notify, rowdy, spend
from idiot.chat import handler, reactions, replies
from idiot.voice import replies as voice_replies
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

    async def test_cap_reply_once_per_server(self):
        capped = {3: "day", 4: "day", None: "week"}
        sent = []
        with patch.object(spend, "cap_reached", side_effect=lambda guild_id, now: capped[guild_id]), \
                patch.object(handler, "_cap_replied", set()):
            for guild_id in (3, 3, 4, None, None):
                message = mention(guild_id)
                await handler.on_message(message)
                sent += [(guild_id, call.args[0]) for call in message.reply.await_args_list]
        self.assertEqual(sent, [
            (3, "i'm out of juice for today. back tomorrow"),
            (4, "i'm out of juice for today. back tomorrow"),
            (None, "i'm out of juice for the week. back monday"),
        ])

    async def test_capped_server_doesnt_call_claude(self):
        with patch.object(spend, "cap_reached", return_value="day"), \
                patch.object(handler, "ask_claude", AsyncMock()) as ask, \
                patch.object(handler, "check_spam") as check_spam:
            await handler.on_message(mention(3))
        ask.assert_not_awaited()
        check_spam.assert_not_called()

    async def test_reaction_skipped_when_capped(self):
        message = SimpleNamespace(guild=SimpleNamespace(id=3), channel=SimpleNamespace(id=8), content="lol")
        with patch.object(spend, "cap_reached", return_value="day"), \
                patch.object(reactions.random, "random", return_value=0), \
                patch.object(reactions, "_pick_reaction_emoji") as pick:
            await reactions.maybe_react(message)
        pick.assert_not_called()

    async def test_mention_charged_to_its_server(self):
        response = SimpleNamespace(content=[SimpleNamespace(type="text", text="hi")], usage=None)
        with patch.object(replies, "create_message", return_value=response) as create:
            await replies.ask_claude("", "", "yo", [], guild_id=3)
        self.assertEqual(create.call_args.args, ("mention", 3))

    async def test_voice_reply_stops_quietly_at_the_cap(self):
        with patch.object(voice_replies, "create_message", Mock(side_effect=spend.CapReached("day"))) as create, \
                patch.object(voice_replies.log, "exception") as logged:
            self.assertIsNone(await voice_replies.ask_claude_voice(9, "sam", "hello"))
            self.assertIsNone(await voice_replies.ask_claude_voice_farewell(9, "sam"))
        self.assertEqual({call.args[:2] for call in create.call_args_list}, {("voice", 9)})
        logged.assert_not_called()

    async def test_lockout_in_dms_is_not_recorded(self):
        await handler.on_message(mention(None))
        await asyncio.sleep(0.05)
        self.assertEqual(self.redis.data, {})


if __name__ == "__main__":
    unittest.main()
