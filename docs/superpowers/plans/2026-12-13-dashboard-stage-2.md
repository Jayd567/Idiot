# Dashboard Stage 2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every Claude call records what it cost, and the dashboard gets a Spending & limits page: spend graphs, this hour's spend per user with reset, editable budget/exempt/spam settings, and active spam lockouts with unlock.

**Architecture:** All Claude calls go through one `create_message(source, ...)` in `idiot/claude.py`, which adds the cost to an in-memory, thread-safe tally in `idiot/spend.py`; a background task flushes the tally to Redis hour and day hashes every 10 s. Rate-limit settings move from fixed config constants to `idiot/settings.py`: in-memory values read synchronously by the bot, saved to a Redis hash by the dashboard and loaded back at startup. The page adds a hash-routed Spending view drawn with Chart.js.

**Tech Stack:** Python 3.13, aiohttp, redis.asyncio, unittest; Chart.js 4.6.3 (`chart.umd.min.js`, MIT, vendored); vanilla JS/CSS.

**Spec:** `docs/superpowers/specs/2026-12-13-dashboard-design.md` (Pages → 2, Data → Settings and Spend). Builds on stage 1 (`docs/superpowers/plans/2026-12-13-dashboard-stage-1.md`), branch `dashboard`.

## Global Constraints

- Everything from stage 1's Global Constraints still holds: localhost only, owner only, POST + `X-CSRF-Token` for changes, no CDN, the colours, no AI-generated look in UI or code, `python -m unittest`.
- Spend sources are exactly `"mention"`, `"reaction"`, `"voice"`. Gemini (moderation) spend is not tracked.
- Spend history kept 35 days in Redis. Hour key `spend:hour:<epoch_hour>`, day key `spend:day:<YYYY-MM-DD>` (local time), both hashes of source → dollars.
- Settings hash `dashboard:settings:global`, field → JSON value. Defaults are the current `idiot/config.py` values, so behaviour is unchanged until something is saved.
- Chart series colours, validated with the dataviz validator on the card surface `#2a2d33` (all checks pass): mention `#3b9eff`, reaction `#e76624`, voice `#00a888`. Stacked bars, legend shown, 2px card-colour gap between segments, 4px top radius, recessive grid, hover tooltip listing each source and the total, and a table view under each chart.
- The bot must never wait on Redis to reply: recording spend is in-memory only.

## Review Focus

