# Idiot dashboard: design

## Why

Jay runs Idiot and pays for its Claude usage. Right now the only way to see
spending, change limits, turn features off or check what moderation is doing
is to edit `.env`, restart, run slash commands or read `logs/bot.log`. The
dashboard puts all of that in one page in the browser, so spam and runaway
spending can be spotted and stopped quickly.

## Goals

- See Claude API spend live, with graphs, and change the rate limits.
- Turn chat, voice, moderation and each game group on or off per server,
  without a restart.
- Control what Idiot does in voice calls.
- Run the AI moderation from the page: settings, recent cases, lockdown.
- See moderation graphs and a ranking of the rowdiest users.
- Read the logs.
- Get notified when something needs attention.

## Non-goals

- More than one user. Only Jay's Discord account can log in.
- Reaching it from another computer or phone. It listens on `127.0.0.1` only.
- New moderation features such as word or invite filters. The dashboard
  controls the AI moderation that already exists.
- Tracking Gemini (moderation) spend. Only Claude spend is shown.
- Changing anything in the economy, pets or other game data.

## Anti-goals

- **Looking AI-generated.** No glows, gradients, blurred colour blobs,
  glassmorphism, emoji in the UI or "✨ Welcome back!" copy. Flat dark
  surfaces, one blue accent, Inter, plain wording.
- **Code that reads as AI-generated.** No comments that narrate what the next
  line does, no long chatty docstrings, no `try/except Exception` wrapped around
  everything, no helpers used once, no "enhanced/robust/seamless" wording, no
  emoji in code, no dead code. Small files with one job each, names that say
  what they are, comments only where the reason isn't obvious.
- **Taking the bot down.** A dashboard bug must not stop the bot replying.

## Constraints

- Python, inside the bot process. `aiohttp` is already a dependency; nothing new
  is installed on the Python side.
- Redis is already required (voice bridge, moderation). It is where new data is
  kept. If Redis is down, the bot uses default settings and the dashboard says
  Redis is offline.
- `/joincall` and `/leavecall` are registered by `idiot-voice` (TypeScript), not
  Python, so turning voice off has to be checked on that side too.
- Today only @mention replies record their cost (`idiot/chat/replies.py`).
  Reactions (`chat/reactions.py`) and the four voice calls (`voice/replies.py`)
  don't, so "live spend" would be wrong until they do.
- Moderation history is stored per user (`moderation:history:{user_id}`), not
  per server, and only the last 50 entries. A per-server ranking needs its own
  data.
- Moderation settings are module-level constants in `moderation/engine.py`, read
  once from env at import.

## Approaches

- **A. Inside the bot, plain HTML/CSS/JS (chosen).** The aiohttp web server
  runs in the bot process. Reads live in-memory state directly, no new process,
  `start.bat` unchanged. If the bot is down, so is the dashboard.
- **B. Separate program over Redis.** Survives bot crashes, but all in-memory
  state has to move to Redis first, and it's a fourth thing to run.
- **C. Inside the bot with a React front end.** Needs a build step, and pushes
  toward the generic look we want to avoid.

Jay picked A.

## Design

### Running it

- `idiot/dashboard/` package. `server.py` starts an `aiohttp.web` app on
  `127.0.0.1:DASHBOARD_PORT` (default 8080) as one of the bot's background
  tasks in `main.py`. If it fails to start (port taken, missing secret), log it
  and keep the bot running.
- New `.env` values: `DISCORD_CLIENT_SECRET`, `DASHBOARD_OWNER_ID`,
  `DASHBOARD_PORT`. The client ID is the bot's own application ID. Missing
  secret or owner ID means the dashboard doesn't start, with one log line
  saying which.
- README gets a short section: add `http://localhost:8080/auth/callback` as a
  redirect in the Discord developer portal, fill in the two values, open the
  page.

### Login

- Discord OAuth2 code flow, scopes `identify guilds`, with a `state` value to
  stop forged callbacks.
- After the callback, the Discord user ID must equal `DASHBOARD_OWNER_ID`;
  anyone else gets a "not allowed" page.
- Session is a signed cookie (HMAC, `HttpOnly`, `SameSite=Strict`), 7 days. The
  signing key is generated once and stored in `data/dashboard_secret` (already
  gitignored).
- Every request that changes something is a POST and must carry the session's
  CSRF token in a header.
- Server picker: the servers both Jay and Idiot are in.

### Look

