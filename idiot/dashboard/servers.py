"""The Servers page: every server Idiot is in, totals across them, and servers to add him to."""

import asyncio
import time
from urllib.parse import urlencode

import discord
from aiohttp import web
from redis.exceptions import RedisError

from idiot import rowdy, settings
from idiot.dashboard import owner_guilds
from idiot.dashboard.api import CLIENT_KEY, REDIS_KEY, VOICE_SESSIONS_KEY, jays_guild_ids

routes = web.RouteTableDef()

INVITE_URL = "https://discord.com/oauth2/authorize"
# Only what Idiot does: chat, react, delete, quarantine roles, lockdown channels, timeouts, bans, voice.
INVITE_PERMISSIONS = discord.Permissions(
    view_channel=True,
    send_messages=True,
    send_messages_in_threads=True,
    embed_links=True,
    attach_files=True,
    read_message_history=True,
    add_reactions=True,
    manage_messages=True,
    manage_roles=True,
    manage_channels=True,
    moderate_members=True,
    ban_members=True,
    connect=True,
    speak=True,
    use_voice_activation=True,
)


def invite_url(application_id: int, guild_id: int) -> str:
    return INVITE_URL + "?" + urlencode({
        "client_id": application_id,
        "scope": "bot applications.commands",
        "permissions": INVITE_PERMISSIONS.value,
        "guild_id": guild_id,
        "disable_guild_select": "true",
    })


async def _flags_today(redis, guild_id: int, now: float) -> int | None:
    try:
        [(_, fields)] = await rowdy.read_days(redis, guild_id, now, days=1)
    except (RedisError, OSError):
        return None
    return sum(int(fields.get(f"a:{action}", 0)) for action in rowdy.ACTION_WEIGHTS)


@routes.get("/api/servers")
async def list_servers(request: web.Request) -> web.Response:
    client = request.app[CLIENT_KEY]
    redis = request.app[REDIS_KEY]
    calls = request.app[VOICE_SESSIONS_KEY]
    guilds = sorted(client.guilds, key=lambda g: g.name.casefold())
    member_of = await jays_guild_ids(request)
    now = time.time()
    flags = await asyncio.gather(*(_flags_today(redis, g.id, now) for g in guilds))

    listed = [
        {
            "id": str(g.id),
            "name": g.name,
            "icon_url": g.icon.url if g.icon else None,
            "members": g.member_count or 0,
            "member": g.id in member_of,
            "settings": settings.guild_current(g.id),
            "call": calls[g.id].voice_client.channel.name if g.id in calls else None,
            "flags_today": flagged,
        }
        for g, flagged in zip(guilds, flags)
    ]

    jays = await owner_guilds.get(redis)
    can_add = None
    if jays is not None:
        joined = {g.id for g in guilds}
        can_add = [
            {
                "id": str(g["id"]),
                "name": g["name"],
                "icon_url": f"https://cdn.discordapp.com/icons/{g['id']}/{g['icon']}.png?size=64" if g["icon"] else None,
                "invite_url": invite_url(client.application_id, g["id"]),
            }
            for g in sorted(jays, key=lambda g: g["name"].casefold())
            if g["can_manage"] and g["id"] not in joined
        ]

    return web.json_response({
        "overall": {
            "servers": len(listed),
            "members": sum(s["members"] for s in listed),
            "flags_today": None if None in flags else sum(flags),
            "calls": sum(1 for s in listed if s["call"]),
        },
        "servers": listed,
        "can_add": can_add,
    })
