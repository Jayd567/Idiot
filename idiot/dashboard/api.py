"""JSON endpoints the page polls."""

import json
import time
from pathlib import Path

import discord
from aiohttp import web

from idiot.dashboard import owner_guilds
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
    member_of = await jays_guild_ids(request)
    # IDs go out as strings: they're bigger than JavaScript numbers can hold exactly.
    return web.json_response({
        "user": {"id": str(session.user_id), "name": session.name, "avatar_url": session.avatar_url},
        "bot": {"name": client.user.name, "avatar_url": client.user.display_avatar.url},
        "guilds": [
            {"id": str(g.id), "name": g.name, "icon_url": g.icon.url if g.icon else None, "member": g.id in member_of}
            for g in sorted(client.guilds, key=lambda g: g.name.casefold())
        ],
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


async def jays_guild_ids(request: web.Request) -> set[int]:
    """Servers Jay is in: the list from his last login, or the session's if that's gone."""
    guilds = await owner_guilds.get(request.app[REDIS_KEY])
    if guilds is None:
        return set(request[SESSION_KEY].guild_ids)
    return {g["id"] for g in guilds}


def guild_from(request: web.Request, raw) -> int:
    """A server the bot is in, or a 400. The settings are Idiot's, so Jay needn't be in it."""
    if not isinstance(raw, str) or not raw.isdecimal():
        raise _bad_request("bad server id")
    guild_id = int(raw)
    if request.app[CLIENT_KEY].get_guild(guild_id) is None:
        raise _bad_request("unknown server")
    return guild_id


def _selected_guild(request: web.Request) -> int | None:
    raw = request.query.get("guild", "")
    if not raw.isdecimal():
        return None
    guild_id = int(raw)
    return guild_id if request.app[CLIENT_KEY].get_guild(guild_id) is not None else None
