# Spend Caps

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stop Idiot's Claude spend at a daily cap per server and a weekly cap across all servers.

**Architecture:** `spend.py` also tracks spend per server per day, keeps Redis totals in memory (refreshed each flush) and answers `cap_reached`. `create_message` takes the server id and refuses calls past a cap. Callers check first; the @mention handler replies once per server per period. The Spending page shows and sets the caps.

**Tech Stack:** Python 3 / discord.py 2.7 / aiohttp 3.14 / redis-py asyncio; plain HTML/CSS/JS.

**Spec:** `docs/superpowers/specs/2026-12-13-spend-caps-design.md`

## Global Constraints

- Defaults $1/day per server, $4/week; daily 0–10, weekly 0–70, weekly ≥ daily when both on; 0 = off.
- Day and week are local time; the week starts Monday 00:00.
- No check waits on Redis. Branch `dashboard`; commit per task; no merge or push.

## Review Focus

1. **Two servers, one over its daily cap:** the other keeps working. (Task 1 `test_daily_cap_is_per_server`.)
2. **DMs:** count toward the week only, never a daily cap. (Task 1 `test_dms_count_only_toward_the_week`.)
3. **Spend not yet flushed:** counts toward the caps. (Task 1 `test_unflushed_spend_counts`.)
4. **Day or week rolls over:** yesterday's totals stop counting. (Task 1 `test_new_day_starts_at_zero`, `test_week_starts_monday`.)
5. **Mentions after the cap:** one reply, then silence, per server and period. (Task 2 `test_cap_reply_once_per_server`.)

---

### Task 1: Track spend per server and enforce the caps

**Files:** Modify `idiot/spend.py`, `idiot/claude.py`, `idiot/settings.py`, `idiot/notify.py`, `idiot/main.py`. Test `tests/test_spend_caps.py`, `tests/test_settings.py`.

**Interfaces (produced):**
- `spend.record(source, cost_usd, now=None, guild_id=None)`; `flush` also writes `spend:server-day:{day}`.
- `async spend.refresh_totals(redis, now)`; `spend.spent_today(guild_id, now) -> float`; `spend.spent_this_week(now) -> float`; `spend.server_spend_today(now) -> dict[int, float]`; `spend.week_start(now) -> float`.
- `spend.cap_reached(guild_id: int | None, now) -> "week" | "day" | None` (week first).
- `class spend.CapReached(Exception)` with `.period`.
- `async spend.check_caps(now, guild_name: Callable[[int], str])` sends `spend_cap` once per server per day and once per week; `flush_forever(redis, guild_name)` refreshes on start and after each flush, then checks.
- `claude.create_message(source, guild_id, **kwargs)` raises `CapReached` before calling.
- Settings `daily_server_cap_usd` (1.0, 0–10), `weekly_cap_usd` (4.0, 0–70); `settings.save` errors on `weekly_cap_usd` "Must be at least the daily cap per server" when both are on and weekly < daily.
- Notify event `spend_cap` "Spend cap reached", DM default on.

- [ ] Tests: `test_daily_cap_is_per_server`, `test_weekly_cap_covers_everything`, `test_dms_count_only_toward_the_week`, `test_unflushed_spend_counts`, `test_totals_survive_a_restart` (flush, clear memory, refresh), `test_new_day_starts_at_zero`, `test_week_starts_monday`, `test_zero_turns_a_cap_off`, `test_create_message_refuses_past_a_cap` (the API isn't called), `test_cap_notified_once`; settings `test_weekly_cap_below_daily_is_refused`.
- [ ] Watch them fail; implement; suite green; commit `Track spend per server and stop at the spend caps`.

### Task 2: Pass the server to every Claude call; reply once when capped

**Files:** Modify `idiot/chat/handler.py`, `idiot/chat/replies.py`, `idiot/chat/reactions.py`, `idiot/voice/replies.py`, `idiot/voice/session.py`, `idiot/voice/stage.py`. Test `tests/test_chat_events.py`.

- `ask_claude(..., guild_id=None)`; voice `ask_claude_voice*` take `guild_id` first and return None on `CapReached`; `maybe_react` returns early when capped.
- Handler: after the chat switch, if `cap_reached`, reply once per (period, server, day or week) — "i'm out of juice for today. back tomorrow" / "i'm out of juice for the week. back monday" — else stay silent.
- [ ] Tests: `test_cap_reply_once_per_server`, `test_capped_server_doesnt_call_claude`, `test_reaction_skipped_when_capped`, `test_mention_charged_to_its_server`.
- [ ] Watch them fail; implement; suite green; commit `Stop replying once a spend cap is reached`.

### Task 3: Show and set the caps on the Spending page

**Files:** Modify `idiot/dashboard/spending.py`, `static/index.html`, `static/spending.js`, `README.md`. Test `tests/test_dashboard_spending.py`.

- `/api/spending` adds `week` (float) and `servers_today` `[{id, name, spent}]`, highest first.
- Page: a "This week" card ("of $4.00 cap" / "No cap"); a "Today, per server" card with meters against the daily cap; the two cap fields in Limits with "0 turns a cap off."
- [ ] Tests: `test_week_and_servers_today`, `test_weekly_below_daily_is_400`.
- [ ] Browser check: values shown, meters, saving, error under weekly, 1024px, no console errors. Commit `Show and set the spend caps`.

## Final steps

Full suite, tsc, fresh reviewer, fix pass, report.
