"""Per-server settings for the Features and Voice pages."""

from aiohttp import web
from redis.exceptions import RedisError

from idiot import settings
from idiot.dashboard.api import REDIS_KEY, VOICE_SESSIONS_KEY, guild_from, json_body
from idiot.voice.bridge import request_leave

routes = web.RouteTableDef()

REDIS_OFFLINE = {"error": "Redis is offline, settings can't be saved"}


def _voice(request: web.Request, guild_id: int) -> dict:
    session = request.app[VOICE_SESSIONS_KEY].get(guild_id)
    if session is None:
        return {"in_call": False, "channel": None}
    return {"in_call": True, "channel": session.voice_client.channel.name}


@routes.get("/api/guild-settings")
async def show(request: web.Request) -> web.Response:
    guild_id = guild_from(request, request.query.get("guild"))
    return web.json_response({
        "settings": settings.guild_current(guild_id),
        "tts_voices": list(settings.TTS_VOICES),
        "groups": list(settings.GROUPS),
        "voice": _voice(request, guild_id),
    })


@routes.post("/api/guild-settings")
async def save(request: web.Request) -> web.Response:
    body = await json_body(request)
    guild_id = guild_from(request, body.get("guild"))
    values = body.get("values")
    if not isinstance(values, dict):
        return web.json_response({"error": "values must be an object"}, status=400)
    redis = request.app[REDIS_KEY]
    try:
        current = await settings.save_guild(redis, guild_id, values)
        if values.get("voice_enabled") is False and guild_id in request.app[VOICE_SESSIONS_KEY]:
            await request_leave(redis, guild_id)
    except settings.SettingsError as exc:
        return web.json_response({"errors": exc.errors}, status=400)
    except (RedisError, OSError):
        return web.json_response(REDIS_OFFLINE, status=503)
    return web.json_response({"settings": current})


@routes.post("/api/voice/leave")
async def leave(request: web.Request) -> web.Response:
    guild_id = guild_from(request, (await json_body(request)).get("guild"))
    if guild_id not in request.app[VOICE_SESSIONS_KEY]:
        return web.json_response({"error": "Not in a call"}, status=409)
    try:
        await request_leave(request.app[REDIS_KEY], guild_id)
    except (RedisError, OSError):
        return web.json_response({"error": "Redis is offline"}, status=503)
    return web.json_response({"ok": True})
