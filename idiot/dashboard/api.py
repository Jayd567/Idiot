"""JSON endpoints the page polls."""

import time
from pathlib import Path

import discord
from aiohttp import web

from idiot.dashboard.auth import SESSION_KEY
from idiot.dashboard.status import collect_status

CLIENT_KEY = web.AppKey("client", discord.Client)
REDIS_KEY = web.AppKey("redis", object)
VOICE_SESSIONS_KEY = web.AppKey("voice_sessions", dict)
STARTED_AT_KEY = web.AppKey("started_at", float)
LOG_PATH_KEY = web.AppKey("log_path", Path)

routes = web.RouteTableDef()


@routes.get("/api/me")
async def me(request: web.Request) -> web.Response:
    session = request[SESSION_KEY]
    client = request.app[CLIENT_KEY]
    guilds = [g for g in map(client.get_guild, session.guild_ids) if g is not None]
    # IDs go out as strings: they're bigger than JavaScript numbers can hold exactly.
    return web.json_response({
        "user": {"id": str(session.user_id), "name": session.name, "avatar_url": session.avatar_url},
        "bot": {"name": client.user.name, "avatar_url": client.user.display_avatar.url},
        "guilds": [{"id": str(g.id), "name": g.name, "icon_url": g.icon.url if g.icon else None} for g in guilds],
        "csrf": session.csrf,
    })


@routes.get("/api/status")
async def status(request: web.Request) -> web.Response:
    app = request.app
    return web.json_response(await collect_status(
        app[CLIENT_KEY], app[REDIS_KEY], app[VOICE_SESSIONS_KEY], _selected_guild(request),
        app[STARTED_AT_KEY], app[LOG_PATH_KEY], time.time(),
    ))


def _selected_guild(request: web.Request) -> int | None:
    raw = request.query.get("guild", "")
    if not raw.isdigit():
        return None
    guild_id = int(raw)
    return guild_id if guild_id in request[SESSION_KEY].guild_ids else None
