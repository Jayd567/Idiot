"""The Rowdiness page: who moderation has acted on most in a server."""

import asyncio
import time

import discord
from aiohttp import web
from redis.exceptions import RedisError

from idiot import rowdy
from idiot.dashboard.api import CLIENT_KEY, REDIS_KEY, guild_from, json_body
from idiot.dashboard.moderation import case_view
from idiot.moderation import engine

routes = web.RouteTableDef()

SHOWN = 50

# Asked of Discord once per user; None when Discord doesn't know them.
_fetched_names: dict[int, str | None] = {}


async def _fetch_name(client, user_id: int) -> str | None:
    if user_id not in _fetched_names:
        try:
            _fetched_names[user_id] = (await client.fetch_user(user_id)).name
        except discord.NotFound:
            _fetched_names[user_id] = None
        except (discord.HTTPException, OSError):
            return None  # try again on the next refresh
    return _fetched_names[user_id]


async def _names(client, guild, user_ids: list[int], saved: dict[int, str]) -> dict[int, str]:
    found = {}
    for user_id in user_ids:
        member = guild.get_member(user_id)
        user = client.get_user(user_id)
        found[user_id] = (member.display_name if member else None) or saved.get(user_id) or (user.name if user else None)
    missing = [user_id for user_id, name in found.items() if name is None]
    fetched = await asyncio.gather(*(_fetch_name(client, user_id) for user_id in missing))
    found.update(zip(missing, fetched))
    return {user_id: name or "Unknown user" for user_id, name in found.items()}


def _user_id(raw) -> int | None:
    return int(raw) if isinstance(raw, str) and raw.isdecimal() and raw.isascii() else None


@routes.get("/api/rowdiness")
async def ranking(request: web.Request) -> web.Response:
    client = request.app[CLIENT_KEY]
    guild = client.get_guild(guild_from(request, request.query.get("guild")))
    redis = request.app[REDIS_KEY]
    try:
        days = await rowdy.read_days(redis, guild.id, time.time())
        saved_names = await rowdy.names(redis, guild.id)
    except (RedisError, OSError):
        return web.json_response({"redis_offline": True, "users": []})
    ranked = rowdy.ranking(days)[:SHOWN]
    names = await _names(client, guild, [entry["user_id"] for entry in ranked], saved_names)
    users = [
        {
            **{field: entry[field] for field in rowdy.USER_FIELDS},
            "id": str(entry["user_id"]),
            "name": names[entry["user_id"]],
            "score": round(entry["score"]),
        }
        for entry in ranked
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
