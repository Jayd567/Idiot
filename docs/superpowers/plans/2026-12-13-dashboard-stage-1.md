# Dashboard Stage 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A localhost dashboard inside the bot that only the owner can log into with Discord, with the sidebar layout, a server picker, and an Overview page showing bot, Redis and voice-bridge status plus recent warnings.

**Architecture:** `idiot/dashboard/` is an `aiohttp.web` app started as a background task from `idiot/main.py` on `127.0.0.1`. Login is Discord OAuth2; the session is a signed cookie. The page is one static HTML shell plus plain JS that calls JSON endpoints every 5 seconds.

**Tech Stack:** Python 3.13, discord.py 2.7, aiohttp 3.x (`web`, `test_utils`), redis.asyncio, unittest; vanilla HTML/CSS/JS; Inter (self-hosted woff2); Lucide icons (inline SVG); ioredis on the TypeScript side.

**Spec:** `docs/superpowers/specs/2026-12-13-dashboard-design.md`

## Global Constraints

- Listens on `127.0.0.1` only; port from `DASHBOARD_PORT`, default `8080`.
- Only `DASHBOARD_OWNER_ID` may log in. OAuth scopes `identify guilds`.
- New env values: `DISCORD_CLIENT_SECRET`, `DASHBOARD_OWNER_ID`, `DASHBOARD_PORT`. Client ID is the bot's application ID.
- Signing key generated once into `data/dashboard_secret`.
- Session cookie: signed (HMAC-SHA256), `HttpOnly`, 7 days. **`SameSite=Lax`, not Strict** as the spec says: a Strict cookie set during the redirect back from Discord isn't sent on the next request, which causes a login loop. CSRF is covered by the header check instead.
- Every state-changing request is a POST carrying `X-CSRF-Token` equal to the session's token.
- Dashboard failing to start must log one line and leave the bot running.
- No new Python dependencies. No CDN: Inter and icons live in `idiot/dashboard/static/`.
- Colours: page `#1e2024`, sidebar/cards `#2a2d33`, borders `#363a41`, text `#e6e7e9`, muted `#9a9ea6`, accent `#3b9eff`; red/amber/green only for status.
- No glows, gradients, blurred blobs, glass effects, emoji in UI or code.
- Code style: small files, one job each; comments only for a non-obvious reason; no blanket `try/except Exception` except at the two boundaries named in tasks; no single-use helpers; no dead code.
- Tests: `python -m unittest` from the repo root, existing style (`unittest`, `IsolatedAsyncioTestCase`, `tests/fake_redis.py`).

## Review Focus

1. **Redis down**: Overview still loads, shows Redis "offline" and voice bridge "unknown", and nothing raises. Tested in Task 4.
2. **Dashboard can't start** (port taken, missing secret or owner ID): one log line, bot keeps running. Tested in Task 5.
3. **Expired, tampered or old-format cookie**: treated as logged out. Page requests redirect to `/login`, API requests get 401. Tested in Tasks 1 and 3.
4. **Callback without matching `state`, or with `?error=access_denied`** (user pressed Cancel on Discord): error page, no session set. Tested in Task 3.
5. **Log file missing, rotated mid-read, or containing invalid UTF-8**: empty list or best-effort lines, never an exception. Tested in Task 2.

---

## File map

| File | Job |
|---|---|
| `idiot/dashboard/__init__.py` | Package docstring only |
| `idiot/dashboard/config.py` | Env values and Discord OAuth URLs |
| `idiot/dashboard/sessions.py` | Sign and read the session cookie; load/create the signing key |
| `idiot/dashboard/logtail.py` | Recent WARNING/ERROR lines from a log file |
| `idiot/dashboard/oauth.py` | The three Discord HTTP calls |
| `idiot/dashboard/auth.py` | `/login`, `/auth/callback`, `/logout`, the auth/CSRF middleware |
| `idiot/dashboard/status.py` | Builds the Overview status dict |
| `idiot/dashboard/api.py` | `/api/me`, `/api/status` |
| `idiot/dashboard/server.py` | `build_app()` and `start()` |
| `idiot/dashboard/static/` | `index.html`, `app.css`, `app.js`, `fonts/`, `icons.svg` |
| `idiot/main.py` | Adds the dashboard to the background jobs |
| `idiot-voice/src/heartbeat.ts`, `src/index.ts` | Writes a heartbeat key so the dashboard knows the bridge is alive |
| `.env.example`, `README.md` | Setup instructions |
| `tests/fake_redis.py` | Gains `ping()` |
| `tests/test_dashboard_*.py` | Tests per task |