1. **Redis down while Claude calls happen**: spend stays in memory and is written once Redis is back; nothing is lost and replies aren't delayed. Tested in Task 2.
2. **Bad settings input** (negative or text budget, spam count of 0 or 10,000, exempt IDs that aren't numbers): 400 with a message per field and nothing saved. Tested in Tasks 1 and 4.
3. **Restart after saving settings**: the saved values come back. Tested in Task 1.
4. **Unlock or reset a user who isn't locked or has spent nothing**: harmless 200, not an error. Tested in Tasks 3 and 4.
5. **A Claude call that raises**: no spend is recorded and the caller's existing error handling still runs. Tested in Task 2.

---

## File map

| File | Job |
|---|---|
| `idiot/settings.py` (new) | Rate-limit settings: defaults, validation, Redis save/load |
| `idiot/spend.py` (new) | Spend tally, flush to Redis, hourly/daily totals |
| `idiot/claude.py` | Gains `create_message(source, **kwargs)` |
| `idiot/chat/replies.py`, `idiot/chat/reactions.py`, `idiot/voice/replies.py` | Use `create_message` |
| `idiot/chat/budget.py` | Reads settings; gains spend/lockout helpers; `usage_cost_usd` moves to `spend.py` |
| `idiot/chat/handler.py` | Reads budget and exempt list from settings |
| `idiot/main.py` | Starts settings load and spend flush |
| `idiot/dashboard/spending.py` (new) | `/api/spending` routes |
| `idiot/dashboard/server.py` | Registers the routes |
| `idiot/dashboard/static/*` | Spending view, Overview spend tiles, Chart.js |
| `tests/fake_redis.py` | Gains `hset`, `hgetall`, `hincrbyfloat` |

---

### Task 1: Settings store

**Files:**
- Create: `idiot/settings.py`
- Modify: `idiot/chat/budget.py`, `idiot/chat/handler.py`, `tests/fake_redis.py`
- Test: `tests/test_settings.py`

**Interfaces:**
- Produces (`idiot/settings.py`):
  - `KEY = "dashboard:settings:global"`
  - `FIELDS: dict[str, Field]`, where `@dataclass(frozen=True) class Field: default: object; parse: Callable[[object], object]` and `parse` raises `ValueError` with a user-facing message. Fields and rules:
    - `mention_hourly_budget_usd`: number, 0 to 10. Default `config.MENTION_HOURLY_BUDGET_USD`.
    - `mention_budget_exempt_user_ids`: list of user IDs. Accepts a list of digit strings or ints and returns `list[int]`. Default `sorted(config.MENTION_BUDGET_EXEMPT_USER_IDS)`.
    - `mention_spam_max`: whole number, 2 to 100. Default `config.MENTION_SPAM_MAX`.
    - `mention_spam_window_seconds`: whole number, 10 to 3600. Default `config.MENTION_SPAM_WINDOW_SECONDS`.
    - `mention_spam_lockout_seconds`: whole number, 60 to 86400. Default `config.MENTION_SPAM_LOCKOUT_SECONDS`.
  - `get(name: str)`: the current value. Synchronous, no I/O.
  - `current() -> dict`: every field and its value.
  - `validate(values: dict) -> tuple[dict, dict]`: returns `(clean, errors)`. Unknown fields give `errors[name] = "unknown setting"`.
  - `async save(redis, values: dict) -> dict`: validates and raises `SettingsError(errors)` if anything is wrong, saving nothing. Otherwise HSETs JSON values and updates memory only after Redis succeeds. Returns `current()`.
  - `async load(redis) -> None`: reads the hash into memory. Fields that fail to parse are skipped with a warning.
  - `async load_forever(redis) -> None`: tries `load`; on Redis/OS error, waits 30 s and tries again; returns after the first success.
- `budget.check_spam` reads the three spam settings via `settings.get`. `handler` reads `mention_hourly_budget_usd` and `mention_budget_exempt_user_ids` via `settings.get`.

- [ ] **Step 1: Write the failing tests**

```python
class SettingsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        settings._values.clear()  # back to defaults

    def test_defaults_match_config(self):
        self.assertEqual(settings.get("mention_spam_max"), config.MENTION_SPAM_MAX)
        self.assertEqual(settings.get("mention_hourly_budget_usd"), config.MENTION_HOURLY_BUDGET_USD)

    def test_validate_rejects_each_bad_field(self):
        clean, errors = settings.validate({
            "mention_hourly_budget_usd": -1, "mention_spam_max": 10_000,
            "mention_spam_window_seconds": "abc", "mention_budget_exempt_user_ids": ["12", "x"],
            "nope": 1,
        })
        self.assertEqual(set(errors), {"mention_hourly_budget_usd", "mention_spam_max",
                                       "mention_spam_window_seconds", "mention_budget_exempt_user_ids", "nope"})
        self.assertEqual(clean, {})

    def test_validate_cleans_types(self):
        clean, errors = settings.validate({"mention_hourly_budget_usd": "0.10", "mention_budget_exempt_user_ids": ["12", 34]})
        self.assertEqual((clean, errors), ({"mention_hourly_budget_usd": 0.10, "mention_budget_exempt_user_ids": [12, 34]}, {}))

    async def test_save_then_load_round_trip(self):
        redis = FakeRedis()
        await settings.save(redis, {"mention_spam_max": 8})
        settings._values.clear()
        await settings.load(redis)
        self.assertEqual(settings.get("mention_spam_max"), 8)

    async def test_bad_save_changes_nothing(self):
        redis = FakeRedis()
        with self.assertRaises(settings.SettingsError):
            await settings.save(redis, {"mention_spam_max": 8, "mention_spam_window_seconds": 1})
        self.assertEqual(settings.get("mention_spam_max"), config.MENTION_SPAM_MAX)
        self.assertEqual(await redis.hgetall(settings.KEY), {})

    async def test_corrupt_stored_value_is_skipped(self):
        redis = FakeRedis()
        await redis.hset(settings.KEY, mapping={"mention_spam_max": "not json", "mention_spam_window_seconds": "30"})
        await settings.load(redis)
        self.assertEqual(settings.get("mention_spam_max"), config.MENTION_SPAM_MAX)
        self.assertEqual(settings.get("mention_spam_window_seconds"), 30)

    async def test_spam_check_uses_saved_lockout(self):
        await settings.save(FakeRedis(), {"mention_spam_lockout_seconds": 60})
        budget._recent_mentions.clear(); budget._spam_lockout_until.clear()
        for i in range(settings.get("mention_spam_max")):
            budget.check_spam(1, now=i)
        self.assertEqual(budget.check_spam(1, now=settings.get("mention_spam_max") + 61), (False, False))
```

`FakeRedis` gains `async hset(key, mapping)`, `async hgetall(key) -> dict[bytes, bytes]` (`{}` when missing) and `async hincrbyfloat(key, field, amount)`.

- [ ] **Step 2: Run to verify they fail**

Run: `python -m unittest tests.test_settings -v`
Expected: `ModuleNotFoundError: No module named 'idiot.settings'`

- [ ] **Step 3: Implement `idiot/settings.py` and switch `budget.py` and `handler.py` to `settings.get`**

`_values: dict[str, object]` holds only saved overrides; `get` falls back to `FIELDS[name].default`. Budget parse uses `float()` and rejects NaN. Whole-number fields accept ints or digit strings, not `True`/`False`.

- [ ] **Step 4: Run tests**

Run: `python -m unittest tests.test_settings tests.test_spam_lockout -v`
Expected: all OK (existing spam tests still pass on defaults)

- [ ] **Step 5: Commit**

```bash
git add idiot/settings.py idiot/chat/budget.py idiot/chat/handler.py tests/fake_redis.py tests/test_settings.py
git commit -m "Move rate-limit settings into a store the dashboard can change"
```

---

### Task 2: Spend recording for every Claude call

**Files:**
- Create: `idiot/spend.py`
- Modify: `idiot/claude.py`, `idiot/chat/replies.py`, `idiot/chat/reactions.py`, `idiot/voice/replies.py` (the 4 `messages.create` calls), `idiot/chat/budget.py` (`usage_cost_usd` moves out), `idiot/main.py`
- Test: `tests/test_spend.py`

**Interfaces:**
- Consumes: `settings.load_forever` (Task 1).
- Produces (`idiot/spend.py`):
  - `SOURCES = ("mention", "reaction", "voice")`, `KEEP_SECONDS = 35 * 86400`, `FLUSH_SECONDS = 10`
  - `usage_cost_usd(usage) -> float` (moved unchanged from `budget.py`; `budget.py` imports it from here)
  - `record(source: str, cost_usd: float, now: float | None = None) -> None`: thread-safe (`threading.Lock`), in memory only. Raises `ValueError` on an unknown source.
  - `async flush(redis) -> None`: takes the pending tally; for each `(hour, source)` it does `HINCRBYFLOAT` on `spend:hour:<hour>` and on `spend:day:<local date of that hour>`, then `EXPIRE` both for `KEEP_SECONDS`. If Redis raises, whatever wasn't written goes back into the pending tally, and the error propagates.
  - `async flush_forever(redis) -> None`: every `FLUSH_SECONDS`, calls `flush`, logging Redis/OS errors at most once every 5 minutes.
  - `async hourly_totals(redis, now: float, hours: int = 24) -> list[dict]`: oldest first, `{"start": epoch_seconds_of_hour, "mention": float, "reaction": float, "voice": float}`, with pending added.
  - `async daily_totals(redis, now: float, days: int = 30) -> list[dict]`: oldest first, `{"day": "YYYY-MM-DD", ...sources}`, local dates, pending added.
- Produces (`idiot/claude.py`): `create_message(source: str, **kwargs)`, which calls `client_anthropic.messages.create(**kwargs)`, records the cost, and returns the response. If the call raises, nothing is recorded.
- Call sites: `chat/replies.py` uses `"mention"` and keeps its `record_mention_spend` call. `chat/reactions.py` uses `"reaction"`. All four in `voice/replies.py` use `"voice"`.
- `main.py` `_start_background_tasks` adds `spend.flush_forever(r)` and `settings.load_forever(r)`, where `r = aioredis.from_url(REDIS_URL, socket_connect_timeout=0.5, socket_timeout=1, retry=None)`. This is the same pattern as `dashboard_redis` in `idiot/dashboard/server.py`. Move that function to `idiot/redis_client.py` as `quick_redis(url: str)` and use it in both places.

- [ ] **Step 1: Write the failing tests**

```python
HOUR = 3600 * 500_000  # a whole hour, far from now

class SpendTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        spend._pending.clear()

    async def test_record_then_flush(self):
        redis = FakeRedis()
        spend.record("mention", 0.25, now=HOUR + 10)
        spend.record("mention", 0.25, now=HOUR + 20)
        spend.record("voice", 1.0, now=HOUR + 30)
        await spend.flush(redis)
        self.assertEqual(await redis.hgetall(f"spend:hour:{HOUR // 3600}"), {b"mention": b"0.5", b"voice": b"1.0"})
        self.assertEqual(spend._pending, {})

    async def test_unknown_source(self):
        with self.assertRaises(ValueError):
            spend.record("gemini", 1.0)

    async def test_redis_down_keeps_pending(self):
        spend.record("reaction", 0.1, now=HOUR)
        with self.assertRaises(ConnectionError):
            await spend.flush(DeadRedis())
        redis = FakeRedis()
        await spend.flush(redis)
        self.assertEqual(await redis.hgetall(f"spend:hour:{HOUR // 3600}"), {b"reaction": b"0.1"})

    async def test_hourly_totals_include_pending_and_fill_gaps(self):
        redis = FakeRedis()
        now = HOUR + 100
        spend.record("mention", 1.0, now=now - 3600)
        await spend.flush(redis)
        spend.record("voice", 2.0, now=now)
        totals = await spend.hourly_totals(redis, now, hours=3)
        self.assertEqual([t["start"] for t in totals], [HOUR - 7200, HOUR - 3600, HOUR])
        self.assertEqual([(t["mention"], t["voice"]) for t in totals], [(0, 0), (1.0, 0), (0, 2.0)])

    async def test_daily_totals(self):
        redis = FakeRedis()
        now = time.time()
        spend.record("reaction", 0.5, now=now)
        await spend.flush(redis)
        totals = await spend.daily_totals(redis, now, days=2)
        self.assertEqual(totals[-1]["day"], time.strftime("%Y-%m-%d", time.localtime(now)))
        self.assertEqual(totals[-1]["reaction"], 0.5)

    def test_record_is_thread_safe(self):
        threads = [threading.Thread(target=lambda: [spend.record("voice", 0.01, now=HOUR) for _ in range(1000)]) for _ in range(8)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertAlmostEqual(spend._pending[(HOUR // 3600, "voice")], 80.0)

class CreateMessageTest(unittest.TestCase):
    def test_records_cost(self):
        usage = types.SimpleNamespace(input_tokens=1_000_000, output_tokens=0, cache_creation_input_tokens=0, cache_read_input_tokens=0)
        with mock.patch.object(claude.client_anthropic.messages, "create", return_value=types.SimpleNamespace(usage=usage)):
            claude.create_message("reaction", model="m", max_tokens=1, messages=[])
        self.assertAlmostEqual(sum(spend._pending.values()), config.PRICE_INPUT_PER_MTOK)

    def test_failed_call_records_nothing(self):
        with mock.patch.object(claude.client_anthropic.messages, "create", side_effect=RuntimeError("api down")):
            with self.assertRaises(RuntimeError):
                claude.create_message("mention", model="m", max_tokens=1, messages=[])
        self.assertEqual(spend._pending, {})
```

`DeadRedis` is the one in `tests/test_dashboard_status.py`, extended with `hincrbyfloat` and `expire` that raise `ConnectionError`. `FakeRedis.hincrbyfloat` stores as a float and `hgetall` returns `repr(float)` bytes.

- [ ] **Step 2: Run to verify they fail**

Run: `python -m unittest tests.test_spend -v`
Expected: `ModuleNotFoundError: No module named 'idiot.spend'`

- [ ] **Step 3: Implement `spend.py`, `create_message`, `quick_redis`, the call-site changes and `main.py` wiring**

`_pending: dict[tuple[int, str], float]` keyed by `(epoch_hour, source)`. `flush` swaps `_pending` for an empty dict under the lock, writes, and on error merges the unwritten entries back under the lock. Totals read with one `hgetall` per hour or day key.

- [ ] **Step 4: Run all tests**

Run: `python -m unittest`
Expected: all OK

- [ ] **Step 5: Commit**

```bash
git add idiot/spend.py idiot/redis_client.py idiot/claude.py idiot/chat idiot/voice/replies.py idiot/main.py idiot/dashboard/server.py tests
git commit -m "Record the cost of every Claude call"
```

---

### Task 3: Spend and lockout helpers in the budget module

**Files:**
- Modify: `idiot/chat/budget.py`
- Test: `tests/test_budget_admin.py`

**Interfaces:**
- Produces (`idiot/chat/budget.py`):
  - `mention_spend_this_hour(now: float | None = None) -> dict[int, float]`: user ID to dollars for the current hour only.
  - `reset_mention_spend(user_id: int) -> None`: clears that user's spend and their "already told" flag for this hour. Does nothing if absent.
  - `active_lockouts(now: float | None = None) -> dict[int, int]`: user ID to whole seconds left, for lockouts still running. Expired entries are dropped from `_spam_lockout_until`.
  - `unlock(user_id: int) -> None`: removes the lockout and the user's recent-mention timestamps. Does nothing if absent.

- [ ] **Step 1: Write the failing tests**

```python
class BudgetAdminTest(unittest.TestCase):
    def setUp(self):
        budget._mention_spend.clear(); budget._recent_mentions.clear(); budget._spam_lockout_until.clear()

    def test_spend_this_hour_ignores_old_hours(self):
        with mock.patch("time.time", return_value=7200.0):
            budget.record_mention_spend(1, 0.03)
        with mock.patch("time.time", return_value=3 * 3600.0):
            budget.record_mention_spend(2, 0.01)
            self.assertEqual(budget.mention_spend_this_hour(), {2: 0.01})

    def test_reset(self):
        budget.record_mention_spend(1, 0.05)
        budget.mention_bucket(1)[2] = True
        budget.reset_mention_spend(1)
        self.assertEqual(budget.mention_bucket(1)[1:], [0.0, False])
        budget.reset_mention_spend(999)  # nothing to reset

    def test_lockouts_and_unlock(self):
        for i in range(settings.get("mention_spam_max")):
            budget.check_spam(1, now=i)
        self.assertEqual(budget.active_lockouts(now=100), {1: settings.get("mention_spam_lockout_seconds") - 100 + settings.get("mention_spam_max") - 1})
        budget.unlock(1)
        self.assertEqual(budget.active_lockouts(now=100), {})
        self.assertEqual(budget.check_spam(1, now=101), (False, False))
        budget.unlock(999)

    def test_expired_lockout_disappears(self):
        budget._spam_lockout_until[1] = 50.0
        self.assertEqual(budget.active_lockouts(now=100), {})
        self.assertNotIn(1, budget._spam_lockout_until)
```

- [ ] **Step 2: Run to verify they fail**

Run: `python -m unittest tests.test_budget_admin -v`
Expected: `AttributeError: module 'idiot.chat.budget' has no attribute 'mention_spend_this_hour'`

- [ ] **Step 3: Implement the four functions in `budget.py`**

- [ ] **Step 4: Run to verify they pass**

Run: `python -m unittest tests.test_budget_admin -v`
Expected: 4 tests, OK

- [ ] **Step 5: Commit**

```bash
git add idiot/chat/budget.py tests/test_budget_admin.py
git commit -m "Add spend and lockout helpers for the dashboard"
```

---

### Task 4: Spending API

**Files:**
- Create: `idiot/dashboard/spending.py`
- Modify: `idiot/dashboard/server.py` (`app.add_routes(spending.routes)`)
- Test: `tests/test_dashboard_spending.py`

**Interfaces:**
- Consumes: `spend.hourly_totals`, `spend.daily_totals` (Task 2); `budget.mention_spend_this_hour`, `reset_mention_spend`, `active_lockouts`, `unlock` (Task 3); `settings.current`, `settings.save`, `SettingsError` (Task 1); `api.CLIENT_KEY`, `api.REDIS_KEY`.
- Produces:
  - `GET /api/spending` returns:

```python
{
  "this_hour": float, "today": float,      # last hourly / last daily entry, all sources summed
  "hourly": [...] | None, "daily": [...] | None,   # None when Redis is down
  "users": [{"id": str, "name": str, "spent": float, "exempt": bool}],  # highest spend first
  "lockouts": [{"id": str, "name": str, "seconds_left": int}],          # most time left first
  "settings": settings.current(),           # exempt IDs as strings
}
```

    With Redis down, `this_hour` and `today` come from pending only, so they're still live. Names come from `client.get_user(id)` (`global_name or name`), falling back to `"Unknown user"`.
  - `POST /api/spending/settings` with a JSON body of settings: 200 `{"settings": ...}`, 400 `{"errors": {...}}`, or 503 `{"error": "Redis is offline, settings can't be saved"}`.
  - `POST /api/spending/reset` and `POST /api/spending/unlock` with `{"user_id": "123"}`: 200 `{"ok": true}`, or 400 `{"error": "bad user id"}` when the ID isn't digits.

- [ ] **Step 1: Write the failing tests**

Same harness as `tests/test_dashboard_api.py` (logged-in cookie, `FakeClient` with `get_user` returning names for 1 and 2), plus `auth.require_owner`. Every POST sends `X-CSRF-Token`. `setUp` and cleanup clear `settings._values` and the budget dicts, so saved settings can't leak into `tests/test_spam_lockout.py`, which runs later and expects the defaults.

```python
async def test_spending_shape(self):
    budget.record_mention_spend(1, 0.04); budget.record_mention_spend(2, 0.01)
    budget._spam_lockout_until[2] = time.time() + 600
    data = await (await self.client.get("/api/spending")).json()
    self.assertEqual([u["id"] for u in data["users"]], ["1", "2"])
    self.assertEqual(data["users"][0]["name"], "alice")
    self.assertEqual(data["lockouts"][0]["id"], "2")
    self.assertEqual(len(data["hourly"]), 24); self.assertEqual(len(data["daily"]), 30)

async def test_redis_down_still_answers(self):
    self.app[api.REDIS_KEY] = DeadRedis()
    data = await (await self.client.get("/api/spending")).json()
    self.assertIsNone(data["hourly"])

async def test_save_settings(self):
    resp = await self.post("/api/spending/settings", {"mention_spam_max": 7})
    self.assertEqual(resp.status, 200)
    self.assertEqual(settings.get("mention_spam_max"), 7)

async def test_bad_settings_are_400(self):
    resp = await self.post("/api/spending/settings", {"mention_hourly_budget_usd": "lots"})
    self.assertEqual(resp.status, 400)
    self.assertIn("mention_hourly_budget_usd", (await resp.json())["errors"])

async def test_settings_with_redis_down_are_503(self):
    self.app[api.REDIS_KEY] = DeadRedis()
    self.assertEqual((await self.post("/api/spending/settings", {"mention_spam_max": 7})).status, 503)

async def test_unlock_and_reset(self):
    budget._spam_lockout_until[2] = time.time() + 600
    self.assertEqual((await self.post("/api/spending/unlock", {"user_id": "2"})).status, 200)
    self.assertEqual(budget.active_lockouts(), {})
    self.assertEqual((await self.post("/api/spending/unlock", {"user_id": "999"})).status, 200)
    self.assertEqual((await self.post("/api/spending/reset", {"user_id": "abc"})).status, 400)

async def test_body_that_is_not_json_is_400(self):
    resp = await self.client.post("/api/spending/settings", data="nope", headers={"X-CSRF-Token": self.csrf})
    self.assertEqual(resp.status, 400)
```

- [ ] **Step 2: Run to verify they fail**

Run: `python -m unittest tests.test_dashboard_spending -v`
Expected: `ImportError` for `spending`

- [ ] **Step 3: Implement `spending.py` and register its routes**

Redis failures caught as `(RedisError, OSError)`.

- [ ] **Step 4: Run all tests**

Run: `python -m unittest`
Expected: all OK

- [ ] **Step 5: Commit**

```bash
git add idiot/dashboard/spending.py idiot/dashboard/server.py tests/test_dashboard_spending.py
git commit -m "Add the dashboard spending API"
```

---

### Task 5: Spending page and Overview spend tiles

**Files:**
- Create: `idiot/dashboard/static/vendor/chart.umd.min.js` (Chart.js 4.6.3, licence header kept), `idiot/dashboard/static/spending.js`
- Modify: `index.html`, `app.css`, `app.js`, `icons.svg` (add Lucide `wallet`)

**Interfaces:**
- Consumes: `GET /api/spending`, the three POSTs (Task 4), `csrf` from `/api/me`.

Routing: `location.hash` picks the view: `""` or `#overview` for Overview, `#spending` for Spending. The sidebar marks the active link. Only the visible view polls, every 5 s. `app.js` keeps the shell, Overview and polling. `spending.js` exports nothing global except `window.Spending = { show(data), init(post) }`, and `app.js` calls it.

Spending view, top to bottom:

```
Spending & limits
┌ This hour ┐ ┌ Today ┐ ┌ Spam lockouts ┐            stat tiles
│ $0.0123   │ │ $0.41 │ │ 2             │
┌ Last 24 hours ─────────────────────────────────┐  stacked bars, legend
│ ▁▂▅▃▂▇ ...                    [Show table]     │
┌ Last 30 days ──────────────────────────────────┐
┌ This hour, per user ───────────────────────────┐
│ alice   $0.040 / $0.05  ████████░░   [Reset]   │  bar = share of budget; "exempt" tag instead when exempt
┌ Spam lockouts ─────────────────────────────────┐
│ bob     18m left                    [Unlock]   │  "Nobody is locked out." when empty
┌ Limits ────────────────────────────────────────┐
│ Hourly budget per user ($)   [0.05 ]           │
│ Spam: mentions [5] within [60] s, lock out for [25] min
│ Exempt user IDs  [one per line]                │
│ [Save]  "Saved" / per-field error text under each input
```

- Money: under $1 with 4 decimals, otherwise 2.
- The lockout input is in minutes and converted to seconds for the API.
- Charts: Chart.js `bar`, `stacked: true`, series colours and mark rules from Global Constraints, `animation: false`. Axis text `#9a9ea6`, grid `#363a41` at 50% opacity, y ticks as money. Tooltip `mode: "index"` with a total in the footer. The charts are updated in place each poll, not recreated.
- When `hourly` is `null`, the chart area shows "Spend history needs Redis." in muted text.
- The table view is a `<details>` with a plain table of the same numbers.
- Overview gains two tiles in its card grid: "Spend today" and "Spam lockouts". Each Overview poll also requests `/api/spending`.
- CSP stays `default-src 'self'`. Chart.js runs without `eval` or inline styles.

- [ ] **Step 1: Copy Chart.js and build the view**

Source: `npm pack chart.js@4.6.3`, file `package/dist/chart.umd.min.js`.

- [ ] **Step 2: Check it in the browser**

Use the throwaway preview approach from stage 1 Task 6 (fake client, fake login, `FakeRedis` with a few hours and days of spend, two users, one lockout) and headless Edge screenshots of `#overview` and `#spending`.
Expected:
- The stacked bars use the three colours, with a legend and tooltips.
- Saving a bad budget shows the error under that field.
- Unlock removes the row on the next poll.
- No console or CSP errors.
- Nothing overlaps at a 1400px or 1024px wide window.

- [ ] **Step 3: Commit**

```bash
git add idiot/dashboard/static
git commit -m "Add the Spending page and spend tiles on Overview"
```
