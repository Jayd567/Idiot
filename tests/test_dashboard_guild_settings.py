"""Dashboard endpoints for per-server settings and voice.

Run from the repo root: python -m unittest
"""
import time
import types
import unittest
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from idiot import settings
from idiot.dashboard import api, auth, config, guild_settings, sessions
from idiot.dashboard.config import SESSION_COOKIE
from idiot.voice import bridge
from tests.fake_redis import FakeRedis
from tests.test_dashboard_status import DeadRedis, FakeClient, call_in

SECRET = b"s" * 32
GUILD = 100


class GuildSettingsApiTest(AioHTTPTestCase):
    async def get_application(self):
        patcher = mock.patch.object(config, "OWNER_ID", 7)
        patcher.start()
        self.addCleanup(patcher.stop)
        settings._guild_values.clear()
        self.addCleanup(settings._guild_values.clear)

        client = FakeClient()
        client.get_guild = lambda guild_id: types.SimpleNamespace(id=guild_id) if guild_id in (GUILD, 300) else None
        self.redis = FakeRedis()
        self.voice_sessions = {}
        app = web.Application(middlewares=[auth.require_owner])
        app[auth.SECRET_KEY] = SECRET
        app[api.CLIENT_KEY] = client
        app[api.REDIS_KEY] = self.redis
        app[api.VOICE_SESSIONS_KEY] = self.voice_sessions
        app.add_routes(guild_settings.routes)
        return app

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # 200 is in the session but the bot has left it; 300 the bot is in but Jay isn't.
        session = sessions.new_session(7, "jay", None, (GUILD, 200), now=time.time())
        self.client.session.cookie_jar.update_cookies({SESSION_COOKIE: sessions.encode(session, SECRET)})
        self.csrf = session.csrf

    async def save(self, values, guild=str(GUILD)):
        return await self.client.post(
            "/api/guild-settings", json={"guild": guild, "values": values}, headers={"X-CSRF-Token": self.csrf},
        )

    async def test_get_returns_defaults_and_voices(self):
        data = await (await self.client.get(f"/api/guild-settings?guild={GUILD}")).json()
        self.assertIs(data["settings"]["chat_enabled"], True)
        self.assertIn("en-US-GuyNeural", data["tts_voices"])
        self.assertEqual(data["groups"], list(settings.GROUPS))
        self.assertEqual(data["voice"], {"in_call": False, "channel": None})

    async def test_get_shows_the_call(self):
        self.voice_sessions[GUILD] = call_in("General")
        data = await (await self.client.get(f"/api/guild-settings?guild={GUILD}")).json()
        self.assertEqual(data["voice"], {"in_call": True, "channel": "General"})

    async def test_save_and_read_back(self):
        resp = await self.save({"group_pets": False})
        self.assertEqual(resp.status, 200)
        self.assertIs((await resp.json())["settings"]["group_pets"], False)
        data = await (await self.client.get(f"/api/guild-settings?guild={GUILD}")).json()
        self.assertIs(data["settings"]["group_pets"], False)

    async def test_bad_value_is_400_with_field_errors(self):
        resp = await self.save({"mod_flag_threshold": "lots"})
        self.assertEqual(resp.status, 400)
        self.assertIn("mod_flag_threshold", (await resp.json())["errors"])

    async def test_unknown_guild_is_400(self):
        # 200 is in the session but the bot has left it.
        for guild in ("200", "999", "abc", None):
            resp = await self.save({"chat_enabled": False}, guild=guild)
            self.assertEqual(resp.status, 400, guild)
        self.assertEqual((await self.client.get("/api/guild-settings?guild=200")).status, 400)
        self.assertEqual(self.redis.data, {})

    async def test_server_jay_isnt_in_can_be_changed(self):
        self.assertEqual((await self.save({"chat_enabled": False}, guild="300")).status, 200)

    async def test_values_must_be_an_object(self):
        resp = await self.save(["chat_enabled"])
        self.assertEqual(resp.status, 400)

    async def test_save_with_redis_down_is_503(self):
        self.app[api.REDIS_KEY] = DeadRedis()
        resp = await self.save({"chat_enabled": False})
        self.assertEqual(resp.status, 503)
        self.assertIs(settings.guild_get(GUILD, "chat_enabled"), True)

    async def test_turning_voice_off_in_a_call_asks_it_to_leave(self):
        self.voice_sessions[GUILD] = call_in("General")
        resp = await self.save({"voice_enabled": False})
        self.assertEqual(resp.status, 200)
        channel, data = self.redis.published[-1]
        self.assertEqual(channel, f"voice:{GUILD}:control")
        self.assertEqual(bridge._decode_frame(data)[0]["type"], "leave")

    async def test_leave(self):
        self.voice_sessions[GUILD] = call_in("General")
        resp = await self.client.post("/api/voice/leave", json={"guild": str(GUILD)}, headers={"X-CSRF-Token": self.csrf})
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.redis.published[-1][0], f"voice:{GUILD}:control")

    async def test_leave_when_not_in_call_is_409(self):
        resp = await self.client.post("/api/voice/leave", json={"guild": str(GUILD)}, headers={"X-CSRF-Token": self.csrf})
        self.assertEqual(resp.status, 409)