---

### Task 1: Session cookie

**Files:**
- Create: `idiot/dashboard/__init__.py`, `idiot/dashboard/config.py`, `idiot/dashboard/sessions.py`
- Test: `tests/test_dashboard_sessions.py`

**Interfaces:**
- Produces:
  - `config.py`: `CLIENT_SECRET: str | None`, `OWNER_ID: int | None`, `PORT: int`, `REDIRECT_URI = f"http://localhost:{PORT}/auth/callback"`, `AUTHORIZE_URL = "https://discord.com/oauth2/authorize"`, `TOKEN_URL = "https://discord.com/api/oauth2/token"`, `API_BASE = "https://discord.com/api/v10"`, `SECRET_PATH = ROOT / "data" / "dashboard_secret"`, `SESSION_COOKIE = "idiot_session"`, `SESSION_SECONDS = 7 * 24 * 3600`.
  - `sessions.py`:
    - `@dataclass(frozen=True) class Session: user_id: int; name: str; avatar_url: str | None; guild_ids: tuple[int, ...]; csrf: str; expires: float`
    - `load_secret(path: Path) -> bytes`: reads the file; if missing, writes 32 random bytes (creating `data/`) and returns them.
    - `new_session(user_id, name, avatar_url, guild_ids, now: float) -> Session`: random 32-byte urlsafe `csrf`, `expires = now + SESSION_SECONDS`.
    - `encode(session: Session, secret: bytes) -> str`: `base64url(json) + "." + base64url(hmac_sha256)`, no padding.
    - `decode(value: str, secret: bytes, now: float) -> Session | None`: `None` on bad format, bad signature (compare with `hmac.compare_digest`), bad JSON, missing fields, or `expires <= now`.

- [ ] **Step 1: Write the failing tests**

```python
class SessionTest(unittest.TestCase):
    SECRET = b"k" * 32

    def make(self, now=1000.0):
        return sessions.new_session(7, "jay", None, (1, 2), now=now)

    def test_round_trip(self):
        s = self.make()
        self.assertEqual(sessions.decode(sessions.encode(s, self.SECRET), self.SECRET, now=1001), s)

    def test_expired(self):
        s = self.make(now=0)
        self.assertIsNone(sessions.decode(sessions.encode(s, self.SECRET), self.SECRET, now=SESSION_SECONDS + 1))

    def test_tampered_payload(self):
        value = sessions.encode(self.make(), self.SECRET)
        payload, sig = value.split(".")
        self.assertIsNone(sessions.decode(payload[:-2] + "AA." + sig, self.SECRET, now=1001))

    def test_wrong_secret(self):
        value = sessions.encode(self.make(), self.SECRET)
        self.assertIsNone(sessions.decode(value, b"x" * 32, now=1001))

    def test_garbage(self):
        for value in ("", "abc", "a.b.c", "!!!.???"):
            self.assertIsNone(sessions.decode(value, self.SECRET, now=1001))

    def test_load_secret_creates_once(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "data" / "dashboard_secret"
            first = sessions.load_secret(path)
            self.assertEqual(len(first), 32)
            self.assertEqual(sessions.load_secret(path), first)
```

- [ ] **Step 2: Run to verify they fail**

Run: `python -m unittest tests.test_dashboard_sessions -v`
Expected: `ModuleNotFoundError: No module named 'idiot.dashboard'`

