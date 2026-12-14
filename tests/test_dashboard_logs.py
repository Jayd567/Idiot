"""The Logs page's endpoint.

Run from the repo root: python -m unittest
"""
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from idiot.dashboard import api, auth, config, logs, sessions
from idiot.dashboard.config import SESSION_COOKIE

SECRET = b"s" * 32


class LogsApiTest(AioHTTPTestCase):
    async def get_application(self):
        patcher = mock.patch.object(config, "OWNER_ID", 7)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        bot_log = Path(self.dir.name) / "bot.log"
        bot_log.write_text("2026-12-13 16:00:00,001 WARNING  claude-bot: Redis unavailable\n", encoding="utf-8")

        app = web.Application(middlewares=[auth.require_owner])
        app[auth.SECRET_KEY] = SECRET
        app[api.LOG_PATH_KEY] = bot_log
        app[api.VOICE_LOG_PATH_KEY] = Path(self.dir.name) / "idiot-voice.log"
        app.add_routes(logs.routes)
        return app

    async def asyncSetUp(self):
        await super().asyncSetUp()
        session = sessions.new_session(7, "jay", None, (), now=time.time())
        self.client.session.cookie_jar.update_cookies({SESSION_COOKIE: sessions.encode(session, SECRET)})

    async def test_logs_endpoint_sources(self):
        resp = await self.client.get("/api/logs?source=bot")
        self.assertEqual(resp.status, 200)
        body = await resp.json()
        self.assertTrue(body["found"])
        self.assertEqual(body["lines"], [{
            "time": "2026-12-13 16:00:00", "level": "WARNING", "source": "claude-bot", "message": "Redis unavailable",
        }])

        resp = await self.client.get("/api/logs?source=voice")
        self.assertEqual(await resp.json(), {"lines": [], "found": False})

    async def test_unknown_source_is_400(self):
        for query in ("?source=../../etc/passwd", ""):
            resp = await self.client.get(f"/api/logs{query}")
            self.assertEqual(resp.status, 400)


if __name__ == "__main__":
    unittest.main()
