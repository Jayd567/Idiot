"""Dashboard spending endpoints.

Run from the repo root: python -m unittest
"""
import time
import types
import unittest
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from idiot import settings, spend
from idiot.chat import budget
from idiot.dashboard import api, auth, config, sessions, spending
from idiot.dashboard.config import SESSION_COOKIE
from tests.fake_redis import FakeRedis
from tests.test_dashboard_status import DeadRedis, FakeClient

SECRET = b"s" * 32
USERS = {1: "alice", 2: "bob"}


class SpendingTest(AioHTTPTestCase):
    async def get_application(self):
        patcher = mock.patch.object(config, "OWNER_ID", 7)
        patcher.start()
        self.addCleanup(patcher.stop)
        for state in (settings._values, spend._pending, spend._server_pending, spend._flushed, spend._server_flushed,
                      budget._mention_spend,
                      budget._recent_mentions, budget._spam_lockout_until):
            state.clear()
            self.addCleanup(state.clear)

        client = FakeClient()
        client.get_user = lambda uid: types.SimpleNamespace(global_name=None, name=USERS[uid]) if uid in USERS else None
        client.get_guild = lambda guild_id: types.SimpleNamespace(name="Main") if guild_id == 3 else None
        app = web.Application(middlewares=[auth.require_owner])
        app[auth.SECRET_KEY] = SECRET
        app[api.CLIENT_KEY] = client
        app[api.REDIS_KEY] = FakeRedis()
        app.add_routes(spending.routes)
        return app

    async def asyncSetUp(self):
        await super().asyncSetUp()
        session = sessions.new_session(7, "jay", None, (), now=time.time())
        self.client.session.cookie_jar.update_cookies({SESSION_COOKIE: sessions.encode(session, SECRET)})
        self.csrf = session.csrf

    async def post(self, path, body):
        return await self.client.post(path, json=body, headers={"X-CSRF-Token": self.csrf})

    async def test_spending_shape(self):
        budget.record_mention_spend(1, 0.04)
        budget.record_mention_spend(2, 0.01)
        budget._spam_lockout_until[2] = time.time() + 600
        spend.record("voice", 0.5)
        data = await (await self.client.get("/api/spending")).json()
        self.assertEqual([u["id"] for u in data["users"]], ["1", "2"])
        self.assertEqual(data["users"][0], {"id": "1", "name": "alice", "spent": 0.04, "exempt": False})
        self.assertEqual([(l["id"], l["name"]) for l in data["lockouts"]], [("2", "bob")])
        self.assertEqual((len(data["hourly"]), len(data["daily"])), (24, 30))
        self.assertEqual((data["this_hour"], data["today"]), (0.5, 0.5))
        self.assertEqual(data["settings"]["mention_spam_max"], settings.get("mention_spam_max"))
        self.assertFalse(data["redis_offline"])

    async def test_week_and_servers_today(self):
        with mock.patch.object(spend, "_totals", spend.Totals()):
            spend.record("mention", 0.25, guild_id=3)
            spend.record("voice", 0.5, guild_id=4)
            spend.record("mention", 0.1)
            data = await (await self.client.get("/api/spending")).json()
        self.assertAlmostEqual(data["week"], 0.85)
        self.assertEqual(data["servers_today"], [
            {"id": "4", "name": "Unknown server", "spent": 0.5},
            {"id": "3", "name": "Main", "spent": 0.25},
        ])
        self.assertEqual((data["settings"]["daily_server_cap_usd"], data["settings"]["weekly_cap_usd"]), (1.0, 4.0))

    async def test_weekly_below_daily_is_400(self):
        resp = await self.post("/api/spending/settings", {"daily_server_cap_usd": 3, "weekly_cap_usd": 2})
        self.assertEqual(resp.status, 400)
        self.assertEqual((await resp.json())["errors"], {"weekly_cap_usd": "Must be at least the daily cap per server"})

    async def test_unknown_user_name(self):
        budget.record_mention_spend(55, 0.01)
        data = await (await self.client.get("/api/spending")).json()
        self.assertEqual(data["users"][0]["name"], "Unknown user")

    async def test_redis_down_still_answers(self):
        self.app[api.REDIS_KEY] = DeadRedis()
        spend.record("mention", 0.2)
        data = await (await self.client.get("/api/spending")).json()
        self.assertIsNone(data["hourly"])
        self.assertIsNone(data["daily"])
        self.assertTrue(data["redis_offline"])
        self.assertEqual((data["this_hour"], data["today"]), (0.2, 0.2))

    async def test_save_settings(self):
        resp = await self.post("/api/spending/settings", {"mention_spam_max": 7, "mention_budget_exempt_user_ids": ["12"]})
        self.assertEqual(resp.status, 200)
        self.assertEqual(settings.get("mention_spam_max"), 7)
        self.assertEqual((await resp.json())["settings"]["mention_budget_exempt_user_ids"], ["12"])

    async def test_bad_settings_are_400(self):
        resp = await self.post("/api/spending/settings", {"mention_hourly_budget_usd": "lots"})
        self.assertEqual(resp.status, 400)
        self.assertIn("mention_hourly_budget_usd", (await resp.json())["errors"])

    async def test_settings_with_redis_down_are_503(self):
        self.app[api.REDIS_KEY] = DeadRedis()
        self.assertEqual((await self.post("/api/spending/settings", {"mention_spam_max": 7})).status, 503)
        self.assertEqual(settings.get("mention_spam_max"), settings.FIELDS["mention_spam_max"].default)

    async def test_unlock_and_reset(self):
        budget._spam_lockout_until[2] = time.time() + 600
        budget.record_mention_spend(2, 0.05)
        self.assertEqual((await self.post("/api/spending/unlock", {"user_id": "2"})).status, 200)
        self.assertEqual((await self.post("/api/spending/reset", {"user_id": "2"})).status, 200)
        self.assertEqual((budget.active_lockouts(), budget.mention_spend_this_hour()), ({}, {}))

    async def test_unlock_unknown_user_is_fine(self):
        self.assertEqual((await self.post("/api/spending/unlock", {"user_id": "999"})).status, 200)

    async def test_bad_user_id_is_400(self):
        for body in ({"user_id": "abc"}, {"user_id": 12}, {}):
            self.assertEqual((await self.post("/api/spending/reset", body)).status, 400, body)

    async def test_body_that_is_not_json_is_400(self):
        resp = await self.client.post("/api/spending/settings", data="nope", headers={"X-CSRF-Token": self.csrf})
        self.assertEqual(resp.status, 400)

    async def test_settings_body_must_be_an_object(self):
        self.assertEqual((await self.post("/api/spending/settings", [1, 2])).status, 400)


if __name__ == "__main__":
    unittest.main()
