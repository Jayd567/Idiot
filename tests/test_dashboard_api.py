"""Dashboard JSON endpoints.

Run from the repo root: python -m unittest
"""
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from idiot.dashboard import api, auth, config, owner_guilds, sessions
from idiot.dashboard.config import SESSION_COOKIE
from tests.fake_redis import FakeRedis
from tests.test_dashboard_status import FakeClient, call_in

SECRET = b"s" * 32


def guild(guild_id, name, icon=None):
    return types.SimpleNamespace(id=guild_id, name=name, icon=types.SimpleNamespace(url=icon) if icon else None)


class ApiTest(AioHTTPTestCase):
    async def get_application(self):
        for patcher in (mock.patch.object(config, "OWNER_ID", 7), mock.patch.object(owner_guilds, "_guilds", None)):
            patcher.start()
            self.addCleanup(patcher.stop)

        client = FakeClient()
        client.user = types.SimpleNamespace(name="Idiot", display_avatar=types.SimpleNamespace(url="https://cdn/bot.png"))
        known = {1: guild(1, "Main", "https://cdn/1.png"), 2: guild(2, "Other")}
        client.get_guild = known.get
        client.guilds = list(known.values())

        app = web.Application(middlewares=[auth.require_owner])
        app[auth.SECRET_KEY] = SECRET
        app[api.CLIENT_KEY] = client
        app[api.REDIS_KEY] = FakeRedis()
        app[api.VOICE_SESSIONS_KEY] = {1: call_in("General"), 2: call_in("Secret")}
        app[api.STARTED_AT_KEY] = time.time()
        app[api.LOG_PATH_KEY] = Path("no/such/bot.log")
        app.add_routes(api.routes)
        return app

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # Logged in, sharing guilds 1 and 3; the bot has since left 3.
        session = sessions.new_session(7, "jay", None, (1, 3), now=time.time())
        self.client.session.cookie_jar.update_cookies({SESSION_COOKIE: sessions.encode(session, SECRET)})
        self.csrf = session.csrf

    async def test_me(self):
        data = await (await self.client.get("/api/me")).json()
        self.assertEqual(data["user"], {"id": "7", "name": "jay", "avatar_url": None})
        self.assertEqual(data["bot"], {"name": "Idiot", "avatar_url": "https://cdn/bot.png"})
        self.assertEqual(data["guilds"], [
            {"id": "1", "name": "Main", "icon_url": "https://cdn/1.png", "member": True},
            {"id": "2", "name": "Other", "icon_url": None, "member": False},
        ])
        self.assertEqual(data["csrf"], self.csrf)

    async def test_status_for_allowed_guild(self):
        data = await (await self.client.get("/api/status?guild=1")).json()
        self.assertEqual(data["call"], {"channel": "General"})
        self.assertTrue(data["redis"]["online"])

    async def test_status_for_a_server_jay_isnt_in(self):
        data = await (await self.client.get("/api/status?guild=2")).json()
        self.assertEqual(data["call"], {"channel": "Secret"})

    async def test_guild_from_allows_any_bot_server(self):
        request = types.SimpleNamespace(app=self.app)
        self.assertEqual(api.guild_from(request, "2"), 2)
        with self.assertRaises(web.HTTPBadRequest):
            api.guild_from(request, "3")  # the bot has left it

    async def test_status_ignores_unknown_servers(self):
        for query in ("?guild=3", "?guild=abc", ""):
            data = await (await self.client.get(f"/api/status{query}")).json()
            self.assertIsNone(data["call"], query)


if __name__ == "__main__":
    unittest.main()
