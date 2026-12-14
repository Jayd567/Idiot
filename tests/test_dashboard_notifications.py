"""The bell and the Notifications page's endpoints.

Run from the repo root: python -m unittest
"""
import json
import time
import unittest
from unittest import mock
from unittest.mock import AsyncMock

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from idiot import notify, settings
from idiot.dashboard import api, auth, config, notifications, sessions
from idiot.dashboard.config import SESSION_COOKIE
from tests.fake_redis import FakeRedis

SECRET = b"s" * 32


class NotificationsApiTest(AioHTTPTestCase):
    async def get_application(self):
        for patch in (mock.patch.object(config, "OWNER_ID", 7), mock.patch.dict(settings._values, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.redis = FakeRedis()
        app = web.Application(middlewares=[auth.require_owner])
        app[auth.SECRET_KEY] = SECRET
        app[api.REDIS_KEY] = self.redis
        app.add_routes(notifications.routes)
        return app

    async def asyncSetUp(self):
        await super().asyncSetUp()
        session = sessions.new_session(7, "jay", None, (), now=time.time())
        self.client.session.cookie_jar.update_cookies({SESSION_COOKIE: sessions.encode(session, SECRET)})
        self.csrf = session.csrf
        now = time.time()
        for i, (kind, text) in enumerate([("raid", "old raid"), ("quarantine", "sam was quarantined")]):
            item = {"id": f"{i:012d}", "kind": kind, "text": text, "at": now - 100 + i * 50}
            await self.redis.lpush(notify.KEY, json.dumps(item))
        await notify.mark_read(self.redis, now - 75)

    async def get(self, path):
        resp = await self.client.get(path)
        return resp.status, await resp.json()

    async def post(self, path, body):
        resp = await self.client.post(path, json=body, headers={"X-CSRF-Token": self.csrf})
        return resp.status, await resp.json()

    async def test_list_marks_unread(self):
        status, body = await self.get("/api/notifications")
        self.assertEqual(status, 200)
        self.assertFalse(body["redis_offline"])
        self.assertEqual(
            [(item["text"], item["label"], item["unread"]) for item in body["items"]],
            [("sam was quarantined", "Quarantine", True), ("old raid", "Raid alert", False)],
        )
        self.assertEqual(body["events"][0], {"kind": "spam_lockout", "label": "Spam lockout", "dm": False})
        self.assertEqual(body["daily_spend_usd"], 5.0)

    async def test_unread_count(self):
        self.assertEqual(await self.get("/api/notifications/unread"), (200, {"unread": 1}))

    async def test_read_marker_is_in_redis(self):
        self.assertEqual((await self.post("/api/notifications/read", {}))[0], 200)
        self.assertEqual(await self.get("/api/notifications/unread"), (200, {"unread": 0}))
        self.assertGreater(float(await self.redis.get(notify.READ_KEY)), time.time() - 5)

    async def test_save_dm_switch(self):
        status, body = await self.post("/api/notifications/settings", {"notify_dm_spam_lockout": True, "notify_daily_spend_usd": "12.5"})
        self.assertEqual(status, 200)
        self.assertTrue(body["events"][0]["dm"])
        self.assertEqual(body["daily_spend_usd"], 12.5)
        self.assertTrue(settings.get("notify_dm_spam_lockout"))

    async def test_bad_amount_is_400(self):
        status, body = await self.post("/api/notifications/settings", {"notify_daily_spend_usd": "-1"})
        self.assertEqual(status, 400)
        self.assertIn("notify_daily_spend_usd", body["errors"])

    async def test_other_settings_refused(self):
        status, _ = await self.post("/api/notifications/settings", {"mention_hourly_budget_usd": 0})
        self.assertEqual(status, 400)
        self.assertNotEqual(settings.get("mention_hourly_budget_usd"), 0)

    async def test_redis_down_is_marked_offline(self):
        self.redis.lrange = AsyncMock(side_effect=ConnectionError("down"))
        self.redis.get = AsyncMock(side_effect=ConnectionError("down"))
        self.redis.set = AsyncMock(side_effect=ConnectionError("down"))
        self.redis.hset = AsyncMock(side_effect=ConnectionError("down"))
        status, body = await self.get("/api/notifications")
        self.assertEqual((status, body["redis_offline"], body["items"]), (200, True, []))
        self.assertEqual(await self.get("/api/notifications/unread"), (200, {"unread": None}))
        self.assertEqual((await self.post("/api/notifications/read", {}))[0], 503)
        self.assertEqual((await self.post("/api/notifications/settings", {"notify_dm_raid": False}))[0], 503)


if __name__ == "__main__":
    unittest.main()
