"""JSON endpoints the page polls."""

import json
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
VOICE_LOG_PATH_KEY = web.AppKey("voice_log_path", Path)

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


def _bad_request(message: str) -> web.HTTPBadRequest:
    return web.HTTPBadRequest(text=json.dumps({"error": message}), content_type="application/json")


async def json_body(request: web.Request) -> dict:
    try:
        body = await request.json()
    except json.JSONDecodeError:
        raise _bad_request("body must be JSON") from None
    if not isinstance(body, dict):
        raise _bad_request("body must be a JSON object")
    return body


def guild_from(request: web.Request, raw) -> int:
    """A server both Jay and the bot are in, or a 400."""
    if not isinstance(raw, str) or not raw.isdecimal():
        raise _bad_request("bad server id")
    guild_id = int(raw)
    if guild_id not in request[SESSION_KEY].guild_ids or request.app[CLIENT_KEY].get_guild(guild_id) is None:
        raise _bad_request("unknown server")
    return guild_id


def _selected_guild(request: web.Request) -> int | None:
    raw = request.query.get("guild", "")
    if not raw.isdigit():
        return None
    guild_id = int(raw)
    return guild_id if guild_id in request[SESSION_KEY].guild_ids else None
