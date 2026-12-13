"""The Spending & limits page's endpoints."""

import datetime
import json
import time

from aiohttp import web
from redis.exceptions import RedisError

from idiot import settings, spend
from idiot.chat import budget
from idiot.dashboard.api import CLIENT_KEY, REDIS_KEY

routes = web.RouteTableDef()


def _name(client, user_id: int) -> str:
    user = client.get_user(user_id)
    if user is None:
        return "Unknown user"
    return user.global_name or user.name


def _settings_for_page() -> dict:
    values = settings.current()
    # User IDs go out as strings: JavaScript numbers can't hold them exactly.
    values["mention_budget_exempt_user_ids"] = [str(i) for i in values["mention_budget_exempt_user_ids"]]
    return values


@routes.get("/api/spending")
async def overview(request: web.Request) -> web.Response:
    client = request.app[CLIENT_KEY]
    now = time.time()
    redis_offline = False
    try:
        hourly = await spend.hourly_totals(request.app[REDIS_KEY], now)
        daily = await spend.daily_totals(request.app[REDIS_KEY], now)
        this_hour = sum(hourly[-1][s] for s in spend.SOURCES)
        today = sum(daily[-1][s] for s in spend.SOURCES)
    except (RedisError, OSError):
        redis_offline = True
        hourly = daily = None
        midnight = datetime.datetime.combine(datetime.date.fromtimestamp(now), datetime.time()).timestamp()
        this_hour = spend.pending_since(now)
        today = spend.pending_since(midnight)

    exempt = set(settings.get("mention_budget_exempt_user_ids"))
    users = sorted(budget.mention_spend_this_hour(now).items(), key=lambda item: item[1], reverse=True)
    lockouts = sorted(budget.active_lockouts(now).items(), key=lambda item: item[1], reverse=True)
    return web.json_response({
        "redis_offline": redis_offline,
        "this_hour": this_hour,
        "today": today,
        "hourly": hourly,
        "daily": daily,
        "users": [
            {"id": str(uid), "name": _name(client, uid), "spent": spent, "exempt": uid in exempt}
            for uid, spent in users
        ],
        "lockouts": [
            {"id": str(uid), "name": _name(client, uid), "seconds_left": left}
            for uid, left in lockouts
        ],
        "settings": _settings_for_page(),
    })


async def _json_body(request: web.Request) -> dict:
    try:
        body = await request.json()
    except json.JSONDecodeError:
        raise web.HTTPBadRequest(text='{"error": "body must be JSON"}', content_type="application/json")
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text='{"error": "body must be a JSON object"}', content_type="application/json")
    return body


@routes.post("/api/spending/settings")
async def save_settings(request: web.Request) -> web.Response:
    body = await _json_body(request)
    try:
        await settings.save(request.app[REDIS_KEY], body)
    except settings.SettingsError as exc:
        return web.json_response({"errors": exc.errors}, status=400)
    except (RedisError, OSError):
        return web.json_response({"error": "Redis is offline, settings can't be saved"}, status=503)
    return web.json_response({"settings": _settings_for_page()})


async def _user_id(request: web.Request) -> int:
    raw = (await _json_body(request)).get("user_id")
    if not isinstance(raw, str) or not raw.isdigit():
        raise web.HTTPBadRequest(text='{"error": "bad user id"}', content_type="application/json")
    return int(raw)


@routes.post("/api/spending/reset")
async def reset(request: web.Request) -> web.Response:
    budget.reset_mention_spend(await _user_id(request))
    return web.json_response({"ok": True})


@routes.post("/api/spending/unlock")
async def unlock(request: web.Request) -> web.Response:
    budget.unlock(await _user_id(request))
    return web.json_response({"ok": True})
