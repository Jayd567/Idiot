"""The Servers page's endpoint: overall totals, each server, and servers to add Idiot to.

Run from the repo root: python -m unittest
"""
import time
import types
import unittest
from unittest import mock
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from idiot import rowdy, settings
from idiot.dashboard import api, auth, config, owner_guilds, servers, sessions
from idiot.dashboard.config import SESSION_COOKIE
from tests.fake_redis import FakeRedis
from tests.test_dashboard_status import call_in

SECRET = b"s" * 32


def server(guild_id, name, members, icon=None):
    return types.SimpleNamespace(
        id=guild_id, name=name, member_count=members, icon=types.SimpleNamespace(url=icon) if icon else None,
    )


class ServersApiTest(AioHTTPTestCase):
    async def get_application(self):
        for patch in (
            mock.patch.object(config, "OWNER_ID", 7),
            mock.patch.object(owner_guilds, "_guilds", None),
            mock.patch.dict(settings._guild_values, clear=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.redis = FakeRedis()
        self.bot_guilds = [server(1, "Main", 40, "https://cdn/1.png"), server(2, "Friends", 12)]
        client = types.SimpleNamespace(application_id=555, guilds=self.bot_guilds)
        client.get_guild = lambda guild_id: next((g for g in client.guilds if g.id == guild_id), None)
        app = web.Application(middlewares=[auth.require_owner])
        app[auth.SECRET_KEY] = SECRET
        app[api.CLIENT_KEY] = client
        app[api.REDIS_KEY] = self.redis
        app[api.VOICE_SESSIONS_KEY] = {1: call_in("General")}
        app.add_routes(servers.routes)
        return app

    async def asyncSetUp(self):
        await super().asyncSetUp()
        session = sessions.new_session(7, "jay", None, (1,), now=time.time())
        self.client.session.cookie_jar.update_cookies({SESSION_COOKIE: sessions.encode(session, SECRET)})
        await owner_guilds.save(self.redis, [
            {"id": 1, "name": "Main", "icon": None, "can_manage": True},
            {"id": 3, "name": "Zoo", "icon": "abc", "can_manage": True},
            {"id": 4, "name": "Art club", "icon": None, "can_manage": True},
            {"id": 5, "name": "Big server", "icon": None, "can_manage": False},
        ])
        now = time.time()
        await rowdy.record_case(self.redis, 1, 10, "flag", 40, "spam", now)
        await rowdy.record_case(self.redis, 1, 11, "delete", 80, "hate", now)
        await rowdy.record_case(self.redis, 1, 12, "allow", 5, "none", now)
        await rowdy.record_case(self.redis, 2, 13, "quarantine", 90, "threat", now - 2 * 86400)

    async def body(self):
        resp = await self.client.get("/api/servers")
        self.assertEqual(resp.status, 200)
        return await resp.json()

    async def test_overall_totals(self):
        self.assertEqual((await self.body())["overall"], {"servers": 2, "members": 52, "flags_today": 2, "calls": 1})

    async def test_servers_sorted_by_name(self):
        self.assertEqual([s["name"] for s in (await self.body())["servers"]], ["Friends", "Main"])

    async def test_member_flag(self):
        listed = {s["id"]: s for s in (await self.body())["servers"]}
        self.assertEqual((listed["1"]["member"], listed["2"]["member"]), (True, False))
        self.assertEqual((listed["1"]["icon_url"], listed["1"]["members"]), ("https://cdn/1.png", 40))

    async def test_flags_today_per_server(self):
        listed = {s["id"]: s for s in (await self.body())["servers"]}
        self.assertEqual((listed["1"]["flags_today"], listed["2"]["flags_today"]), (2, 0))

    async def test_call_and_settings_shown(self):
        await settings.save_guild(self.redis, 2, {"chat_enabled": False})
        listed = {s["id"]: s for s in (await self.body())["servers"]}
        self.assertEqual((listed["1"]["call"], listed["2"]["call"]), ("General", None))
        self.assertFalse(listed["2"]["settings"]["chat_enabled"])
        self.assertTrue(listed["1"]["settings"]["chat_enabled"])

    async def test_can_add_excludes_joined_and_unmanaged(self):
        can_add = (await self.body())["can_add"]
        self.assertEqual([(g["id"], g["name"]) for g in can_add], [("4", "Art club"), ("3", "Zoo")])
        self.assertEqual(can_add[1]["icon_url"], "https://cdn.discordapp.com/icons/3/abc.png?size=64")
        self.assertIsNone(can_add[0]["icon_url"])

    async def test_invite_url(self):
        url = (await self.body())["can_add"][0]["invite_url"]
        parts = urlparse(url)
        self.assertEqual(f"{parts.scheme}://{parts.netloc}{parts.path}", "https://discord.com/oauth2/authorize")
        self.assertEqual(parse_qs(parts.query), {
            "client_id": ["555"],
            "scope": ["bot applications.commands"],
            "permissions": [str(servers.INVITE_PERMISSIONS.value)],
            "guild_id": ["4"],
            "disable_guild_select": ["true"],
        })

    def test_invite_permissions_are_what_idiot_uses(self):
        allowed = {name for name, on in servers.INVITE_PERMISSIONS if on}
        # discord.py lists View Channels under its old name, read_messages.
        self.assertEqual(allowed, {
            "read_messages", "send_messages", "send_messages_in_threads", "embed_links", "attach_files",
            "read_message_history", "add_reactions", "manage_messages", "manage_roles", "manage_channels",
            "moderate_members", "ban_members", "connect", "speak", "use_voice_activation",
        })

    async def test_unknown_list_is_null(self):
        owner_guilds._guilds = None
        await self.redis.delete(owner_guilds.KEY)
        self.assertIsNone((await self.body())["can_add"])

    async def test_redis_down_flags_are_null(self):
        self.redis.hgetall = AsyncMock(side_effect=ConnectionError("down"))
        body = await self.body()
        self.assertIsNone(body["overall"]["flags_today"])
        self.assertEqual({s["flags_today"] for s in body["servers"]}, {None})
        self.assertEqual(len(body["can_add"]), 2)  # still known from memory


if __name__ == "__main__":
    unittest.main()
