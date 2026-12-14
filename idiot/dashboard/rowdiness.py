"""The Rowdiness page: who moderation has acted on most in a server."""

import time

from aiohttp import web
from redis.exceptions import RedisError

from idiot import rowdy
from idiot.dashboard.api import CLIENT_KEY, REDIS_KEY, guild_from, json_body
from idiot.dashboard.moderation import case_view
from idiot.moderation import engine

routes = web.RouteTableDef()

SHOWN = 50


def _name(client, guild, user_id: int) -> str:
    member = guild.get_member(user_id)
    if member is not None:
        return member.display_name
    user = client.get_user(user_id)
    return user.name if user is not None else "Unknown user"


def _user_id(raw) -> int | None:
    return int(raw) if isinstance(raw, str) and raw.isdecimal() and raw.isascii() else None


@routes.get("/api/rowdiness")
async def ranking(request: web.Request) -> web.Response:
    client = request.app[CLIENT_KEY]
    guild = client.get_guild(guild_from(request, request.query.get("guild")))
    try:
        days = await rowdy.read_days(request.app[REDIS_KEY], guild.id, time.time())
    except (RedisError, OSError):
        return web.json_response({"redis_offline": True, "users": []})
    users = [
        {
            **{field: entry[field] for field in rowdy.USER_FIELDS},
            "id": str(entry["user_id"]),
            "name": _name(client, guild, entry["user_id"]),
            "score": round(entry["score"]),
        }
        for entry in rowdy.ranking(days)[:SHOWN]
    ]
    return web.json_response({"redis_offline": False, "users": users})


@routes.get("/api/rowdiness/user")
async def user_cases(request: web.Request) -> web.Response:
    client = request.app[CLIENT_KEY]
    guild_id = guild_from(request, request.query.get("guild"))
    user_id = _user_id(request.query.get("user"))
    if user_id is None:
        return web.json_response({"error": "bad user id"}, status=400)
    cases = [
        case_view(client, case)
        for case in await engine.recent_decisions(guild_id, engine.RECENT_CASES_KEPT)
        if case.get("author_id") == user_id
    ]
    return web.json_response({"cases": cases})


@routes.post("/api/rowdiness/reset")
async def reset(request: web.Request) -> web.Response:
    body = await json_body(request)
    guild_id = guild_from(request, body.get("guild"))
    user_id = _user_id(body.get("user_id"))
    if user_id is None:
        return web.json_response({"error": "bad user id"}, status=400)
    try:
        await rowdy.forget_user(request.app[REDIS_KEY], guild_id, user_id, time.time())
    except (RedisError, OSError):
        return web.json_response({"error": "Redis is offline"}, status=503)
    if await engine.reset_user_history(user_id) is None:
        return web.json_response({"error": "Redis is offline"}, status=503)
    return web.json_response({"ok": True})