- [ ] **Step 3: Implement `config.py` and `sessions.py` per the Interfaces block**

`config.py` reads env with `os.environ.get`, like `idiot/config.py`. `OWNER_ID` is `int(...)` or `None` when unset or empty. Session JSON keys: `uid`, `name`, `avatar`, `guilds`, `csrf`, `exp`.

- [ ] **Step 4: Run to verify they pass**

Run: `python -m unittest tests.test_dashboard_sessions -v`
Expected: 6 tests, OK

- [ ] **Step 5: Commit**

```bash
git add idiot/dashboard tests/test_dashboard_sessions.py
git commit -m "Add dashboard session cookie"
```

---

### Task 2: Recent log problems

**Files:**
- Create: `idiot/dashboard/logtail.py`
- Test: `tests/test_dashboard_logtail.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class LogLine: time: str; level: str; source: str; message: str`
  - `recent_problems(path: Path, limit: int = 5, tail_bytes: int = 262_144) -> list[LogLine]`: newest first; only `WARNING`, `ERROR`, `CRITICAL` lines.

Line format (from `idiot/logs.py`): `%(asctime)s %(levelname)-8s %(name)s: %(message)s`, e.g. `2026-12-13 16:30:01,123 WARNING  claude-bot: Redis unavailable`. Parse with one regex: `^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ (\w+)\s+([^:]+): (.*)$`. Lines that don't match (tracebacks) are skipped.

- [ ] **Step 1: Write the failing tests**

```python
SAMPLE = (
    "2026-12-13 16:00:00,001 INFO     claude-bot: Logged in\n"
    "2026-12-13 16:01:00,002 WARNING  claude-bot: Redis unavailable\n"
    "Traceback (most recent call last):\n"
    "2026-12-13 16:02:00,003 ERROR    discord.client: Ignoring exception\n"
)

class LogTailTest(unittest.TestCase):
    def write(self, text: bytes) -> Path: ...  # temp file helper

    def test_newest_first_and_filters_info(self):
        lines = logtail.recent_problems(self.write(SAMPLE.encode()))
        self.assertEqual([l.level for l in lines], ["ERROR", "WARNING"])
        self.assertEqual(lines[0], LogLine("2026-12-13 16:02:00", "ERROR", "discord.client", "Ignoring exception"))

    def test_limit(self):
        text = "".join(f"2026-12-13 16:00:{i:02},000 ERROR    x: e{i}\n" for i in range(20))
        self.assertEqual([l.message for l in logtail.recent_problems(self.write(text.encode()), limit=3)], ["e19", "e18", "e17"])

    def test_missing_file(self):
        self.assertEqual(logtail.recent_problems(Path("does/not/exist.log")), [])

    def test_invalid_utf8(self):
        lines = logtail.recent_problems(self.write(b"2026-12-13 16:00:00,000 ERROR    x: bad \xff byte\n"))
        self.assertEqual(len(lines), 1)

    def test_only_reads_tail(self):
        text = "2026-12-13 16:00:00,000 ERROR    x: old\n" + "2026-12-13 16:00:01,000 INFO     x: " + "a" * 1000 + "\n"
        self.assertEqual(logtail.recent_problems(self.write(text.encode()), tail_bytes=500), [])
```

- [ ] **Step 2: Run to verify they fail**

Run: `python -m unittest tests.test_dashboard_logtail -v`
Expected: `ImportError` for `logtail`

- [ ] **Step 3: Implement `recent_problems` in `idiot/dashboard/logtail.py`**

Open in binary, seek to `max(0, size - tail_bytes)`, read, decode with `errors="replace"`, drop the first (possibly partial) line when the seek wasn't to 0. `FileNotFoundError` returns `[]`.

- [ ] **Step 4: Run to verify they pass**

Run: `python -m unittest tests.test_dashboard_logtail -v`
Expected: 5 tests, OK

- [ ] **Step 5: Commit**

```bash
git add idiot/dashboard/logtail.py tests/test_dashboard_logtail.py
git commit -m "Add dashboard log tail"
```

