# Dashboard Stage 5: Notifications

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tell the owner when something worth knowing happens: a bell with unread items in the dashboard's top bar, and, for the events they pick, a DM from Idiot.

**Architecture:** A new `idiot/notify.py` takes events from anywhere in the bot (including worker threads and the logging system) without ever blocking or raising, queues them onto the bot's event loop, stores each one in the Redis list `dashboard:notifications` (last 200), and DMs the owner if that event's switch is on, at most once a minute per event. Which events DM, and the daily spend amount, are global settings in the existing `idiot/settings.py` store. The dashboard reads the list, tracks "read up to" in Redis, and adds a bell and a Notifications page.

**Tech Stack:** Python 3 / discord.py 2.7 / aiohttp 3.14 / redis-py asyncio; plain HTML/CSS/JS.

**Spec:** `docs/superpowers/specs/2026-12-13-dashboard-design.md` (page 8, "Notifications", and Data: "Redis list `dashboard:notifications`, last 200 kept"; build order stage 5).

## Global Constraints

- Nothing new installed; no front-end build step.
- No AI look: flat dark surfaces, one blue accent `#3b9eff`, Inter, plain wording, no emoji in the dashboard UI.
- No AI-looking code: no narrating comments, no chatty docstrings, no blanket `try/except Exception`, no helpers used once, no dead code.
- A notification must never stop the bot replying or moderating: `notify.send` never awaits, never raises, and is safe to call from any thread.
- If Redis is down, the bot carries on, DMs still go out, and the page says Redis is offline.
- Every POST carries the CSRF header; text goes into the page with `textContent`; IDs leave the server as strings.
- Events, exactly the spec's list: spam lockout, a user over the hourly budget, total spend over a daily amount, raid alert, quarantine, errors in the log.
- Commit after each task. Branch `dashboard`; do not merge or push.

## Review Focus

1. **A burst (a raid, 30 lockouts in a minute, an error repeating in a loop):** at most one DM per event per minute; errors in the log make at most one notification per 5 minutes. (Task 1 `test_dm_at_most_once_a_minute_per_event`, `test_log_errors_throttled`.)
2. **The owner has DMs closed, or `DASHBOARD_OWNER_ID` is unset:** the bell still works, one warning is logged, nothing crashes. (Task 1 `test_closed_dms_are_a_warning`, `test_no_owner_no_dm`.)
3. **A failure inside notifications logging an error, which would notify, which fails again:** no loop; notify only ever logs warnings. (Task 1 `test_notify_failures_never_log_errors`.)
4. **Redis down:** the DM still goes, `send` doesn't raise, the bell shows Redis offline. (Task 1 `test_redis_down_still_dms`; Task 4 `test_redis_down_is_marked_offline`.)
5. **Restart on a day spend already went over:** no second daily-spend notice; unread count survives the restart. (Task 2 `test_daily_spend_once_per_day`; Task 4 `test_read_marker_is_in_redis`.)

---

### Task 1: Notification store, DMs and the error-log hook

**Files:**
- Create: `idiot/notify.py`
- Modify: `idiot/settings.py` (global fields), `idiot/main.py` (start it), `tests/fake_redis.py` if needed
- Test: `tests/test_notify.py`

