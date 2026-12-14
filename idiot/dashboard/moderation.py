"""The Moderation page's endpoints."""

import re
import time

import discord
from aiohttp import web
from redis.exceptions import RedisError

from idiot import rowdy, settings
from idiot.dashboard.api import CLIENT_KEY, REDIS_KEY, guild_from, json_body
from idiot.dashboard.auth import SESSION_KEY
from idiot.moderation import engine, joinraid
from idiot.moderation.lockdown import locked_channels, set_locked

routes = web.RouteTableDef()

DECISION_ID = re.compile(r"[0-9a-f]{12}")
FEEDBACK_OUTCOMES = {"confirmed", "false_positive"}
CASE_FIELDS = (
    "id", "case", "action", "confidence", "category", "reasoning", "author_name", "content", "created_at",
    "outcome", "punishment", "edited",
)


def _channel_name(client, channel_id) -> str | None:
    channel = client.get_channel(channel_id) if channel_id else None
    return channel.name if channel is not None else None


def case_view(client, case: dict) -> dict:
    return {**{field: case.get(field) for field in CASE_FIELDS}, "channel_name": _channel_name(client, case.get("channel_id"))}


@routes.get("/api/moderation")
async def show(request: web.Request) -> web.Response:
    client = request.app[CLIENT_KEY]
    guild = client.get_guild(guild_from(request, request.query.get("guild")))
    log_channel_id = engine.MODERATION_LOG_CHANNEL_ID
    cases = [case_view(client, case) for case in await engine.recent_decisions(guild.id)]
    try:
        batches = await joinraid.batches(request.app[REDIS_KEY], guild.id)
    except (RedisError, OSError):
        batches = None
    return web.json_response({
        "log_channel": {
            "id": str(log_channel_id) if log_channel_id else None,
            "name": _channel_name(client, log_channel_id),
        },
        "channels": [{"id": str(c.id), "name": c.name} for c in guild.text_channels],
        "roles": [
            {"id": str(r.id), "name": r.name} for r in reversed(guild.roles) if not r.is_default() and not r.managed
        ],
        "raid": {"watching_joins": client.intents.members, "batches": batches},
        "exempt": {
            "role_ids": [str(i) for i in settings.guild_get(guild.id, "exempt_role_ids")],
            "channel_ids": [str(i) for i in settings.guild_get(guild.id, "exempt_channel_ids")],
        },
        "lockdown": {"locked": locked_channels(guild), "total": len(guild.text_channels)},
        "cases": cases,
    })


@routes.get("/api/moderation/stats")
async def stats(request: web.Request) -> web.Response:
    guild_id = guild_from(request, request.query.get("guild"))
    try:
        days = await rowdy.read_days(request.app[REDIS_KEY], guild_id, time.time())
    except (RedisError, OSError):
        return web.json_response({"redis_offline": True, "daily": None, "categories": None, "today": None})
    daily = rowdy.daily_actions(days)
    today = {action: daily[-1][action] for action in rowdy.ACTION_WEIGHTS}
    return web.json_response({
        "redis_offline": False, "daily": daily, "categories": rowdy.category_totals(days), "today": today,
    })


@routes.post("/api/moderation/log-channel")
async def set_log_channel(request: web.Request) -> web.Response:
    body = await json_body(request)
    guild = request.app[CLIENT_KEY].get_guild(guild_from(request, body.get("guild")))
    raw = body.get("channel_id")
    channel = next((c for c in guild.text_channels if str(c.id) == raw), None)
    if channel is None:
        return web.json_response({"error": "That isn't a text channel in this server"}, status=400)
    engine.set_log_channel(channel.id)
    return web.json_response({"ok": True})


@routes.post("/api/moderation/lockdown")
async def lockdown(request: web.Request) -> web.Response:
    body = await json_body(request)
    client = request.app[CLIENT_KEY]
    guild = client.get_guild(guild_from(request, body.get("guild")))
    action = body.get("action")
    if action not in ("lock", "unlock"):
        return web.json_response({"error": "action must be lock or unlock"}, status=400)
    name = request[SESSION_KEY].name
    changed, failed = await set_locked(guild, action == "lock", f"Dashboard {action} by {name}")
    await engine.post_mod_alert(
        client, f"🔒 Server **{action}ed** from the dashboard by {name} ({changed} channel(s) affected).",
    )
    return web.json_response({"changed": changed, "failed": failed})


@routes.post("/api/moderation/feedback")
async def feedback(request: web.Request) -> web.Response:
    body = await json_body(request)
    decision_id, outcome = body.get("decision_id"), body.get("outcome")
    if not isinstance(decision_id, str) or not DECISION_ID.fullmatch(decision_id) or outcome not in FEEDBACK_OUTCOMES:
        return web.json_response({"error": "bad case or outcome"}, status=400)
    session = request[SESSION_KEY]
    labeled, _ = await engine._label_decision(decision_id, outcome, session.user_id, f"{session.name} (dashboard)")
    if not labeled:
        return web.json_response({"error": "That case has expired"}, status=404)
    return web.json_response({"ok": True})


@routes.post("/api/moderation/raid-unban")
async def raid_unban(request: web.Request) -> web.Response:
    body = await json_body(request)
    guild = request.app[CLIENT_KEY].get_guild(guild_from(request, body.get("guild")))
    batch_id, user_ids = body.get("batch_id"), body.get("user_ids")
    if not isinstance(batch_id, str) or not isinstance(user_ids, list) or not user_ids:
        return web.json_response({"error": "batch_id and user_ids are needed"}, status=400)
    if not all(isinstance(u, str) and u.isdigit() for u in user_ids):
        return web.json_response({"error": "user IDs are numbers only"}, status=400)
    redis = request.app[REDIS_KEY]
    try:
        batch = next((b for b in await joinraid.batches(redis, guild.id) if b["id"] == batch_id), None)
    except (RedisError, OSError):
        return web.json_response({"error": "Redis is offline"}, status=503)
    if batch is None:
        return web.json_response({"error": "That raid has expired"}, status=404)
    in_batch = {user["id"] for user in batch["users"]}
    if not set(user_ids) <= in_batch:
        return web.json_response({"error": "Those people weren't banned in that raid"}, status=400)

    name = request[SESSION_KEY].name
    unbanned, failed = [], 0
    for user_id in user_ids:
        try:
            await guild.unban(discord.Object(int(user_id)), reason=f"Unbanned from the dashboard by {name}")
            unbanned.append(user_id)
        except discord.NotFound:
            unbanned.append(user_id)  # already unbanned
        except discord.HTTPException:
            failed += 1
    try:
        batch = await joinraid.mark_unbanned(redis, guild.id, batch_id, unbanned) or batch
    except (RedisError, OSError):
        pass
    return web.json_response({"batch": batch, "failed": failed})