---

### Task 3: Discord login and the auth middleware

**Files:**
- Create: `idiot/dashboard/oauth.py`, `idiot/dashboard/auth.py`
- Test: `tests/test_dashboard_auth.py`

**Interfaces:**
- Consumes: `sessions.Session`, `new_session`, `encode`, `decode`; `config.*`.
- Produces:
  - `oauth.py`: `class DiscordOAuth: def __init__(self, client_id: int, client_secret: str)`; `async def exchange_code(self, code: str) -> str` (access token); `async def fetch_user(self, token: str) -> dict`; `async def fetch_guild_ids(self, token: str) -> list[int]`. Raises `OAuthError` on any non-2xx response. Uses one `aiohttp.ClientSession` per call with a 10-second timeout.
  - `auth.py`:
    - App keys: `SECRET_KEY = web.AppKey("secret", bytes)`, `OAUTH_KEY = web.AppKey("oauth", DiscordOAuth)`, `BOT_GUILDS_KEY = web.AppKey("bot_guilds", Callable[[], set[int]])`.
    - `routes: web.RouteTableDef` with `GET /login`, `GET /auth/callback`, `POST /logout`.
    - `@web.middleware async def require_owner(request, handler)`: public paths are `/login`, `/auth/callback`, and anything under `/static/`. Otherwise decode the cookie with `time.time()`; no valid session or `user_id != config.OWNER_ID` gives a redirect to `/login` for page paths and `401 {"error": "login required"}` for `/api/` paths. POST without a matching `X-CSRF-Token` gives `403 {"error": "bad csrf token"}`. On success sets `request["session"]`.

Behaviour:
- `/login`: random `state`, set cookie `oauth_state` (HttpOnly, Lax, 10 minutes), redirect to `AUTHORIZE_URL` with `client_id`, `response_type=code`, `scope=identify guilds`, `redirect_uri=config.REDIRECT_URI`, `state`.
- `/auth/callback`: `error` query param, or missing/mismatched `state`, gives a 400 plain page "Login was cancelled or expired. <a href="/login">Try again</a>." Then exchange the code and fetch the user. `user.id != OWNER_ID` gives a 403 page "This dashboard belongs to someone else." Otherwise the session's `guild_ids` are the user's guilds intersected with `BOT_GUILDS_KEY()`, sorted. `avatar_url` is `https://cdn.discordapp.com/avatars/{id}/{avatar}.png?size=64`, or `None` when `avatar` is null. Set the session cookie, delete `oauth_state`, redirect to `/`. `OAuthError` gives a 502 page "Discord didn't answer. Try again."
- `/logout`: delete the cookie, return `{"ok": true}`.

- [ ] **Step 1: Write the failing tests**

Use `aiohttp.test_utils.AioHTTPTestCase`. `get_application` builds an app with the middleware, `auth.routes`, a `/` handler returning "home", an `/api/ping` handler returning `{}` and a `POST /api/echo` handler. It sets `SECRET_KEY`, `BOT_GUILDS_KEY = lambda: {1, 2}`, and `OAUTH_KEY` set to a fake with fixed returns (`token="t"`, user `{"id": "7", "username": "jay", "avatar": None}`, guilds `[2, 3]`). Patch `config.OWNER_ID = 7`.