Layout follows the reference screenshot: top bar with Idiot's avatar and
"Idiot" in Inter, server picker, user menu; sidebar of sections; cards in the
main area.

- Avatar comes from the bot's own Discord profile picture at runtime, so no
  image file is added to the repo.
- Colours: page `#1e2024`, sidebar/cards `#2a2d33`, borders `#363a41`, text
  `#e6e7e9`, muted text `#9a9ea6`, accent `#3b9eff`. Red/amber/green only for
  status.
- Inter and the small icon set (Lucide, ISC licence) and Chart.js are saved in
  `idiot/dashboard/static/`, so the page works without a CDN.
- Numbers on the page refresh every 5 seconds by polling JSON endpoints.

### Pages

Global means "the same on every server"; per server means it changes with the
server picker.

1. **Overview**: spend today and this hour, active lockouts, flags today,
   feature on/off summary, bot / Redis / voice bridge status, last 5 warnings
   or errors.
2. **Spending & limits** (global)
   - Graphs: spend per hour for the last 24 hours and per day for the last 30,
     split by source (mentions, reactions, voice).
   - Table of users by spend this hour, against the hourly limit, with
     "reset" per user.
   - Edit: hourly budget, exempt users, spam count / window / lockout length.
   - Active spam lockouts with time left and "unlock".
3. **Features** (per server): on/off for chat replies, random reactions, voice,
   moderation, and each command group (economy, games, gambling, crypto, meme,
   restaurant, pets, activities). A disabled command replies, privately,
   "that's turned off on this server".
4. **Voice** (per server): replies on/off, comments on joins and leaves (chance),
   reacting to the text channel (chance), TTS voice, and "leave call now" when
   he's in one.
5. **Moderation** (per server)
   - Settings: on/off, flag threshold, delete threshold, quarantine on/off and
     threshold, image moderation on/off, raid detection on/off, shadow mode,
     mod-log channel, lockdown / unlock.
   - Cases: recent flagged and deleted messages from the existing decision
     records, with the existing "correct" / "false positive" feedback.
   - Graphs: flags and deletions per day for 30 days, and by category.
6. **Rowdiness** (per server): users ranked by a score built from their
   moderation results in the last 30 days (sum of confidence of flagged
   messages, deletions weighted more), with flag count, deletion count and
   spam lockouts beside it. Click a user to see their recent cases and reset
   their history.
7. **Logs**: tail of `logs/bot.log` and `logs/idiot-voice.log`, filter by level,
   search, auto-scroll.
8. **Notifications** (global): bell in the top bar with unread items, and a DM
   from Idiot to Jay. Choose which events send a DM: spam lockout, a user over
   the hourly budget, total spend over a daily amount, raid alert, quarantine,
   errors in the log.

### Data

- **Settings**: Redis hash `dashboard:settings:global` and
  `dashboard:settings:{guild_id}`. `idiot/settings.py` reads them with the
  current `.env` / config value as the default, caches for a few seconds, and
  is the one place the bot asks. `idiot-voice` reads the voice switch from the
  same hash before joining.
- **Spend**: one `record_spend(source, user_id, guild_id, usage)` used by every
  Claude call. Writes per-hour totals by source to Redis (kept 35 days) and keeps
  the existing in-memory per-user hourly budget.
- **Rowdiness**: when moderation decides on a message, it also adds to
  `dashboard:rowdy:{guild_id}` (per-user, per-day scores, kept 35 days).
  Spam lockouts are counted the same way.
- **Notifications**: Redis list `dashboard:notifications`, last 200 kept.

### Tests

Unit tests, like the existing ones, using `tests/fake_redis.py` for: session
signing and expiry, owner check, CSRF check, settings fallback to defaults,
spend totals by hour, rowdiness score, command-group switch blocking a
command. Pages are checked by running the bot and clicking through them.

## Build order

1. Login, layout, server picker, Overview with status only.
2. Spend recording for every Claude call, Spending & limits page.
3. Settings store, Features, Voice and Moderation pages, voice switch in
   `idiot-voice`.
4. Moderation graphs, Rowdiness, Logs.
5. Notifications.

Each stage is usable on its own.

## Calls made without asking

- Port 8080, 5-second polling rather than a live push connection.
- Settings live in Redis so the TypeScript voice program can read them too.
- Disabled commands still appear in Discord but reply that they're off, since
  removing them needs a command re-sync per server.
- Rowdiness score formula above.
- The avatar is fetched from Discord instead of saving the watermarked image.
- The list of notification events above.
