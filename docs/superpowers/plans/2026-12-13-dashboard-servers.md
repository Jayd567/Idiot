# Dashboard: Servers Page and Add to Server

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add Idiot to another server from the dashboard in one click, and see every server he's in with its settings and overall totals.

**Architecture:** Login keeps the owner's server list (with "can manage") in a small store (`idiot/dashboard/owner_guilds.py`, memory plus Redis). Server checks change from "servers we share" to "servers Idiot is in". A new `GET /api/servers` builds the overall strip, the per-server summaries and the "can add" list with invite links; a new Servers page shows them.

**Tech Stack:** Python 3 / discord.py 2.7 / aiohttp 3.14 / redis-py asyncio; plain HTML/CSS/JS.

**Spec:** `docs/superpowers/specs/2026-12-13-dashboard-servers-design.md` (an addition to `2026-12-13-dashboard-design.md`).

## Global Constraints

- Nothing new installed; no build step. Same look and code rules as stages 1–5: flat, one accent `#3b9eff`, Inter, plain wording, no AI-looking code.
- IDs leave the server as strings; text goes in with `textContent`; invite links open in a new tab with `rel="noopener"`.
- If Redis is down the page still works; flags today show "-".
- Branch `dashboard`; commit after each task; do not merge or push.

## Review Focus

1. **Idiot is added while the page is open:** the server leaves "Add" and joins the list on the next refresh, and the picker gains it, with no new login. (Task 3 browser check.)
2. **The bot restarts before the next login:** the "Add" list is still there (read back from Redis). (Task 1 `test_survives_a_restart`.)
3. **Redis is down at login or later:** login still works; "Add" falls back to memory, or says to log in again when there's nothing. (Task 1 `test_save_with_redis_down_keeps_memory`; Task 2 `test_unknown_list_is_null`.)
4. **A server Jay isn't in:** listed, marked, and its settings can be changed. (Task 1 `test_guild_from_allows_any_bot_server`; Task 2 `test_member_flag`.)
5. **A server name with HTML in it:** shown as text. (Task 3 browser check.)

---

### Task 1: Keep the owner's servers; allow every server Idiot is in

**Files:**
- Create: `idiot/dashboard/owner_guilds.py`
- Modify: `idiot/dashboard/oauth.py`, `idiot/dashboard/auth.py`, `idiot/dashboard/api.py` (`guild_from`, `_selected_guild`, `/api/me`), `idiot/dashboard/server.py`
- Test: `tests/test_dashboard_owner_guilds.py`, `tests/test_dashboard_auth.py`, `tests/test_dashboard_api.py`

**Interfaces:**
- Produces:
  - `oauth.DiscordOAuth.fetch_guilds(token) -> list[dict]` → `[{"id": int, "name": str, "icon": str | None, "can_manage": bool}]`; `can_manage` is `owner` or the `permissions` bits include Administrator (`1 << 3`) or Manage Server (`1 << 5`). Replaces `fetch_guild_ids`.
  - `owner_guilds.KEY = "dashboard:owner-guilds"`; `async owner_guilds.save(redis, guilds) -> None` (memory first, then Redis with `ex=SESSION_SECONDS`; a Redis error is a warning); `async owner_guilds.get(redis) -> list[dict] | None` (memory, else Redis, else None).
  - `guild_from` and `_selected_guild` accept any server `client.get_guild` finds.
  - `/api/me` `guilds` → every server Idiot is in, sorted by name: `{"id", "name", "icon_url", "member": bool}`; `member` from the owner's saved list, falling back to the session's ids.

- [ ] **Step 1: Write the failing tests:** `test_can_manage_from_permissions` (owner / admin / manage server / neither), `test_survives_a_restart` (save, clear memory, get from Redis), `test_save_with_redis_down_keeps_memory`, `test_login_saves_owner_guilds`, `test_guild_from_allows_any_bot_server`, `test_me_lists_every_bot_server_with_member_flag`.
- [ ] **Step 2: Run, watch them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the dashboard tests → OK.
- [ ] **Step 5: Commit** `Keep the owner's server list and allow every server Idiot is in`.

### Task 2: Servers API

**Files:**
- Create: `idiot/dashboard/servers.py`
- Modify: `idiot/dashboard/server.py`
- Test: `tests/test_dashboard_servers.py`

**Interfaces:**
- Consumes: `owner_guilds.get`, `settings.guild_current`, `rowdy.read_days(redis, guild_id, now, days=1)`, `rowdy.ACTION_WEIGHTS`, `api.VOICE_SESSIONS_KEY`.
- Produces: `servers.INVITE_PERMISSIONS` (a `discord.Permissions(...)` with exactly the spec's list) and `GET /api/servers` →
  `{"overall": {"servers", "members", "flags_today" | null, "calls"}, "servers": [{"id", "name", "icon_url", "members", "member", "settings", "call" | null, "flags_today" | null}], "can_add": [{"id", "name", "icon_url", "invite_url"}] | null}`.
  `invite_url` = `https://discord.com/oauth2/authorize?client_id={app id}&scope=bot+applications.commands&permissions={value}&guild_id={id}&disable_guild_select=true`. `can_add` is the owner's manageable servers Idiot isn't in, by name; null when the list isn't known.

- [ ] **Step 1: Write the failing tests:** `test_overall_totals`, `test_member_flag`, `test_flags_today_per_server`, `test_call_shown`, `test_can_add_excludes_joined_and_unmanaged`, `test_invite_url`, `test_unknown_list_is_null`, `test_redis_down_flags_are_null`.
- [ ] **Step 2: Run, watch them fail.**
- [ ] **Step 3: Implement.** Today's flags: one `read_days(..., days=1)` per server, gathered.
- [ ] **Step 4: Run** → OK.
- [ ] **Step 5: Commit** `Add the servers API`.

### Task 3: Servers page

**Files:**
- Create: `idiot/dashboard/static/servers.js`
- Modify: `index.html`, `app.js`, `app.css`, `icons.svg` (Lucide `server`, `plus`)

**Interfaces:**
- Produces: `window.Servers = {init(openServer), show(data)}`; view `#servers`. `app.js` re-reads `/api/me` when `/api/servers` lists a server the picker doesn't have, so new servers appear without reloading.

- [ ] **Step 1: Build.**
  - Top bar: an "Add to server" button beside the picker, going to `#servers`.
  - Servers page: the overall strip (four stat cards); "Add Idiot to a server" card (rows: icon, name, an "Add" link button opening the invite in a new tab; empty: "Idiot is already in every server you manage."; unknown: "Log in again to see the servers you can add him to."); "Servers Idiot is in" card (rows: icon, name, "You're not in this server" when so, members, moderation on/off, call, flags today, turned off list from `GuildSettings.turnedOff`, and "Open").
- [ ] **Step 2: Check in the browser** with the preview: totals; an add link's URL; simulate Idiot joining a server (preview adds it to the client) → it moves lists and appears in the picker without a reload; "Open" switches the picker and goes to Features; a server named `<b>x</b>` shows as text; 1024px fits; no console errors.
- [ ] **Step 3: Commit** `Add the Servers page`.

## Final steps

- Full suite; `tsc --noEmit`; README: a line on adding Idiot to servers from the dashboard. Fresh reviewer on the whole change, fix pass, report.