```python
async def test_page_redirects_when_logged_out(self):
    resp = await self.client.get("/", allow_redirects=False)
    self.assertEqual((resp.status, resp.headers["Location"]), (302, "/login"))

async def test_api_401_when_logged_out(self):
    self.assertEqual((await self.client.get("/api/ping")).status, 401)

async def test_login_sets_state_and_redirects_to_discord(self):
    resp = await self.client.get("/login", allow_redirects=False)
    self.assertTrue(resp.headers["Location"].startswith("https://discord.com/oauth2/authorize?"))
    self.assertIn("oauth_state", resp.cookies)

async def test_callback_rejects_wrong_state(self):
    await self.client.get("/login", allow_redirects=False)
    resp = await self.client.get("/auth/callback?code=c&state=wrong", allow_redirects=False)
    self.assertEqual(resp.status, 400)
    self.assertNotIn(SESSION_COOKIE, resp.cookies)

async def test_callback_cancelled(self):
    resp = await self.client.get("/auth/callback?error=access_denied", allow_redirects=False)
    self.assertEqual(resp.status, 400)

async def test_owner_logs_in_and_gets_shared_guilds(self):
    session = await self.login()  # helper: /login, read state, /auth/callback, decode cookie
    self.assertEqual((session.user_id, session.guild_ids), (7, (2,)))
    self.assertEqual((await self.client.get("/")).status, 200)

async def test_someone_else_is_refused(self):
    self.fake_oauth.user = {"id": "8", "username": "amogh", "avatar": None}
    resp = await self.login_response()
    self.assertEqual(resp.status, 403)
    self.assertNotIn(SESSION_COOKIE, resp.cookies)

async def test_post_needs_csrf(self):
    session = await self.login()
    self.assertEqual((await self.client.post("/api/echo")).status, 403)
    ok = await self.client.post("/api/echo", headers={"X-CSRF-Token": session.csrf})
    self.assertEqual(ok.status, 200)

async def test_cookie_for_old_owner_is_refused(self):
    await self.login()
    with mock.patch.object(config, "OWNER_ID", 99):
        self.assertEqual((await self.client.get("/api/ping")).status, 401)

async def test_discord_failure(self):
    self.fake_oauth.fail = True
    self.assertEqual((await self.login_response()).status, 502)
```

- [ ] **Step 2: Run to verify they fail**

Run: `python -m unittest tests.test_dashboard_auth -v`
Expected: `ImportError` for `auth`

- [ ] **Step 3: Implement `oauth.py` and `auth.py` per the Interfaces block**

Compare `state` with `hmac.compare_digest`. Both cookies `httponly=True, samesite="Lax"`, no `secure` (plain http on localhost).

- [ ] **Step 4: Run to verify they pass**

Run: `python -m unittest tests.test_dashboard_auth -v`
Expected: 10 tests, OK

- [ ] **Step 5: Commit**

```bash
git add idiot/dashboard/oauth.py idiot/dashboard/auth.py tests/test_dashboard_auth.py
git commit -m "Add Discord login for the dashboard"
```

---

### Task 4: Status and the JSON API

**Files:**
- Create: `idiot/dashboard/status.py`, `idiot/dashboard/api.py`
- Modify: `tests/fake_redis.py` (add `async def ping(self): return True`)
- Test: `tests/test_dashboard_status.py`

**Interfaces:**
- Consumes: `logtail.recent_problems`, `LogLine`; `Session` from `request["session"]`.
- Produces:
  - `status.py`: `HEARTBEAT_KEY = "idiot-voice:heartbeat"`; `async def collect_status(client, redis, voice_sessions: dict, guild_id: int | None, started_at: float, log_path: Path, now: float) -> dict` returning:

```python
{
  "bot": {"online": bool, "latency_ms": int | None, "servers": int, "uptime_seconds": int},
  "redis": {"online": bool},
  "voice_bridge": {"state": "running" | "stopped" | "unknown", "last_seen_seconds": int | None},
  "call": {"channel": str} | None,   # this guild's active call, from voice_sessions
  "problems": [{"time", "level", "source", "message"}, ...],  # up to 5
}
```

    Redis: `await redis.ping()`; any `Exception` (connection errors from redis.asyncio vary) means `online: False` and `voice_bridge.state = "unknown"`. Voice bridge is `"running"` when `HEARTBEAT_KEY` holds a millisecond timestamp less than 30 s old, otherwise `"stopped"`. `bot.online` is `client.is_ready() and not client.is_closed()`. Latency is `None` when `client.latency` is `inf` or NaN.
  - `api.py`: `routes` with `GET /api/me` returning `{"user": {"id", "name", "avatar_url"}, "bot": {"name", "avatar_url"}, "guilds": [{"id": str, "name": str, "icon_url": str | None}], "csrf": str}` (guilds are the session's `guild_ids` the bot can still see, with IDs as strings so JS doesn't round them), and `GET /api/status?guild=<id>` returning `collect_status(...)`. An unknown or not-allowed `guild` gives `call: None`, not an error. App keys used: `CLIENT_KEY`, `REDIS_KEY`, `VOICE_SESSIONS_KEY`, `STARTED_AT_KEY`, `LOG_PATH_KEY`, defined in `api.py`.

