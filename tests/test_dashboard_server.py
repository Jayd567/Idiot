"""Starting the dashboard, and the headers every response gets.

Run from the repo root: python -m unittest
"""
import importlib
import os
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import AioHTTPTestCase

from idiot.dashboard import config, server
from idiot.dashboard.status import collect_status
from idiot.redis_client import quick_redis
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


    async def test_requests_are_not_logged(self):
        # The page polls every 5 s; logging each request buries the bot's own lines.
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.multiple(config, CLIENT_SECRET="s", OWNER_ID=7, PORT=closed_port(),
                                    SECRET_PATH=Path(d) / "secret"), \
                mock.patch.object(server.web, "AppRunner", wraps=server.web.AppRunner) as runner:
            await server.start(bot())
        self.addAsyncCleanup(server._runner.cleanup)
        self.assertIsNone(runner.call_args.kwargs.get("access_log", "logged"))


def closed_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class BadSettingsTest(unittest.IsolatedAsyncioTestCase):
    def reload_config_with(self, env):
        with mock.patch.dict(os.environ, env):
            importlib.reload(config)
        self.addCleanup(importlib.reload, config)

    async def test_bad_numbers_in_env_dont_crash_the_import(self):
        self.reload_config_with({"DASHBOARD_PORT": "80a", "DASHBOARD_OWNER_ID": "@jay"})
        self.assertEqual((config.PORT, config.OWNER_ID), (None, None))

    async def test_bad_port_logs_and_returns(self):
        self.reload_config_with({"DASHBOARD_PORT": "80a", "DASHBOARD_OWNER_ID": "7", "DISCORD_CLIENT_SECRET": "s"})
        with self.assertLogs("claude-bot", "WARNING") as logs:
            await server.start(bot())
        self.assertIn("DASHBOARD_PORT", logs.output[0])

    async def test_unreadable_secret_logs_and_returns(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.multiple(config, CLIENT_SECRET="s", OWNER_ID=7, PORT=closed_port(), SECRET_PATH=Path(d)), \
                self.assertLogs("claude-bot", "WARNING") as logs:
            await server.start(bot())
        self.assertIn("Dashboard off", logs.output[0])

    async def test_bad_redis_url_logs_and_returns(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.multiple(config, CLIENT_SECRET="s", OWNER_ID=7, PORT=closed_port(),
                                    SECRET_PATH=Path(d) / "secret"), \
                mock.patch.dict(os.environ, {"REDIS_URL": "nope://x"}), \
                self.assertLogs("claude-bot", "WARNING") as logs:
            await server.start(bot())
        self.assertIn("Dashboard off", logs.output[0])

    async def test_redis_down_fails_fast(self):
        redis = quick_redis(f"redis://127.0.0.1:{closed_port()}")
        started = time.monotonic()
        status = await collect_status(bot(), redis, {}, None, 0.0, Path("no/such.log"), time.time())
        self.assertFalse(status["redis"]["online"])
        self.assertLess(time.monotonic() - started, 2)


class AppTest(AioHTTPTestCase):
    async def get_application(self):
        return server.build_app(bot(), FakeRedis(), FakeOAuth(), b"s" * 32, 0.0, Path("no/such/bot.log"))

    async def test_static_is_public_and_has_csp(self):
        resp = await self.client.get("/static/app.css")
        self.assertEqual(resp.status, 200)
        self.assertIn("default-src 'self'", resp.headers["Content-Security-Policy"])
        self.assertEqual(resp.headers["X-Content-Type-Options"], "nosniff")

    async def test_favicon_is_public_and_empty(self):
        resp = await self.client.get("/favicon.ico", allow_redirects=False)
        self.assertEqual(resp.status, 204)

    async def test_home_needs_login(self):
        resp = await self.client.get("/", allow_redirects=False)
        self.assertEqual((resp.status, resp.headers["Location"]), (302, "/login"))
        self.assertIn("Content-Security-Policy", resp.headers)


if __name__ == "__main__":
    unittest.main()