**Interfaces:**
- Produces:
  - `notify.EVENTS = {"spam_lockout": "Spam lockout", "over_budget": "Over the hourly budget", "daily_spend": "Daily spend over the limit", "raid": "Raid alert", "quarantine": "Quarantine", "log_error": "Error in the log"}`
  - `notify.KEY = "dashboard:notifications"`, `notify.READ_KEY = "dashboard:notifications:read_at"`, `notify.KEPT = 200`, `notify.DM_GAP_SECONDS = 60`, `notify.ERROR_GAP_SECONDS = 300`
  - `notify.send(kind: str, text: str) -> None` — thread-safe, non-blocking; dropped if `start` hasn't run. Queues `{"id": 12 hex, "kind", "text", "at": time.time()}`.
  - `async notify.run(client, redis) -> None` — the job started from `main._start_background_tasks` (only when Redis is configured): sets the loop, adds the error hook to the root logger, then handles the queue forever: `lpush` + `ltrim(KEY, 0, KEPT - 1)`, then a DM if `settings.get(f"notify_dm_{kind}")` and that kind's last DM was ≥ `DM_GAP_SECONDS` ago. The DM goes to `dashboard.config.OWNER_ID` via `client.get_user(id) or await client.fetch_user(id)`; `discord.HTTPException` and `RedisError`/`OSError` become throttled warnings.
  - `async notify.recent(redis, limit: int = 50) -> list[dict]` newest first; `async notify.unread_count(redis) -> int`; `async notify.mark_read(redis, now: float) -> None`.
  - Error hook: a `logging.Handler` at `ERROR` that sends `log_error` with `"{record.name}: {first line of message}"` cut to 300 chars, at most once per `ERROR_GAP_SECONDS`.
  - Settings (`FIELDS`): `notify_dm_{kind}` switches for every kind (defaults: raid, quarantine, daily_spend on; the others off) and `notify_daily_spend_usd` (`_between(0, 1000)`, default 5.0, 0 means off).