- [ ] **Step 1: Write the failing tests**

```python
class FakeClient:
    def __init__(self, ready=True, latency=0.042, guilds=3):
        self._ready, self.latency, self.guilds = ready, latency, [object()] * guilds
    def is_ready(self): return self._ready
    def is_closed(self): return False

class DeadRedis:
    async def ping(self): raise ConnectionError("down")
    async def get(self, key): raise ConnectionError("down")

class StatusTest(unittest.IsolatedAsyncioTestCase):
    async def test_all_up(self):
        redis = FakeRedis()
        await redis.set(HEARTBEAT_KEY, str(int(995 * 1000)))
        s = await collect_status(FakeClient(), redis, {}, None, started_at=900, log_path=MISSING, now=1000)
        self.assertEqual(s["bot"], {"online": True, "latency_ms": 42, "servers": 3, "uptime_seconds": 100})
        self.assertEqual(s["redis"], {"online": True})
        self.assertEqual(s["voice_bridge"], {"state": "running", "last_seen_seconds": 5})

    async def test_stale_heartbeat(self):
        redis = FakeRedis()
        await redis.set(HEARTBEAT_KEY, str(900 * 1000))
        s = await collect_status(FakeClient(), redis, {}, None, 900, MISSING, now=1000)
        self.assertEqual(s["voice_bridge"]["state"], "stopped")

    async def test_redis_down(self):
        s = await collect_status(FakeClient(), DeadRedis(), {}, None, 900, MISSING, now=1000)
        self.assertEqual(s["redis"], {"online": False})
        self.assertEqual(s["voice_bridge"], {"state": "unknown", "last_seen_seconds": None})

    async def test_not_connected_yet(self):
        s = await collect_status(FakeClient(ready=False, latency=float("inf")), FakeRedis(), {}, None, 900, MISSING, now=1000)
        self.assertEqual((s["bot"]["online"], s["bot"]["latency_ms"]), (False, None))

    async def test_active_call(self):
        session = types.SimpleNamespace(channel=types.SimpleNamespace(name="General"))
        s = await collect_status(FakeClient(), FakeRedis(), {5: session}, 5, 900, MISSING, now=1000)
        self.assertEqual(s["call"], {"channel": "General"})
```

- [ ] **Step 2: Run to verify they fail**

Run: `python -m unittest tests.test_dashboard_status -v`
Expected: `ImportError` for `status`

- [ ] **Step 3: Implement `collect_status` and `api.py` per the Interfaces block**

- [ ] **Step 4: Run to verify they pass**

Run: `python -m unittest tests.test_dashboard_status -v`
Expected: 5 tests, OK

- [ ] **Step 5: Commit**

```bash
git add idiot/dashboard/status.py idiot/dashboard/api.py tests/fake_redis.py tests/test_dashboard_status.py
git commit -m "Add dashboard status API"
```

---

### Task 5: Server wiring and startup

**Files:**
- Create: `idiot/dashboard/server.py`
- Modify: `idiot/main.py` (`_start_background_tasks`: append `dashboard_server.start(client)` to `jobs`), `.env.example`, `README.md`
- Test: `tests/test_dashboard_server.py`

