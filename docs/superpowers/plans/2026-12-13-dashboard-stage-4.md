# Dashboard Stage 4: Moderation Graphs, Rowdiness, Logs

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show moderation activity per server as graphs, rank the rowdiest users per server with a way to see and reset them, and read both programs' logs from the dashboard.

**Architecture:** A new `idiot/rowdy.py` keeps one Redis hash per server per local day (`dashboard:rowdy:{guild_id}:{YYYY-MM-DD}`, kept 35 days) with action counts, category counts and per-user scores. The moderation engine adds to it whenever it saves a flag/delete/quarantine decision, and the chat handler adds spam lockouts. The graphs and the ranking are both read from those 30 hashes. The Logs page reads the end of `logs/bot.log` and `idiot-voice/logs/idiot-voice.log` through an extended `logtail.py`.

**Tech Stack:** Python 3 / discord.py 2.7 / aiohttp 3.14 / redis-py 8 asyncio; plain HTML/CSS/JS; vendored Chart.js 4.6.3.

**Spec:** `docs/superpowers/specs/2026-12-13-dashboard-design.md` (Stage 4 of the build order: page 5's graphs, page 6, page 7; plus "flags today" on Overview).

## Global Constraints

- Nothing new installed; no front-end build step.
- No AI look: flat dark surfaces, one blue accent `#3b9eff`, Inter, plain wording, no emoji in the UI.
- No AI-looking code: no narrating comments, no chatty docstrings, no blanket `try/except Exception`, no helpers used once, no dead code.
- A dashboard bug must not stop the bot replying or moderating. Writing rowdiness data must never raise into the moderation engine or the chat handler.
- If Redis is down, the bot carries on and the dashboard says Redis is offline.
- Every POST carries the CSRF header; page data goes in with `textContent`, never `innerHTML`; IDs leave the server as strings.
- Chart series colours are the validated dataviz palette already used on the Spending page, in fixed order: `#3b9eff`, `#e76624`, `#00a888`.
- Commit after each task. Branch `dashboard`; do not merge or push.

## Review Focus

1. **Redis down while moderation acts or someone gets locked out:** the action still happens, the rowdiness write is skipped with a throttled warning, and the pages say Redis is offline instead of erroring. (Task 1 `test_record_with_redis_down_does_not_raise`; Task 4 `test_redis_down_is_marked_offline`.)
2. **Log files that are missing, mid-rotation, not UTF-8, or full of tracebacks:** the page shows what can be read; traceback lines stay with their entry. (Task 3 `test_missing_file_is_empty`, `test_traceback_lines_join_their_entry`, `test_bad_bytes_are_replaced`.)
3. **A ranked user who left the server or whose name can't be found:** shown as "Unknown user" with their ID, and can still be reset. (Task 4 `test_unknown_user_named_and_resettable`.)
4. **A category string from the model that's long or odd:** stored lowercased and cut to 40 characters, and shown as plain text. (Task 1 `test_category_is_trimmed`.)
5. **Search text with regex characters such as `(` or `*`:** a plain substring match, no error. (Task 7 browser check.)

---

### Task 1: Rowdiness store

**Files:**
- Create: `idiot/rowdy.py`
- Modify: `tests/fake_redis.py` (`hincrby`, `hdel`)
- Test: `tests/test_rowdy.py`

**Interfaces:**
- Produces:
  - `rowdy.KEEP_SECONDS = 35 * 86400`, `rowdy.DAYS = 30`
  - `rowdy.ACTION_WEIGHTS = {"flag": 1, "delete": 2, "quarantine": 3}` — score added is `confidence * weight`.
  - `rowdy.day_key(guild_id: int, day: str) -> str` → `f"dashboard:rowdy:{guild_id}:{day}"`; `day` is the local date `YYYY-MM-DD`.
  - `async rowdy.record_case(redis, guild_id: int, user_id: int, action: str, confidence: float, category: str, now: float) -> None` — fields: `a:{action}` +1, `c:{category}` +1, `u:{user_id}:{action}` +1, `u:{user_id}:score` += weighted confidence; sets the key's expiry to `KEEP_SECONDS`. Actions not in `ACTION_WEIGHTS` are ignored.
  - `async rowdy.record_lockout(redis, guild_id: int, user_id: int, now: float) -> None` — `u:{user_id}:lockout` +1.
  - `async rowdy.read_days(redis, guild_id: int, now: float, days: int = DAYS) -> list[tuple[str, dict[str, float]]]` — oldest first; field names and values decoded to `str` / `float`; one `hgetall` per day, run concurrently.
  - `rowdy.daily_actions(days_data) -> list[dict]` → `[{"day", "flag", "delete", "quarantine"}]`
  - `rowdy.category_totals(days_data) -> list[dict]` → `[{"category", "count"}]`, biggest first.
  - `rowdy.ranking(days_data) -> list[dict]` → `[{"user_id": int, "score", "flag", "delete", "quarantine", "lockout"}]`, highest score first, then most lockouts; users with only lockouts are included with score 0.
  - `async rowdy.forget_user(redis, guild_id: int, user_id: int, now: float) -> None` — `hdel`s that user's fields from the last 35 days (action and category totals stay).
  - `rowdy.record_soon(coro) -> None` — runs the write as a background task (held in a module set until done) and logs a warning at most every 300 s if it raises `RedisError`/`OSError`.

- [ ] **Step 1: Write the failing tests** (`IsolatedAsyncioTestCase`, `FakeRedis`; `NOW` a fixed local noon):

```python
async def test_case_adds_to_counts_and_score(self):
    redis = FakeRedis()
    await rowdy.record_case(redis, 1, 42, "delete", 80, "Harassment", NOW)
    await rowdy.record_case(redis, 1, 42, "flag", 30, "spam", NOW)
    days = await rowdy.read_days(redis, 1, NOW)
    self.assertEqual(len(days), 30)
    self.assertEqual(rowdy.daily_actions(days)[-1], {"day": TODAY, "flag": 1, "delete": 1, "quarantine": 0})
    self.assertEqual(rowdy.category_totals(days), [{"category": "harassment", "count": 1}, {"category": "spam", "count": 1}])
    self.assertEqual(rowdy.ranking(days), [{"user_id": 42, "score": 190.0, "flag": 1, "delete": 1, "quarantine": 0, "lockout": 0}])

async def test_ranking_orders_by_score_then_lockouts(self): ...
    # user 1: flag 50; user 2: lockout x2 only; user 3: delete 40 → order [3, 1, 2]

async def test_allow_and_missed_are_ignored(self): ...   # record_case with "allow" / "missed" → no fields

async def test_old_days_drop_out(self): ...             # a case 31 days ago isn't in read_days(...)

async def test_category_is_trimmed(self):
    await rowdy.record_case(redis, 1, 42, "flag", 30, "  " + "X" * 60, NOW)
    self.assertEqual(rowdy.category_totals(await rowdy.read_days(redis, 1, NOW))[0]["category"], "x" * 40)

async def test_forget_user_keeps_totals(self): ...      # after forget_user, ranking() is [] but daily_actions still counts 1

async def test_record_with_redis_down_does_not_raise(self):
    rowdy.record_soon(rowdy.record_case(DeadRedis(), 1, 42, "flag", 30, "spam", NOW))
    await asyncio.sleep(0)   # the task runs and its error is logged, not raised
```

Add `hincrby`, `hdel` to `FakeRedis` and `hincrby`, `expire` to `DeadRedis` (raise `ConnectionError`).

- [ ] **Step 2: Run, watch them fail.** `python -m unittest tests.test_rowdy` → ImportError.
- [ ] **Step 3: Implement.** Writes for one call go in one `pipeline(transaction=False)` if the client has it, else sequential awaits (FakeRedis has none). Category: `category.strip().lower()[:40] or "unknown"`.
- [ ] **Step 4: Run.** `python -m unittest tests.test_rowdy` → OK.
- [ ] **Step 5: Commit** `Add a per-server, per-day store for rowdiness and moderation counts`.

---

### Task 2: Moderation and spam lockouts feed the store

**Files:**
- Modify: `idiot/moderation/engine.py` (`_save_decision`), `idiot/chat/handler.py` (spam lockout branch)
- Test: `tests/test_moderation_settings.py`, `tests/test_rowdy.py`

**Interfaces:**
- Consumes: `rowdy.record_case`, `rowdy.record_lockout`, `rowdy.record_soon`.
- Produces: every saved decision with `guild_id` and an action in `ACTION_WEIGHTS` is also recorded with its `author_id`, `confidence`, `category`, `created_at`. A user's first message after being locked out (`just_locked`) records one lockout for that server. The handler uses a lazily made `quick_redis()` client kept in `rowdy` (`rowdy.client()`).

- [ ] **Step 1: Write the failing tests:**
  - `test_saved_decision_counts_toward_rowdiness` (in `tests/test_moderation_settings.py`): `_save_decision("abc123abc123", {"guild_id": 3, "author_id": 9, "action": "delete", "confidence": 80, "category": "spam"})` with `_get_redis` patched to a `FakeRedis` → `rowdy.ranking(await rowdy.read_days(redis, 3, time.time()))[0]["user_id"] == 9`.
  - `test_missed_report_not_counted` — action `"missed"` → ranking empty.
- [ ] **Step 2: Run, watch them fail.**
- [ ] **Step 3: Implement.** In `_save_decision`, record the case with `rowdy.record_case` right after getting the Redis client and before the `MOD_FEEDBACK_ENABLED` check, so the ranking works even with feedback turned off; a Redis error there is caught and warned about the same way as the existing write. Add `test_counted_with_feedback_off` (patch `MOD_FEEDBACK_ENABLED` False → still ranked). In the handler's `just_locked` branch, `rowdy.record_soon(rowdy.record_lockout(rowdy.client(), guild_id, user_id, time.time()))` when the message has a guild.
- [ ] **Step 4: Run.** `python -m unittest tests.test_moderation_settings tests.test_rowdy` → OK.
- [ ] **Step 5: Commit** `Count moderation cases and spam lockouts toward rowdiness`.

---

### Task 3: Reading both logs

**Files:**
- Modify: `idiot/dashboard/logtail.py`, `idiot/dashboard/api.py` (new app key), `idiot/dashboard/server.py`
- Create: `idiot/dashboard/logs.py`
- Test: `tests/test_dashboard_logtail.py`, `tests/test_dashboard_logs.py`

**Interfaces:**
- Produces:
  - `logtail.read_log(path: Path, kind: str, limit: int = 1000, tail_bytes: int = 524_288) -> list[LogLine]` — oldest first; `kind` is `"bot"` (format `2026-12-13 16:52:40,123 WARNING  claude-bot: text`) or `"voice"` (format `[2026-12-13T22:52:40.123Z] [WARN] text`, levels `LOG`→`INFO`, `WARN`→`WARNING`, `ERROR`→`ERROR`, time converted to local `YYYY-MM-DD HH:MM:SS`, source `idiot-voice`). Lines that don't start an entry are appended to the previous entry's message with `\n`; leading ones with no entry are dropped. `recent_problems` keeps its behaviour, built on `read_log`.
  - `api.VOICE_LOG_PATH_KEY`; `server.build_app` sets it to `ROOT / "idiot-voice" / "logs" / "idiot-voice.log"`.
  - `GET /api/logs?source=bot|voice` → `{"lines": [{"time", "level", "source", "message"}], "found": bool}`; 400 for any other source. File read in `asyncio.to_thread`.

- [ ] **Step 1: Write the failing tests:** `test_traceback_lines_join_their_entry`, `test_voice_format_parsed_and_levels_mapped`, `test_missing_file_is_empty`, `test_bad_bytes_are_replaced`, `test_limit_keeps_the_newest`, the existing `recent_problems` tests unchanged; `test_logs_endpoint_sources` (bot and voice from temp files, `found` false for a missing file) and `test_unknown_source_is_400`.
- [ ] **Step 2: Run, watch them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** `python -m unittest tests.test_dashboard_logtail tests.test_dashboard_logs tests.test_dashboard_status` → OK.
- [ ] **Step 5: Commit** `Add the logs API`.

---

### Task 4: Moderation stats and rowdiness API

**Files:**
- Create: `idiot/dashboard/rowdiness.py`
- Modify: `idiot/dashboard/moderation.py` (stats endpoint), `idiot/dashboard/server.py`
- Test: `tests/test_dashboard_rowdiness.py`

**Interfaces:**
- Consumes: `rowdy.read_days`, `rowdy.daily_actions`, `rowdy.category_totals`, `rowdy.ranking`, `rowdy.forget_user`, `engine.recent_decisions`, `engine.reset_user_history`, `api.guild_from`, `api.json_body`.
- Produces:
  - `GET /api/moderation/stats?guild=` → `{"redis_offline": bool, "daily": [...] | null, "categories": [...] | null, "today": {"flag", "delete", "quarantine"} | null}`
  - `GET /api/rowdiness?guild=` → `{"redis_offline": bool, "users": [{"id", "name", "score", "flag", "delete", "quarantine", "lockout"}]}` (top 50, `score` rounded to a whole number; `name` from the server member, else the user, else `"Unknown user"`).
  - `GET /api/rowdiness/user?guild=&user=` → `{"cases": [...]}` — that user's cases from `recent_decisions(guild, 200)`, same fields as `/api/moderation` cases.
  - `POST /api/rowdiness/reset` `{"guild", "user_id"}` → 200 `{"ok": true}`; 503 when Redis is offline. Calls `rowdy.forget_user` and `engine.reset_user_history`.

- [ ] **Step 1: Write the failing tests:** `test_stats_shape` (30 days, today's counts), `test_ranking_names_and_order`, `test_unknown_user_named_and_resettable`, `test_user_cases_filtered_by_author`, `test_reset_forgets_and_clears_history` (patch `engine.reset_user_history`), `test_redis_down_is_marked_offline`, `test_unknown_guild_is_400`.
- [ ] **Step 2: Run, watch them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** `python -m unittest tests.test_dashboard_rowdiness tests.test_dashboard_moderation` → OK.
- [ ] **Step 5: Commit** `Add the moderation stats and rowdiness API`.

---

### Task 5: Moderation graphs and "Flags today" on Overview

**Files:**
- Create: `idiot/dashboard/static/charts.js` (stacked-bar setup moved out of `spending.js`, used by both pages)
- Modify: `spending.js`, `moderation.js`, `app.js`, `index.html`, `app.css`

**Interfaces:**
- Produces: `window.Charts = {stacked(canvas, series), update(chart, labels, entries, series)}` where `series` is `[{key, label, color}]`; `spending.js` uses it with its current series unchanged.

- [ ] **Step 1: Build.** Moderation page gets a "Last 30 days" card (stacked bars: Flagged `#3b9eff`, Deleted `#e76624`, Quarantined `#00a888`; legend; tooltip with total; "Show table") and a "By category" card (one-hue horizontal bars in `#3b9eff`, biggest first, with a table toggle). With Redis offline both show "Moderation history needs Redis." Overview gets a "Flags today" card (flagged + deleted + quarantined today, from `/api/moderation/stats`).
- [ ] **Step 2: Check in the browser** with the throwaway preview: Spending charts look as before; moderation charts render with seeded data; empty state with no data says "No moderation in the last 30 days."; 1400px and 1024px fit; no console errors.
- [ ] **Step 3: Commit** `Add moderation graphs and flags today`.

---

### Task 6: Rowdiness page

**Files:**
- Create: `idiot/dashboard/static/rowdiness.js`
- Modify: `index.html`, `app.js`, `app.css`, `icons.svg` (Lucide `flame`)

**Interfaces:**
- Consumes: Task 4 endpoints.
- Produces: `window.Rowdiness = {init(postJSON), show(data, guildId)}`; view `#rowdiness`.

- [ ] **Step 1: Build.** A ranked table: rank, name, score, flags, deletions, quarantines, spam lockouts. A one-line note says how the score works: "Score adds up how sure moderation was on each case in the last 30 days. Deletions count double and quarantines triple." Clicking a row opens a detail card below the table with that user's recent cases (same layout as Moderation's cases, without the feedback buttons) and a "Reset history" button behind a `confirm()`, which clears their rowdiness and the history moderation uses to escalate. Empty state: "Nobody has been flagged in the last 30 days."
- [ ] **Step 2: Check in the browser:** ranking order matches seeded data; clicking a user shows their cases; reset removes them from the ranking; keyboard can open a row (rows are buttons); 1024px fits.
- [ ] **Step 3: Commit** `Add the Rowdiness page`.

---

### Task 7: Logs page

**Files:**
- Create: `idiot/dashboard/static/logs.js`
- Modify: `index.html`, `app.js`, `app.css`, `icons.svg` (Lucide `scroll-text`)

**Interfaces:**
- Consumes: `GET /api/logs`.
- Produces: `window.Logs = {init(), show(data)}`; view `#logs`.

- [ ] **Step 1: Build.** Controls in one row: log (`Bot` / `Voice`), level (`Everything`, `Info and up`, `Warnings and errors`, `Errors only`), a search box (plain, case-insensitive substring over source and message), and "Follow new lines" (checked by default; scrolls the log box to the bottom after each poll while checked, and unchecks itself when the user scrolls up). Lines in a fixed-height monospace box, newest at the bottom, level coloured (warning amber, error red), multi-line messages kept. Filtering happens in the page on the last 1,000 lines. Missing file: "No log file yet."
- [ ] **Step 2: Check in the browser:** both logs load; level filter and search (including `(` and `*`) work; following keeps the bottom in view across polls and stops after scrolling up; no console errors.
- [ ] **Step 3: Commit** `Add the Logs page`.

---

## Final steps

- Full suite: `python -m unittest` minus `tests.test_transcription`; `cd idiot-voice && npx tsc --noEmit -p tsconfig.json` (unchanged, but run).
- README: one line each for Rowdiness and Logs in the Dashboard section.
