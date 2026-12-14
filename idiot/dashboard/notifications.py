"""The notification bell and the Notifications page."""

import time

from aiohttp import web
from redis.exceptions import RedisError

from idiot import notify, settings
from idiot.dashboard.api import REDIS_KEY, json_body

routes = web.RouteTableDef()

SHOWN = 50
SETTING_NAMES = {f"notify_dm_{kind}" for kind in notify.EVENTS} | {"notify_daily_spend_usd"}
OFFLINE = {"error": "Redis is offline"}


def _settings() -> dict:
    return {
        "events": [
            {"kind": kind, "label": label, "dm": settings.get(f"notify_dm_{kind}")}
            for kind, label in notify.EVENTS.items()
        ],
        "daily_spend_usd": settings.get("notify_daily_spend_usd"),
    }


@routes.get("/api/notifications/unread")
async def unread(request: web.Request) -> web.Response:
    try:
        count = await notify.unread_count(request.app[REDIS_KEY])
    except (RedisError, OSError):
        count = None
    return web.json_response({"unread": count})


@routes.get("/api/notifications")
async def show(request: web.Request) -> web.Response:
    redis = request.app[REDIS_KEY]
    try:
        items = await notify.recent(redis, SHOWN)
        read_at = float(await redis.get(notify.READ_KEY) or 0)
    except (RedisError, OSError):
        return web.json_response({"redis_offline": True, "items": [], **_settings()})
    items = [
        {**item, "label": notify.EVENTS.get(item["kind"], item["kind"]), "unread": item["at"] > read_at}
        for item in items
    ]
    return web.json_response({"redis_offline": False, "items": items, **_settings()})


@routes.post("/api/notifications/read")
async def mark_read(request: web.Request) -> web.Response:
    try:
        await notify.mark_read(request.app[REDIS_KEY], time.time())
    except (RedisError, OSError):
        return web.json_response(OFFLINE, status=503)
    return web.json_response({"ok": True})


@routes.post("/api/notifications/settings")
async def save_settings(request: web.Request) -> web.Response:
    body = await json_body(request)
    others = set(body) - SETTING_NAMES
    if others:
        return web.json_response({"errors": dict.fromkeys(others, "not a notification setting")}, status=400)
    try:
        await settings.save(request.app[REDIS_KEY], body)
    except settings.SettingsError as exc:
        return web.json_response({"errors": exc.errors}, status=400)
    except (RedisError, OSError):
        return web.json_response(OFFLINE, status=503)
    return web.json_response(_settings())