**Interfaces:**
- Consumes: everything above; `idiot.voice.bridge.redis_voice_sessions`; `idiot.logs.LOG_PATH`.
- Produces:
  - `build_app(client, redis, oauth: DiscordOAuth, secret: bytes, started_at: float, log_path: Path) -> web.Application`: middlewares `[security_headers, auth.require_owner]`; routes `auth.routes`, `api.routes`, `GET /` serving `static/index.html`, static route `/static/`. `BOT_GUILDS_KEY` is `lambda: {g.id for g in client.guilds}`.
  - `security_headers` middleware sets `Content-Security-Policy: default-src 'self'; img-src 'self' https://cdn.discordapp.com; frame-ancestors 'none'` and `X-Content-Type-Options: nosniff`.
  - `async def start(client) -> None`: returns after one log line (`log.warning`) when `CLIENT_SECRET` or `OWNER_ID` is missing. Otherwise loads the secret, builds the app with `redis.asyncio.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379"))`, starts `web.AppRunner` and `web.TCPSite(runner, "127.0.0.1", config.PORT)`, and logs `Dashboard on http://localhost:<port>`. `OSError` from binding is logged as one line and returns. This and `api`'s Redis ping are the only places that catch broadly.

- [ ] **Step 1: Write the failing tests**

```python
class StartTest(unittest.IsolatedAsyncioTestCase):
    async def test_missing_config_logs_and_returns(self):
        with mock.patch.object(config, "CLIENT_SECRET", None), self.assertLogs("claude-bot", "WARNING") as logs:
            await server.start(FakeClient())
        self.assertIn("DISCORD_CLIENT_SECRET", logs.output[0])

    async def test_port_in_use_logs_and_returns(self):
        blocker = socket.socket(); blocker.bind(("127.0.0.1", 0)); blocker.listen()
        port = blocker.getsockname()[1]
        with mock.patch.multiple(config, CLIENT_SECRET="s", OWNER_ID=7, PORT=port), \
             mock.patch.object(config, "SECRET_PATH", Path(tempdir) / "secret"), \
             self.assertLogs("claude-bot", "WARNING"):
            await server.start(FakeClient())
        blocker.close()

class AppTest(AioHTTPTestCase):
    async def test_static_is_public_and_has_csp(self):
        resp = await self.client.get("/static/app.css")
        self.assertEqual(resp.status, 200)
        self.assertIn("default-src 'self'", resp.headers["Content-Security-Policy"])
```

- [ ] **Step 2: Run to verify they fail**

Run: `python -m unittest tests.test_dashboard_server -v`
Expected: `ImportError` for `server`

- [ ] **Step 3: Implement `server.py`, add it to `main.py`, add the setup docs**

`.env.example` gains a commented block:

```
# Optional: dashboard at http://localhost:8080
# DISCORD_CLIENT_SECRET=
# DASHBOARD_OWNER_ID=
# DASHBOARD_PORT=8080
```

README gets a short "Dashboard" section: Discord Developer Portal, your app, OAuth2, add redirect `http://localhost:8080/auth/callback`, copy the client secret, put your own user ID in `DASHBOARD_OWNER_ID`, restart, open the URL.

Create an empty `idiot/dashboard/static/app.css` so the test has a file (Task 6 fills it).

- [ ] **Step 4: Run all tests**

Run: `python -m unittest -v`
Expected: all tests OK, including the existing ones

- [ ] **Step 5: Commit**

```bash
git add idiot/dashboard/server.py idiot/dashboard/static idiot/main.py .env.example README.md tests/test_dashboard_server.py
git commit -m "Start the dashboard with the bot"
```

---

### Task 6: Page layout and Overview

**Files:**
- Create: `idiot/dashboard/static/index.html`, `app.css`, `app.js`, `icons.svg`, `fonts/InterVariable.woff2`, `fonts/LICENSE.txt` (OFL)

**Interfaces:**
- Consumes: `GET /api/me`, `GET /api/status?guild=`, `POST /logout` with `X-CSRF-Token`.

Layout, following the reference screenshot:

