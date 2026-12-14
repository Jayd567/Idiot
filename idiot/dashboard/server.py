"""Builds the dashboard app and serves it on localhost alongside the bot."""

import logging
import time
from pathlib import Path

from aiohttp import web

from idiot import ROOT
from idiot.dashboard import (
    api, auth, config, guild_settings, logs, moderation, notifications, owner_guilds, rowdiness, servers, sessions,
    spending,
)
from idiot.dashboard.oauth import DiscordOAuth
from idiot.redis_client import quick_redis
from idiot.voice.bridge import redis_voice_sessions

log = logging.getLogger("claude-bot")

STATIC_DIR = Path(__file__).parent / "static"
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' https://cdn.discordapp.com; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
}

# Held so the running server isn't garbage-collected.
_runner: web.AppRunner | None = None


async def _add_security_headers(request: web.Request, response: web.StreamResponse) -> None:
    response.headers.update(SECURITY_HEADERS)


async def _index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "index.html")


async def _no_favicon(request: web.Request) -> web.Response:
    # The page sets Idiot's avatar as the tab icon once it loads.
    return web.Response(status=204)


def build_app(client, redis, oauth: DiscordOAuth, secret: bytes, started_at: float, log_path: Path) -> web.Application:
    app = web.Application(middlewares=[auth.require_owner])
    # A signal rather than a middleware, so redirects and static files get the headers too.
    app.on_response_prepare.append(_add_security_headers)

    app[auth.SECRET_KEY] = secret
    app[auth.OAUTH_KEY] = oauth
    app[auth.BOT_GUILDS_KEY] = lambda: {g.id for g in client.guilds}
    app[auth.SAVE_OWNER_GUILDS_KEY] = lambda guilds: owner_guilds.save(redis, guilds)
    app[api.CLIENT_KEY] = client
    app[api.REDIS_KEY] = redis
    app[api.STARTED_AT_KEY] = started_at
    app[api.LOG_PATH_KEY] = log_path
    app[api.VOICE_LOG_PATH_KEY] = ROOT / "idiot-voice" / "logs" / "idiot-voice.log"
    app[api.VOICE_SESSIONS_KEY] = redis_voice_sessions

    app.add_routes(auth.routes)
    app.add_routes(api.routes)
    app.add_routes(spending.routes)
    app.add_routes(guild_settings.routes)
    app.add_routes(moderation.routes)
    app.add_routes(logs.routes)
    app.add_routes(rowdiness.routes)
    app.add_routes(notifications.routes)
    app.add_routes(servers.routes)
    app.router.add_get("/", _index)
    app.router.add_get("/favicon.ico", _no_favicon)
    app.router.add_static("/static/", STATIC_DIR)
    return app


async def start(client) -> None:
    global _runner
    if not config.CLIENT_SECRET:
        log.warning("Dashboard off: DISCORD_CLIENT_SECRET isn't set in .env")
        return
    if config.OWNER_ID is None:
        log.warning("Dashboard off: DASHBOARD_OWNER_ID in .env must be your Discord user ID")
        return
    if config.PORT is None:
        log.warning("Dashboard off: DASHBOARD_PORT in .env must be a number")
        return

    from idiot.logs import LOG_PATH
    try:
        app = build_app(
            client,
            quick_redis(),
            DiscordOAuth(client.application_id, config.CLIENT_SECRET),
            sessions.load_secret(config.SECRET_PATH),
            time.time(),
            LOG_PATH,
        )
    except (OSError, ValueError) as exc:
        log.warning("Dashboard off: %s", exc)
        return

    # The page polls every few seconds, which would bury everything else in bot.log.
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", config.PORT).start()
    except OSError as exc:
        log.warning("Dashboard off: couldn't open port %s, is it already in use? (%s)", config.PORT, exc)
        await runner.cleanup()
        return
    _runner = runner
    log.info("Dashboard on http://localhost:%s", config.PORT)
