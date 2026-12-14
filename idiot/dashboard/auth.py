"""Discord login, limited to the owner, and the check every request goes through."""

import hmac
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from urllib.parse import urlencode

from aiohttp import web

from idiot.dashboard import config, sessions
from idiot.dashboard.oauth import DiscordOAuth, OAuthError

log = logging.getLogger("claude-bot")

SECRET_KEY = web.AppKey("secret", bytes)
OAUTH_KEY = web.AppKey("oauth", DiscordOAuth)
BOT_GUILDS_KEY = web.AppKey("bot_guilds", Callable[[], set[int]])
SAVE_OWNER_GUILDS_KEY = web.AppKey("save_owner_guilds", Callable[[list[dict]], Awaitable[None]])
SESSION_KEY = web.RequestKey("session", sessions.Session)

STATE_COOKIE = "oauth_state"
PUBLIC_PATHS = {"/login", "/auth/callback", "/favicon.ico"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

routes = web.RouteTableDef()


def _page(status: int, text: str) -> web.Response:
    return web.Response(status=status, text=text, content_type="text/html")


@routes.get("/login")
async def login(request: web.Request) -> web.Response:
    state = secrets.token_urlsafe(24)
    query = urlencode({
        "client_id": request.app[OAUTH_KEY].client_id,
        "response_type": "code",
        "scope": "identify guilds",
        "redirect_uri": config.REDIRECT_URI,
        "state": state,
    })
    resp = web.HTTPFound(f"{config.AUTHORIZE_URL}?{query}")
    resp.set_cookie(STATE_COOKIE, state, max_age=600, httponly=True, samesite="Lax")
    return resp


@routes.get("/auth/callback")
async def callback(request: web.Request) -> web.Response:
    expected = request.cookies.get(STATE_COOKIE, "")
    state = request.query.get("state", "")
    code = request.query.get("code")
    if "error" in request.query or not code or not expected or not hmac.compare_digest(state, expected):
        return _page(400, 'Login was cancelled or expired. <a href="/login">Try again</a>.')

    oauth = request.app[OAUTH_KEY]
    try:
        token = await oauth.exchange_code(code)
        user = await oauth.fetch_user(token)
        if int(user["id"]) != config.OWNER_ID:
            log.warning("Dashboard login refused for Discord user %s", user["id"])
            resp = _page(403, "This dashboard belongs to someone else.")
            resp.del_cookie(STATE_COOKIE)
            return resp
        guilds = await oauth.fetch_guilds(token)
    except OAuthError as exc:
        log.warning("Dashboard login failed talking to Discord: %s", exc)
        return _page(502, "Discord didn't answer. Try again.")

    await request.app[SAVE_OWNER_GUILDS_KEY](guilds)
    avatar = user.get("avatar")
    session = sessions.new_session(
        user_id=int(user["id"]),
        name=user.get("global_name") or user["username"],
        avatar_url=f"https://cdn.discordapp.com/avatars/{user['id']}/{avatar}.png?size=64" if avatar else None,
        guild_ids=tuple(sorted({g["id"] for g in guilds} & request.app[BOT_GUILDS_KEY]())),
        now=time.time(),
    )
    resp = web.HTTPFound("/")
    resp.set_cookie(
        config.SESSION_COOKIE, sessions.encode(session, request.app[SECRET_KEY]),
        max_age=config.SESSION_SECONDS, httponly=True, samesite="Lax",
    )
    resp.del_cookie(STATE_COOKIE)
    return resp


@routes.post("/logout")
async def logout(request: web.Request) -> web.Response:
    resp = web.json_response({"ok": True})
    resp.del_cookie(config.SESSION_COOKIE)
    return resp


@web.middleware
async def require_owner(request: web.Request, handler):
    if request.path in PUBLIC_PATHS or request.path.startswith("/static/"):
        return await handler(request)

    session = sessions.decode(request.cookies.get(config.SESSION_COOKIE, ""), request.app[SECRET_KEY], time.time())
    if session is None or session.user_id != config.OWNER_ID:
        if request.path.startswith("/api/"):
            return web.json_response({"error": "login required"}, status=401)
        raise web.HTTPFound("/login")

    if request.method not in SAFE_METHODS:
        token = request.headers.get("X-CSRF-Token", "")
        if not hmac.compare_digest(token, session.csrf):
            return web.json_response({"error": "bad csrf token"}, status=403)

    request[SESSION_KEY] = session
    return await handler(request)