- [ ] **Step 1: Write the failing tests** (`IsolatedAsyncioTestCase`; a fake client whose user's `send` is an `AsyncMock`; `settings._values` reset in `setUp`):
  - `test_stored_newest_first_and_trimmed` — 205 sends → `recent(redis, 300)` has 200, newest first.
  - `test_dm_only_when_switched_on` — `quarantine` DMs, `spam_lockout` doesn't, by default.
  - `test_dm_at_most_once_a_minute_per_event` — three `raid` sends → one DM; all three stored.
  - `test_no_owner_no_dm` — `OWNER_ID` None → stored, no DM.
  - `test_closed_dms_are_a_warning` — `send` raises `discord.Forbidden` → `assertLogs(level="WARNING")`, next event still handled.
  - `test_redis_down_still_dms` — `lpush` raises `ConnectionError` → DM sent, no exception.
  - `test_log_errors_throttled` — `log.error` twice → one `log_error` stored; `log.warning` → none.
  - `test_notify_failures_never_log_errors` — with DMs and Redis both failing, `assertNoLogs(level="ERROR")`.
  - `test_send_from_another_thread` — `send` from a `threading.Thread` is stored.
  - `test_send_before_start_is_dropped` — no error, nothing stored.
  - `test_unread_counts_after_read_marker`.
- [ ] **Step 2: Run, watch them fail.** `python -m unittest tests.test_notify` → ImportError.
- [ ] **Step 3: Implement.** Queue is an `asyncio.Queue`; `send` uses `loop.call_soon_threadsafe(queue.put_nowait, item)`. Unread = stored items with `at` after the `READ_KEY` value (0 if missing).
- [ ] **Step 4: Run.** `python -m unittest tests.test_notify tests.test_settings` → OK.
- [ ] **Step 5: Commit** `Add notifications, with DMs to the owner`.

---

### Task 2: The events

**Files:**
- Modify: `idiot/chat/handler.py` (lockout, over budget), `idiot/spend.py` (daily spend), `idiot/moderation/engine.py` (raid alert, quarantine)
- Test: `tests/test_lockout_rowdiness.py` (renamed `tests/test_chat_events.py`), `tests/test_spend.py`, `tests/test_moderation_settings.py`

**Interfaces:**
- Consumes: `notify.send`.
- Produces, with this exact wording (`{server}` is the server's name):
  - lockout: `"{name} was locked out for spamming @Idiot in {server}"`
  - over budget: `"{name} used up their hourly budget in {server}"` (once per user per hour, where the reply already fires once)
  - daily spend: `"Claude spend today is ${total:.2f}, over the ${limit:.2f} limit"` — checked after each flush in `spend.flush_forever` by `async spend.check_daily_limit(redis, now) -> None`; once per local day via `SET dashboard:notified:daily-spend:{day} NX EX 172800`; nothing when the limit is 0.
  - raid: `"Possible raid in {server}: raid signals in {n} channels in the last {seconds}s"` right after the mod-log post in `_maybe_alert_global_raid`.
  - quarantine: `"{name} was quarantined in {server} ({category}, {confidence}%)"` right after the mod-log post in the quarantine branch.

- [ ] **Step 1: Write the failing tests** (patch `notify.send` and assert its calls): `test_lockout_notifies`, `test_over_budget_notifies_once`, `test_daily_spend_once_per_day`, `test_daily_spend_off_at_zero`, `test_raid_alert_notifies`, `test_quarantine_notifies`.
- [ ] **Step 2: Run, watch them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** `python -m unittest tests.test_chat_events tests.test_spend tests.test_moderation_settings` → OK.
- [ ] **Step 5: Commit** `Send notifications for lockouts, budgets, daily spend, raids and quarantines`.

---

### Task 3: Notifications API

**Files:**
- Create: `idiot/dashboard/notifications.py`
- Modify: `idiot/dashboard/server.py`
- Test: `tests/test_dashboard_notifications.py`

**Interfaces:**
- Consumes: `notify.recent`, `notify.unread_count`, `notify.mark_read`, `notify.EVENTS`, `settings.save`, `settings.get`.
- Produces:
  - `GET /api/notifications/unread` → `{"unread": int | null}` (null when Redis is offline) — polled on every page.
  - `GET /api/notifications` → `{"redis_offline": bool, "items": [{"id", "kind", "label", "text", "at", "unread"}], "events": [{"kind", "label", "dm": bool}], "daily_spend_usd": float}`
  - `POST /api/notifications/read` → `{"ok": true}`; 503 when Redis is offline.
  - `POST /api/notifications/settings` with any of `notify_dm_*` / `notify_daily_spend_usd` → same body as GET's settings part; 400 with `errors`; 400 for any other setting name; 503 when Redis is offline.

- [ ] **Step 1: Write the failing tests:** `test_list_marks_unread`, `test_read_marker_is_in_redis`, `test_unread_count`, `test_save_dm_switch`, `test_bad_amount_is_400`, `test_other_settings_refused`, `test_redis_down_is_marked_offline`.
- [ ] **Step 2: Run, watch them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** `python -m unittest tests.test_dashboard_notifications` → OK.
- [ ] **Step 5: Commit** `Add the notifications API`.

---

### Task 4: Bell and Notifications page

**Files:**
- Create: `idiot/dashboard/static/notifications.js`
- Modify: `index.html`, `app.js`, `app.css`, `icons.svg` (Lucide `bell`)

**Interfaces:**
- Consumes: Task 3 endpoints.
- Produces: `window.Notifications = {init(postJSON, getJSON), showUnread(count), show(data)}`; view `#notifications`.

- [ ] **Step 1: Build.**
  - Top bar, left of the user menu: a bell button with the unread count as a small badge (hidden at 0; "-" never shown). Every poll, on every page, also fetches `/api/notifications/unread`.
  - Clicking the bell opens a menu with the newest 8 (label, text, time) and "All notifications" linking to `#notifications`; opening it marks everything read.
  - Notifications page: the list (newest first, unread ones marked with a small accent dot), and a "Send me a DM for" card with a switch per event plus "Daily spend limit ($)" with Save; "0 turns it off". Redis offline: notice "Notifications need Redis, which is offline." Empty: "Nothing yet."
- [ ] **Step 2: Check in the browser** with the throwaway preview: badge shows the seeded unread count and clears after opening the bell; list order; switches save and survive a reload; bad amount shows its error; Escape and an outside click close the bell menu; 1024px fits; no console errors.
- [ ] **Step 3: Commit** `Add the notification bell and page`.

---

## Final steps

- Full suite (minus `tests.test_transcription`) and `cd idiot-voice && npx tsc --noEmit -p tsconfig.json`.
- README: a line on notifications and that DMs need the owner to allow DMs from server members (or a shared server).
