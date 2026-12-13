"""Locking and unlocking a server's text channels.

Run from the repo root: python -m unittest
"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from idiot.moderation import lockdown

EVERYONE = object()


def channel_with(send_messages=None, fails=False):
    overwrite = discord.PermissionOverwrite(send_messages=send_messages)
    error = discord.Forbidden(MagicMock(status=403), "missing permissions") if fails else None
    return SimpleNamespace(
        name="general",
        overwrites_for=lambda role: overwrite,
        set_permissions=AsyncMock(side_effect=error),
    )


def make_guild(channels):
    return SimpleNamespace(default_role=EVERYONE, text_channels=channels)


class LockdownTest(unittest.IsolatedAsyncioTestCase):
    async def test_lock_counts_failures_without_raising(self):
        guild = make_guild([channel_with(), channel_with(), channel_with(fails=True)])
        self.assertEqual(await lockdown.set_locked(guild, True, "test"), (2, 1))

    async def test_lock_sets_send_false_and_unlock_clears_it(self):
        channel = channel_with()
        await lockdown.set_locked(make_guild([channel]), True, "test")
        self.assertIs(channel.set_permissions.await_args.kwargs["overwrite"].send_messages, False)
        await lockdown.set_locked(make_guild([channel]), False, "test")
        self.assertIsNone(channel.set_permissions.await_args.kwargs["overwrite"].send_messages)

    def test_locked_channels_counts_send_false(self):
        guild = make_guild([channel_with(send_messages=False), channel_with(send_messages=None)])
        self.assertEqual(lockdown.locked_channels(guild), 1)
