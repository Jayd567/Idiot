"""The owner's server list, kept from login for the Add to server list.

Run from the repo root: python -m unittest
"""
import unittest
from unittest import mock
from unittest.mock import AsyncMock

from idiot.dashboard import owner_guilds
from idiot.dashboard.oauth import DiscordOAuth
from tests.fake_redis import FakeRedis

GUILDS = [{"id": 2, "name": "Shared", "icon": None, "can_manage": True}]


class OwnerGuildsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patch = mock.patch.object(owner_guilds, "_guilds", None)
        patch.start()
        self.addCleanup(patch.stop)

    async def test_can_manage_from_permissions(self):
        oauth = DiscordOAuth(1, "secret")
        oauth._request = AsyncMock(return_value=[
            {"id": "1", "name": "Mine", "icon": None, "owner": True, "permissions": "0"},
            {"id": "2", "name": "Admin", "icon": "a", "owner": False, "permissions": str(1 << 3)},
            {"id": "3", "name": "Manager", "icon": None, "owner": False, "permissions": str(1 << 5)},
            {"id": "4", "name": "Member", "icon": None, "owner": False, "permissions": str(1 << 10)},
        ])
        guilds = await oauth.fetch_guilds("token")
        self.assertEqual([(g["id"], g["can_manage"]) for g in guilds], [(1, True), (2, True), (3, True), (4, False)])
        self.assertEqual(guilds[1], {"id": 2, "name": "Admin", "icon": "a", "can_manage": True})

    async def test_nothing_known_before_login(self):
        self.assertIsNone(await owner_guilds.get(FakeRedis()))

    async def test_survives_a_restart(self):
        redis = FakeRedis()
        await owner_guilds.save(redis, GUILDS)
        owner_guilds._guilds = None
        self.assertEqual(await owner_guilds.get(redis), GUILDS)

    async def test_save_with_redis_down_keeps_memory(self):
        redis = FakeRedis()
        redis.set = AsyncMock(side_effect=ConnectionError("down"))
        redis.get = AsyncMock(side_effect=ConnectionError("down"))
        with self.assertLogs("claude-bot", "WARNING"):
            await owner_guilds.save(redis, GUILDS)
        self.assertEqual(await owner_guilds.get(redis), GUILDS)


if __name__ == "__main__":
    unittest.main()
