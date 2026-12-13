"""Builds the dashboard app and serves it on localhost alongside the bot."""

import logging
import os
import time
from pathlib import Path

import redis.asyncio as aioredis
from aiohttp import web

from idiot.dashboard import api, auth, config, sessions
from idiot.dashboard.oauth import DiscordOAuth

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


def dashboard_redis(url: str):
    # Fail in under a second when Redis is down; the defaults retry for about 4 s per poll.
    return aioredis.from_url(url, socket_connect_timeout=0.5, socket_timeout=1, retry=None)


def build_app(client, redis, oauth: DiscordOAuth, secret: bytes, started_at: float, log_path: Path) -> web.Application:
    app = web.Application(middlewares=[auth.require_owner])
    # A signal rather than a middleware, so redirects and static files get the headers too.
    app.on_response_prepare.append(_add_security_headers)

    app[auth.SECRET_KEY] = secret
    app[auth.OAUTH_KEY] = oauth
    app[auth.BOT_GUILDS_KEY] = lambda: {g.id for g in client.guilds}
    app[api.CLIENT_KEY] = client
    app[api.REDIS_KEY] = redis
    app[api.STARTED_AT_KEY] = started_at
    app[api.LOG_PATH_KEY] = log_path
    # Imported here: the voice package pulls in audio libraries the tests don't need.
    from idiot.voice.bridge import redis_voice_sessions
    app[api.VOICE_SESSIONS_KEY] = redis_voice_sessions

    app.add_routes(auth.routes)
    app.add_routes(api.routes)
    app.router.add_get("/", _index)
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
            dashboard_redis(os.environ.get("REDIS_URL", "redis://localhost:6379")),
            DiscordOAuth(client.application_id, config.CLIENT_SECRET),
            sessions.load_secret(config.SECRET_PATH),
            time.time(),
            LOG_PATH,
        )
    except (OSError, ValueError) as exc:
        log.warning("Dashboard off: %s", exc)
        return

    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", config.PORT).start()
    except OSError as exc:
        log.warning("Dashboard off: couldn't open port %s, is it already in use? (%s)", config.PORT, exc)
        await runner.cleanup()
        return
    _runner = runner
    log.info("Dashboard on http://localhost:%s", config.PORT)
