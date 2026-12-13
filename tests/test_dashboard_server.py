"""Starting the dashboard, and the headers every response gets.

Run from the repo root: python -m unittest
"""
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import AioHTTPTestCase

from idiot.dashboard import config, server
from tests.fake_redis import FakeRedis
from tests.test_dashboard_auth import FakeOAuth
from tests.test_dashboard_status import FakeClient


def bot():
    client = FakeClient()
    client.application_id = 123
    return client


class StartTest(unittest.IsolatedAsyncioTestCase):
    async def test_missing_secret_logs_and_returns(self):
        with mock.patch.object(config, "CLIENT_SECRET", None), self.assertLogs("claude-bot", "WARNING") as logs:
            await server.start(bot())
        self.assertIn("DISCORD_CLIENT_SECRET", logs.output[0])

    async def test_missing_owner_logs_and_returns(self):
        with mock.patch.multiple(config, CLIENT_SECRET="s", OWNER_ID=None), \
                self.assertLogs("claude-bot", "WARNING") as logs:
            await server.start(bot())
        self.assertIn("DASHBOARD_OWNER_ID", logs.output[0])

    async def test_port_in_use_logs_and_returns(self):
        blocker = socket.socket()
        self.addCleanup(blocker.close)
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.multiple(config, CLIENT_SECRET="s", OWNER_ID=7, PORT=blocker.getsockname()[1],
                                    SECRET_PATH=Path(d) / "secret"), \
                self.assertLogs("claude-bot", "WARNING") as logs:
            await server.start(bot())
        self.assertIn("in use", logs.output[0])


class AppTest(AioHTTPTestCase):
    async def get_application(self):
        return server.build_app(bot(), FakeRedis(), FakeOAuth(), b"s" * 32, 0.0, Path("no/such/bot.log"))

    async def test_static_is_public_and_has_csp(self):
        resp = await self.client.get("/static/app.css")
        self.assertEqual(resp.status, 200)
        self.assertIn("default-src 'self'", resp.headers["Content-Security-Policy"])
        self.assertEqual(resp.headers["X-Content-Type-Options"], "nosniff")

    async def test_home_needs_login(self):
        resp = await self.client.get("/", allow_redirects=False)
        self.assertEqual((resp.status, resp.headers["Location"]), (302, "/login"))
        self.assertIn("Content-Security-Policy", resp.headers)


if __name__ == "__main__":
    unittest.main()
