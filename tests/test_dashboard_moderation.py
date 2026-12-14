"""Dashboard endpoints for the Moderation page.

Run from the repo root: python -m unittest
"""
import time
import types
import unittest
from unittest import mock
from unittest.mock import AsyncMock

import discord
from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from idiot.dashboard import api, auth, config, moderation, sessions
from idiot.dashboard.config import SESSION_COOKIE
from idiot.moderation import engine
from tests.fake_redis import FakeRedis
from tests.test_dashboard_status import FakeClient

SECRET = b"s" * 32
GUILD = 100


def text_channel(channel_id, name):
    return types.SimpleNamespace(id=channel_id, name=name, overwrites_for=lambda role: discord.PermissionOverwrite())


class ModerationApiTest(AioHTTPTestCase):
    async def get_application(self):
        patcher = mock.patch.object(config, "OWNER_ID", 7)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.channels = [text_channel(11, "general"), text_channel(12, "mod-log")]
        self.guild = types.SimpleNamespace(id=GUILD, text_channels=self.channels, default_role=object())
        client = FakeClient()
        client.get_guild = lambda guild_id: self.guild if guild_id == GUILD else None
        client.get_channel = lambda channel_id: next((c for c in self.channels if c.id == channel_id), None)
        self.redis = FakeRedis()
        for patch in (
            mock.patch.object(engine, "_get_redis", AsyncMock(return_value=self.redis)),
            mock.patch.object(engine, "MODERATION_LOG_CHANNEL_ID", 12),
        ):
            patch.start()
            self.addCleanup(patch.stop)

        app = web.Application(middlewares=[auth.require_owner])
        app[auth.SECRET_KEY] = SECRET
        app[api.CLIENT_KEY] = client
        app[api.REDIS_KEY] = self.redis
        app.add_routes(moderation.routes)
        return app

    async def asyncSetUp(self):
        await super().asyncSetUp()
        session = sessions.new_session(7, "jay", None, (GUILD,), now=time.time())
        self.client.session.cookie_jar.update_cookies({SESSION_COOKIE: sessions.encode(session, SECRET)})
        self.csrf = session.csrf

    async def post(self, path, body):
        return await self.client.post(path, json=body, headers={"X-CSRF-Token": self.csrf})

    async def save_case(self, decision_id, guild_id, **fields):
        record = {"guild_id": guild_id, "action": "flag", "confidence": 42.0, "category": "harassment",
                  "reasoning": "rude", "author_name": "sam", "channel_id": 11, "content": "you stink", **fields}
        await engine._save_decision(decision_id, record)

    async def test_cases_only_from_this_server(self):
        await self.save_case("aaaaaaaaaaaa", GUILD)
        await self.save_case("bbbbbbbbbbbb", 999)
        data = await (await self.client.get(f"/api/moderation?guild={GUILD}")).json()
        self.assertEqual([c["id"] for c in data["cases"]], ["aaaaaaaaaaaa"])
        case = data["cases"][0]
        self.assertEqual((case["channel_name"], case["author_name"], case["outcome"]), ("general", "sam", None))

    async def test_page_data(self):
        data = await (await self.client.get(f"/api/moderation?guild={GUILD}")).json()
        self.assertEqual(data["log_channel"], {"id": "12", "name": "mod-log"})
        self.assertEqual(data["channels"], [{"id": "11", "name": "general"}, {"id": "12", "name": "mod-log"}])
        self.assertEqual(data["lockdown"], {"locked": 0, "total": 2})

    async def test_feedback_labels_the_decision(self):
        with mock.patch.object(engine, "_label_decision", AsyncMock(return_value=(True, {}))) as label:
            resp = await self.post("/api/moderation/feedback", {"decision_id": "aaaaaaaaaaaa", "outcome": "false_positive"})
        self.assertEqual(resp.status, 200)
        label.assert_awaited_once_with("aaaaaaaaaaaa", "false_positive", 7, "jay (dashboard)")

    async def test_feedback_on_an_expired_case_is_404(self):
        with mock.patch.object(engine, "_label_decision", AsyncMock(return_value=(False, None))):
            resp = await self.post("/api/moderation/feedback", {"decision_id": "aaaaaaaaaaaa", "outcome": "confirmed"})
        self.assertEqual(resp.status, 404)

    async def test_feedback_rejects_other_outcomes(self):
        for body in ({"decision_id": "aaaaaaaaaaaa", "outcome": "false_negative"},
                     {"decision_id": "../etc", "outcome": "confirmed"}):
            self.assertEqual((await self.post("/api/moderation/feedback", body)).status, 400)

    async def test_log_channel_must_be_in_the_server(self):
        with mock.patch.object(engine, "set_log_channel") as set_channel:
            bad = await self.post("/api/moderation/log-channel", {"guild": str(GUILD), "channel_id": "555"})
            good = await self.post("/api/moderation/log-channel", {"guild": str(GUILD), "channel_id": "11"})
        self.assertEqual((bad.status, good.status), (400, 200))
        set_channel.assert_called_once_with(11)

    async def test_lockdown_reports_changed_and_failed(self):
        with mock.patch.object(moderation, "set_locked", AsyncMock(return_value=(1, 1))) as set_locked, \
             mock.patch.object(engine, "post_mod_alert", AsyncMock()) as alert:
            resp = await self.post("/api/moderation/lockdown", {"guild": str(GUILD), "action": "lock"})
        self.assertEqual(await resp.json(), {"changed": 1, "failed": 1})
        self.assertIs(set_locked.await_args.args[1], True)
        alert.assert_awaited_once()

    async def test_lockdown_needs_lock_or_unlock(self):
        resp = await self.post("/api/moderation/lockdown", {"guild": str(GUILD), "action": "nuke"})
        self.assertEqual(resp.status, 400)
