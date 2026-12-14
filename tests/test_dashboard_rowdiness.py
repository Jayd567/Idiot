"""Moderation stats and the Rowdiness page's endpoints.

Run from the repo root: python -m unittest
"""
import datetime
import time
import types
import unittest
from unittest import mock
from unittest.mock import AsyncMock

import discord
from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from idiot import rowdy
from idiot.dashboard import api, auth, config, moderation, rowdiness, sessions
from idiot.dashboard.config import SESSION_COOKIE
from idiot.moderation import engine
from tests.fake_redis import FakeRedis
from tests.test_dashboard_status import FakeClient

SECRET = b"s" * 32
GUILD = 100


class RowdinessApiTest(AioHTTPTestCase):
    async def get_application(self):
        patcher = mock.patch.object(config, "OWNER_ID", 7)
        patcher.start()
        self.addCleanup(patcher.stop)

        members = {1: types.SimpleNamespace(display_name="amogh")}
        self.guild = types.SimpleNamespace(id=GUILD, text_channels=[], get_member=members.get)
        client = FakeClient()
        client.get_guild = lambda guild_id: self.guild if guild_id == GUILD else None
        client.get_channel = lambda channel_id: None
        # Without the members intent the caches are nearly empty, as on the real bot.
        client.get_user = lambda user_id: None
        self.fetch_user = AsyncMock(side_effect=self.fake_fetch_user)
        client.fetch_user = self.fetch_user
        rowdiness._fetched_names.clear()
        self.redis = FakeRedis()
        self.reset_history = AsyncMock(return_value=True)
        for patch in (
            mock.patch.object(engine, "_get_redis", AsyncMock(return_value=self.redis)),
            mock.patch.object(engine, "reset_user_history", self.reset_history),
            mock.patch.object(rowdy, "client", return_value=self.redis),
        ):
            patch.start()
            self.addCleanup(patch.stop)

        app = web.Application(middlewares=[auth.require_owner])
        app[auth.SECRET_KEY] = SECRET
        app[api.CLIENT_KEY] = client
        app[api.REDIS_KEY] = self.redis
        app.add_routes(moderation.routes)
        app.add_routes(rowdiness.routes)
        return app

    @staticmethod
    async def fake_fetch_user(user_id):
        if user_id == 4:
            return types.SimpleNamespace(name="jules")
        raise discord.NotFound(mock.Mock(status=404), "Unknown User")

    async def asyncSetUp(self):
        await super().asyncSetUp()
        session = sessions.new_session(7, "jay", None, (GUILD,), now=time.time())
        self.client.session.cookie_jar.update_cookies({SESSION_COOKIE: sessions.encode(session, SECRET)})
        self.csrf = session.csrf
        now = time.time()
        await rowdy.record_case(self.redis, GUILD, 1, "flag", 40, "spam", now)
        await rowdy.record_case(self.redis, GUILD, 2, "delete", 80.4, "hate", now)
        await rowdy.record_case(self.redis, GUILD, 3, "quarantine", 90, "threat", now - 2 * 86400)
        await rowdy.remember_name(self.redis, GUILD, 2, "riley")

    async def get(self, path):
        resp = await self.client.get(path)
        return resp.status, await resp.json()

    async def reset(self, user_id):
        resp = await self.client.post(
            "/api/rowdiness/reset", json={"guild": str(GUILD), "user_id": user_id}, headers={"X-CSRF-Token": self.csrf},
        )
        return resp.status

    async def test_stats_shape(self):
        status, body = await self.get(f"/api/moderation/stats?guild={GUILD}")
        self.assertEqual(status, 200)
        self.assertFalse(body["redis_offline"])
        self.assertEqual(len(body["daily"]), 30)
        self.assertEqual(body["daily"][-1]["day"], datetime.date.today().isoformat())
        self.assertEqual(body["today"], {"flag": 1, "delete": 1, "quarantine": 0})
        self.assertEqual([entry["category"] for entry in body["categories"]], ["hate", "spam", "threat"])

    async def test_ranking_names_and_order(self):
        status, body = await self.get(f"/api/rowdiness?guild={GUILD}")
        self.assertEqual(status, 200)
        self.assertEqual(
            [(user["id"], user["name"], user["score"]) for user in body["users"]],
            [("3", "Unknown user", 270), ("2", "riley", 161), ("1", "amogh", 40)],
        )
        self.assertEqual(body["users"][0]["quarantine"], 1)

    async def test_name_fetched_once_when_not_saved(self):
        await rowdy.record_case(self.redis, GUILD, 4, "flag", 10, "spam", time.time())
        for _ in range(2):
            _, body = await self.get(f"/api/rowdiness?guild={GUILD}")
        self.assertEqual(body["users"][-1]["name"], "jules")
        self.assertEqual(sorted(call.args[0] for call in self.fetch_user.await_args_list), [3, 4])

    async def test_unknown_user_named_and_resettable(self):
        self.assertEqual(await self.reset("3"), 200)
        _, body = await self.get(f"/api/rowdiness?guild={GUILD}")
        self.assertEqual([user["id"] for user in body["users"]], ["2", "1"])

    async def test_reset_forgets_and_clears_history(self):
        self.assertEqual(await self.reset("2"), 200)
        self.reset_history.assert_awaited_once_with(2)
        _, stats = await self.get(f"/api/moderation/stats?guild={GUILD}")
        self.assertEqual(stats["today"]["delete"], 1)

    async def test_reset_rejects_bad_user(self):
        for user_id in ("abc", "", None, 5):
            self.assertEqual(await self.reset(user_id), 400)

    async def test_reset_when_history_is_unreachable_is_503(self):
        self.reset_history.return_value = None
        self.assertEqual(await self.reset("2"), 503)

    async def test_user_cases_filtered_by_author(self):
        await engine._save_decision("aaaaaaaaaaaa", {"guild_id": GUILD, "author_id": 1, "action": "flag", "content": "x"})
        await engine._save_decision("bbbbbbbbbbbb", {"guild_id": GUILD, "author_id": 2, "action": "flag", "content": "y"})
        status, body = await self.get(f"/api/rowdiness/user?guild={GUILD}&user=1")
        self.assertEqual(status, 200)
        self.assertEqual([case["id"] for case in body["cases"]], ["aaaaaaaaaaaa"])
        self.assertEqual(body["cases"][0]["content"], "x")

    async def test_redis_down_is_marked_offline(self):
        self.redis.hgetall = AsyncMock(side_effect=ConnectionError("down"))
        self.redis.hdel = AsyncMock(side_effect=ConnectionError("down"))
        _, stats = await self.get(f"/api/moderation/stats?guild={GUILD}")
        self.assertEqual(stats, {"redis_offline": True, "daily": None, "categories": None, "today": None})
        _, ranking = await self.get(f"/api/rowdiness?guild={GUILD}")
        self.assertEqual(ranking, {"redis_offline": True, "users": []})
        self.assertEqual(await self.reset("2"), 503)

    async def test_unknown_guild_is_400(self):
        for path in ("/api/moderation/stats?guild=999", "/api/rowdiness?guild=999", "/api/rowdiness/user?guild=999&user=1"):
            status, _ = await self.get(path)
            self.assertEqual(status, 400, path)


if __name__ == "__main__":
    unittest.main()