```
┌ top bar (56px) ───────────────────────────────────────────────────┐
│ [bot avatar 28px] Idiot     [server icon] Server name ▾    [you ▾] │
├ sidebar 240px ┬ main (max-width 1100px, 32px padding) ────────────┤
│ ▣ Overview    │ Overview                                           │
│               │ ┌ Bot ─────────┐ ┌ Redis ───────┐ ┌ Voice bridge ┐ │
│               │ │ ● Online      │ │ ● Online     │ │ ● Running    │ │
│               │ │ 42 ms · 3 srv │ │              │ │ seen 4s ago  │ │
│               │ │ up 2h 14m     │ │              │ │ In: General  │ │
│               │ └───────────────┘ └──────────────┘ └──────────────┘ │
│               │ ┌ Recent problems ─────────────────────────────────┐│
│               │ │ 16:02  ERROR   discord.client  Ignoring exception││
│               │ │ (or "Nothing in the log.")                       ││
│               │ └──────────────────────────────────────────────────┘│
└───────────────┴────────────────────────────────────────────────────┘
```

- Wordmark "Idiot" in Inter 600, 18px. Body Inter 400, 14px. Card titles 13px, muted, uppercase not used.
- Cards: `#2a2d33`, 1px `#363a41` border, 8px radius, 20px padding, no shadow.
- Status dot: 8px circle; green `#3fb950` online/running, red `#f85149` offline/stopped, grey `#9a9ea6` unknown.
- Server picker is a native `<select>` styled to match. Choice is saved in `localStorage` under `idiot.guild`, falling back to the first guild. With no shared guilds it shows "No servers".
- User menu has one item, "Log out": POST `/logout` with the CSRF header, then go to `/login`.
- `app.js` loads `/api/me` once, then `/api/status` immediately and every 5 s. Any 401 sends you to `/login`. A failed fetch shows a thin amber bar, "Can't reach the bot", until the next success. Text goes in with `textContent`, never `innerHTML` with data.
- Only the Overview link in the sidebar for now. Later stages add theirs.
- `icons.svg` is a sprite with only the icons used: `layout-dashboard`, `chevron-down`, `log-out` (Lucide, ISC licence in a comment at the top).
- Download Inter from the official release (rsms/inter, `InterVariable.woff2`) and include its OFL licence.

- [ ] **Step 1: Build the files above**

- [ ] **Step 2: Check it in the browser**

Run: `python bot.py` with the env values set. Open `http://localhost:8080`.
Expected:
- You're sent to Discord, then back logged in.
- Bot avatar and "Idiot" show in the top left. Server list shows your shared servers.
- The cards update. Stopping Redis turns its dot red within 5 s, and the page keeps working.
- Log out returns to the login page.
- Logging in with another Discord account shows "This dashboard belongs to someone else."
- The browser console has no CSP errors.

- [ ] **Step 3: Commit**

```bash
git add idiot/dashboard/static
git commit -m "Add dashboard layout and Overview page"
```

---

### Task 7: Voice bridge heartbeat

**Files:**
- Create: `idiot-voice/src/heartbeat.ts`
- Modify: `idiot-voice/src/index.ts` (call `startHeartbeat(REDIS_URL)` inside `client.once("ready", ...)`)

**Interfaces:**
- Produces: `export function startHeartbeat(redisUrl: string): void`. Every 10 s it runs `SET idiot-voice:heartbeat <Date.now()> EX 30` on its own ioredis connection. Errors are logged at most once a minute and never thrown.

- [ ] **Step 1: Implement and type-check**

Run: `cd idiot-voice && npx tsc --noEmit -p tsconfig.json`
Expected: no errors

- [ ] **Step 2: Check it end to end**

Run `start.bat`, open the dashboard.
Expected: voice bridge card shows "Running". Closing the idiot-voice window turns it "Stopped" within about 35 s.

- [ ] **Step 3: Commit**

```bash
git add idiot-voice/src/heartbeat.ts idiot-voice/src/index.ts
git commit -m "Write a heartbeat from idiot-voice for the dashboard"
```
