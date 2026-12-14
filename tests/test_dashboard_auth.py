"""Dashboard login: Discord OAuth, owner check, CSRF.

Run from the repo root: python -m unittest
"""
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from idiot.dashboard import auth, config, sessions
from idiot.dashboard.config import SESSION_COOKIE
from idiot.dashboard.oauth import OAuthError

SECRET = b"s" * 32


class FakeOAuth:
    client_id = 123

    def __init__(self):
        self.user = {"id": "7", "username": "jay", "global_name": None, "avatar": None}
        self.fail = False

    async def exchange_code(self, code):
        if self.fail:
            raise OAuthError("down")
        return "token"

    async def fetch_user(self, token):
        return self.user

    async def fetch_guilds(self, token):
        return [
            {"id": 2, "name": "Shared", "icon": None, "can_manage": True},
            {"id": 3, "name": "Not yet", "icon": "abc", "can_manage": True},
        ]


class AuthTest(AioHTTPTestCase):
    async def get_application(self):
        patcher = mock.patch.object(config, "OWNER_ID", 7)
        patcher.start()
        self.addCleanup(patcher.stop)

        async def home(request):
            return web.Response(text="home")

        async def ok(request):
            return web.json_response({})

        self.fake_oauth = FakeOAuth()
        app = web.Application(middlewares=[auth.require_owner])
        app[auth.SECRET_KEY] = SECRET
        app[auth.OAUTH_KEY] = self.fake_oauth
        app[auth.BOT_GUILDS_KEY] = lambda: {1, 2}
        self.saved_guilds = []
        async def save_guilds(guilds):
            self.saved_guilds.append(guilds)
        app[auth.SAVE_OWNER_GUILDS_KEY] = save_guilds
        app.add_routes(auth.routes)
        app.router.add_get("/", home)
        app.router.add_get("/api/ping", ok)
        app.router.add_post("/api/echo", ok)
        return app

    async def login_response(self):
        resp = await self.client.get("/login", allow_redirects=False)
        state = parse_qs(urlparse(resp.headers["Location"]).query)["state"][0]
        return await self.client.get(f"/auth/callback?code=c&state={state}", allow_redirects=False)

    async def login(self):
        resp = await self.login_response()
        return sessions.decode(resp.cookies[SESSION_COOKIE].value, SECRET, now=0)

    async def test_page_redirects_when_logged_out(self):
        resp = await self.client.get("/", allow_redirects=False)
        self.assertEqual((resp.status, resp.headers["Location"]), (302, "/login"))

    async def test_api_401_when_logged_out(self):
        self.assertEqual((await self.client.get("/api/ping")).status, 401)

    async def test_login_sets_state_and_redirects_to_discord(self):
        resp = await self.client.get("/login", allow_redirects=False)
        self.assertTrue(resp.headers["Location"].startswith("https://discord.com/oauth2/authorize?"))
        self.assertIn("oauth_state", resp.cookies)

    async def test_callback_rejects_wrong_state(self):
        await self.client.get("/login", allow_redirects=False)
        resp = await self.client.get("/auth/callback?code=c&state=wrong", allow_redirects=False)
        self.assertEqual(resp.status, 400)
        self.assertNotIn(SESSION_COOKIE, resp.cookies)

    async def test_callback_cancelled(self):
        resp = await self.client.get("/auth/callback?error=access_denied", allow_redirects=False)
        self.assertEqual(resp.status, 400)

    async def test_owner_logs_in_and_gets_shared_guilds(self):
        session = await self.login()
        self.assertEqual((session.user_id, session.guild_ids), (7, (2,)))
        self.assertEqual((await self.client.get("/")).status, 200)

    async def test_login_saves_owner_guilds(self):
        await self.login()
        self.assertEqual([[g["id"] for g in guilds] for guilds in self.saved_guilds], [[2, 3]])

    async def test_someone_else_is_refused(self):
        self.fake_oauth.user = {"id": "8", "username": "amogh", "global_name": None, "avatar": None}
        resp = await self.login_response()
        self.assertEqual(resp.status, 403)
        self.assertNotIn(SESSION_COOKIE, resp.cookies)

    async def test_post_needs_csrf(self):
        session = await self.login()
        self.assertEqual((await self.client.post("/api/echo")).status, 403)
        resp = await self.client.post("/api/echo", headers={"X-CSRF-Token": session.csrf})
        self.assertEqual(resp.status, 200)

    async def test_cookie_for_old_owner_is_refused(self):
        await self.login()
        with mock.patch.object(config, "OWNER_ID", 99):
            self.assertEqual((await self.client.get("/api/ping")).status, 401)

    async def test_discord_failure(self):
        self.fake_oauth.fail = True
        self.assertEqual((await self.login_response()).status, 502)


if __name__ == "__main__":
    unittest.main()
