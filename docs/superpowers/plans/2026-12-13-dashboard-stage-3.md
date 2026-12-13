# Dashboard Stage 3: Per-Server Switches, Voice and Moderation Pages

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn chat, reactions, voice, moderation and each command group on or off per server, control Idiot's voice behaviour, and run the AI moderation (settings, mod-log channel, lockdown, recent cases with feedback) from the dashboard, without a restart.

**Architecture:** `idiot/settings.py` gains a per-server table stored in Redis hashes `dashboard:settings:{guild_id}` and held in memory, so the bot reads it without waiting. The bot checks it in the mention handler, the reaction roll, a `CommandTree.interaction_check`, the voice session, and the moderation engine. `idiot-voice` reads `voice_enabled` from the same hash before `/joincall`. New dashboard endpoints live in `idiot/dashboard/guild_settings.py` and `idiot/dashboard/moderation.py`; three new pages are added to the existing plain HTML/JS front end.

**Tech Stack:** Python 3 / discord.py 2.7 / aiohttp 3.14 / redis-py 8 asyncio; TypeScript / discord.js 14 / ioredis 5; plain HTML/CSS/JS.

**Spec:** `docs/superpowers/specs/2026-12-13-dashboard-design.md` (Stage 3 of the build order; pages 3, 4, 5 minus graphs).

## Global Constraints

- Nothing new installed on the Python side; no front-end build step.
- No AI look: flat dark surfaces, one blue accent `#3b9eff`, Inter, plain wording, no emoji in the UI.
- No AI-looking code: no narrating comments, no long chatty docstrings, no blanket `try/except Exception`, no helpers used once, no dead code.
- A dashboard bug must not stop the bot replying. Settings reads are in-memory and never await.
- If Redis is down, the bot uses default settings and the dashboard says Redis is offline.
- Every POST carries the CSRF header (already enforced by `auth.require_owner`); data goes into the page with `textContent`, never `innerHTML`.
- IDs leave the server as strings.
- Disabled commands still appear in Discord and reply privately "That's turned off on this server."
- Commit after each task. Branch `dashboard`; do not merge or push.

## Review Focus

1. **Redis down:** every per-server switch reads its default (everything on), the bot keeps replying, saving returns 503 and the page puts the switch back. (Task 1 test `test_guild_get_without_saved_values_uses_defaults`; Task 7 test `test_save_with_redis_down_is_503`.)
2. **Thresholds out of order** (flag 80 with delete 50 already saved): 400 naming the field, nothing saved. Saving one threshold is checked against the others already in effect. (Task 1 test `test_threshold_order_checked_against_saved_values`.)
3. **Voice turned off while Idiot is in a call:** he leaves the call; `/joincall` is then refused privately; if `idiot-voice` can't reach Redis it allows the join. (Task 7 test `test_turning_voice_off_in_a_call_asks_it_to_leave`; Task 4 check script.)
4. **A server not in the owner's session list, or one the bot left:** 400, nothing written. (Task 7 test `test_unknown_guild_is_400`.)
5. **Disabled group with subcommands** (`/shop buy`, `/crypto buy`): blocked like plain commands; moderation commands and idiot-voice's `/joincall` are never blocked. (Task 2 tests `test_subcommand_uses_root_group`, `test_ungrouped_command_allowed`.)

---

### Task 1: Per-server settings store

**Files:**
- Modify: `idiot/config.py` (add the moderation defaults), `idiot/moderation/engine.py:56-61, 232, 267, 304-310, 437` (import those names from config instead of reading env), `idiot/settings.py`, `tests/fake_redis.py`
- Test: `tests/test_settings.py`

**Interfaces:**
- Produces:
  - `settings.GROUPS: tuple[str, ...] = ("economy", "games", "gambling", "crypto", "meme", "restaurant", "pets", "activities")`
  - `settings.TTS_VOICES: tuple[str, ...] = ("en-US-GuyNeural", "en-US-ChristopherNeural", "en-US-EricNeural", "en-US-AriaNeural", "en-US-JennyNeural", "en-GB-RyanNeural", "en-AU-WilliamNeural")`; if `config.EDGE_TTS_VOICE` isn't in it, it is prepended.
  - `settings.GUILD_FIELDS: dict[str, Field]` with these names and defaults:
    - `chat_enabled` True, `reactions_enabled` True, `voice_enabled` True, `group_<name>` True for each of `GROUPS`
    - `voice_replies_enabled` True, `voice_event_comment_chance` `config.VOICE_EVENT_COMMENT_CHANCE` (0–1), `text_spillover_chance` `config.TEXT_SPILLOVER_CHANCE` (0–1), `tts_voice` `config.EDGE_TTS_VOICE` (one of `TTS_VOICES`)
    - `moderation_enabled` `config.MODERATION_ENABLED`, `mod_flag_threshold` `config.MODERATION_FLAG_THRESHOLD`, `mod_delete_threshold` `config.MODERATION_DELETE_THRESHOLD`, `quarantine_enabled` `config.QUARANTINE_ENABLED`, `quarantine_threshold` `config.QUARANTINE_THRESHOLD` (thresholds 0–100), `image_moderation_enabled` `config.IMAGE_MODERATION_ENABLED`, `raid_detection_enabled` `config.RAID_DETECTION_ENABLED`, `shadow_mode_enabled` `config.SHADOW_MODE_ENABLED`
  - `settings.guild_get(guild_id: int | None, name: str)` — saved value or default; `None` guild gives the default.
  - `settings.guild_current(guild_id: int) -> dict`
  - `settings.guild_key(guild_id: int) -> str` returns `f"dashboard:settings:{guild_id}"`
  - `async settings.save_guild(redis, guild_id: int, values: dict) -> dict` — raises `SettingsError`; returns `guild_current`.
  - `settings.load(redis)` also loads every `dashboard:settings:<digits>` hash.
- Consumes: the existing `Field`, `SettingsError`, `validate`, `_values`, `load_forever`.

- [ ] **Step 1: Move the 8 moderation defaults to config.** `MODERATION_ENABLED`, `MODERATION_FLAG_THRESHOLD`, `MODERATION_DELETE_THRESHOLD`, `QUARANTINE_ENABLED`, `QUARANTINE_THRESHOLD`, `IMAGE_MODERATION_ENABLED`, `RAID_DETECTION_ENABLED`, `SHADOW_MODE_ENABLED` are parsed in `idiot/config.py` exactly as engine parses them today; engine imports them by the same names. Run `python -c "import idiot.moderation.engine"` → no error.

- [ ] **Step 2: Write the failing tests** in `tests/test_settings.py` (new class `GuildSettingsTest(IsolatedAsyncioTestCase)`, clearing `settings._guild_values` in `setUp`):

```python
async def test_guild_get_without_saved_values_uses_defaults(self):
    self.assertIs(settings.guild_get(1, "chat_enabled"), True)
    self.assertEqual(settings.guild_get(None, "mod_flag_threshold"), config.MODERATION_FLAG_THRESHOLD)

async def test_save_guild_is_per_server(self):
    redis = FakeRedis()
    await settings.save_guild(redis, 1, {"group_gambling": False})
    self.assertIs(settings.guild_get(1, "group_gambling"), False)
    self.assertIs(settings.guild_get(2, "group_gambling"), True)
    self.assertEqual(json.loads((await redis.hgetall("dashboard:settings:1"))["group_gambling"]), False)

async def test_switches_must_be_true_or_false(self):
    with self.assertRaises(settings.SettingsError) as caught:
        await settings.save_guild(FakeRedis(), 1, {"chat_enabled": "no"})
    self.assertIn("chat_enabled", caught.exception.errors)

async def test_chance_and_voice_validated(self):
    _, errors = settings.validate({"text_spillover_chance": 1.5, "tts_voice": "nope"}, settings.GUILD_FIELDS)
    self.assertEqual(set(errors), {"text_spillover_chance", "tts_voice"})

async def test_threshold_order_checked_against_saved_values(self):
    redis = FakeRedis()
    await settings.save_guild(redis, 1, {"mod_delete_threshold": 50, "quarantine_threshold": 90})
    with self.assertRaises(settings.SettingsError) as caught:
        await settings.save_guild(redis, 1, {"mod_flag_threshold": 80})
    self.assertEqual(caught.exception.errors, {"mod_flag_threshold": "must be at or below the delete threshold"})
    self.assertEqual(settings.guild_get(1, "mod_flag_threshold"), config.MODERATION_FLAG_THRESHOLD)

async def test_load_reads_every_server(self):
    redis = FakeRedis()
    await redis.hset("dashboard:settings:7", mapping={"voice_enabled": "false"})
    await redis.hset("dashboard:settings:global", mapping={"mention_spam_max": "9"})
    await settings.load(redis)
    self.assertIs(settings.guild_get(7, "voice_enabled"), False)
    self.assertEqual(settings.get("mention_spam_max"), 9)
```

Add `scan_iter(match)` to `tests/fake_redis.py` (async generator over keys matching an `fnmatch` pattern).

- [ ] **Step 3: Run and watch them fail.** `python -m unittest tests.test_settings` → errors: `guild_get` doesn't exist.

- [ ] **Step 4: Implement.** `validate(values, fields=FIELDS)` gains the table argument. New parsers `_switch` (only real `bool`), `_fraction` (0–1, rejects bool/NaN), `_percent` (0–100), `_choice(options)`. Order rule: after per-field parsing, merge `guild_current(guild_id)` with the clean values and require `flag <= delete <= quarantine`; the error goes on whichever field the request changed (flag: "must be at or below the delete threshold"; delete: "must be between the flag and quarantine thresholds"; quarantine: "must be at or above the delete threshold"). `_guild_values: dict[int, dict]` updated only after `hset` succeeds. `load` uses `scan_iter(match="dashboard:settings:*")` and skips keys whose suffix isn't digits.

- [ ] **Step 5: Run.** `python -m unittest tests.test_settings tests.test_dashboard_spending` → OK.

- [ ] **Step 6: Commit** `Add per-server settings the dashboard can change`.

---

### Task 2: Chat, reactions and command groups obey the switches

**Files:**
- Create: `idiot/command_switches.py`
- Modify: `idiot/client.py`, `idiot/main.py` (`load_features`, `on_tree_error`), `idiot/chat/handler.py`, `idiot/chat/reactions.py`
- Test: `tests/test_command_switches.py`

**Interfaces:**
- Consumes: `settings.guild_get`, `settings.GROUPS`.
- Produces:
  - `command_switches.FeatureOff(app_commands.CheckFailure)`
  - `command_switches.remember(group: str, names: Iterable[str]) -> None` — records which root command names belong to a group.
  - `command_switches.group_for(interaction) -> str | None` — group of the interaction's root command (`interaction.command.root_parent or interaction.command`).
  - `async command_switches.check(interaction) -> bool` — True when allowed; otherwise sends the private reply and raises `FeatureOff`.
  - `client.tree` is a `CommandTree` subclass whose `interaction_check` returns `await command_switches.check(interaction)`.

- [ ] **Step 1: Write the failing tests** (`IsolatedAsyncioTestCase`; interactions are `SimpleNamespace` with `guild_id`, `command` (with `name`, `root_parent`) and `response.send_message` as `AsyncMock`; reset `settings._guild_values` and the remembered map in `setUp`):

```python
async def test_disabled_group_blocked_with_private_reply(self):
    command_switches.remember("gambling", ["slots"])
    settings._guild_values[5] = {"group_gambling": False}
    interaction = make_interaction(5, "slots")
    with self.assertRaises(command_switches.FeatureOff):
        await command_switches.check(interaction)
    interaction.response.send_message.assert_awaited_once_with("That's turned off on this server.", ephemeral=True)

async def test_subcommand_uses_root_group(self):
    command_switches.remember("economy", ["shop"])
    settings._guild_values[5] = {"group_economy": False}
    with self.assertRaises(command_switches.FeatureOff):
        await command_switches.check(make_interaction(5, "buy", root="shop"))

async def test_ungrouped_command_allowed(self):
    settings._guild_values[5] = {group: False for group in ("group_" + g for g in settings.GROUPS)}
    self.assertTrue(await command_switches.check(make_interaction(5, "lockdown")))

async def test_other_server_unaffected(self):
    command_switches.remember("gambling", ["slots"])
    settings._guild_values[5] = {"group_gambling": False}
    self.assertTrue(await command_switches.check(make_interaction(6, "slots")))
```

- [ ] **Step 2: Run, watch them fail.** `python -m unittest tests.test_command_switches` → ImportError.

- [ ] **Step 3: Implement.** `main.load_features` derives the group from the module path (`idiot.features.<group>.commands`; the moderation module has no group), and calls `remember(group, names added by register())` by diffing `tree.get_commands()` names before and after. `on_tree_error` returns quietly on `FeatureOff`. `handler.on_message`: when `chat_enabled` is off for the message's guild, a mention is ignored (no reply, no spend); moderation still runs. `reactions.maybe_react` returns early when `reactions_enabled` is off. DMs (`guild` is None) use defaults.

- [ ] **Step 4: Run.** `python -m unittest tests.test_command_switches tests.test_spam_lockout` → OK.

- [ ] **Step 5: Commit** `Let the dashboard switch chat, reactions and command groups off per server`.

---

### Task 3: Voice settings in the Python voice session, and asking idiot-voice to leave

**Files:**
- Modify: `idiot/voice/speech.py`, `idiot/voice/session.py`, `idiot/voice/bridge.py`
- Test: `tests/test_voice_settings.py`

**Interfaces:**
- Consumes: `settings.guild_get`.
- Produces:
  - `speech.synthesize_speech(text: str, voice: str = EDGE_TTS_VOICE) -> bytes | None`
  - `VoiceSession.guild_id` property (`self.voice_client.channel.guild.id`)
  - `async bridge.request_leave(redis, guild_id: int) -> None` — publishes `_encode_frame({"type": "leave", "guildId": str(guild_id)})` on `voice:{guild_id}:control`.

- [ ] **Step 1: Write the failing tests:**

```python
async def test_request_leave_publishes_control_frame(self):
    redis = FakeRedis()
    await bridge.request_leave(redis, 42)
    channel, data = redis.published[-1]
    self.assertEqual(channel, "voice:42:control")
    self.assertEqual(bridge._decode_frame(data)[0], {"type": "leave", "guildId": "42"})

async def test_event_comment_uses_server_chance(self):
    session = make_session(guild_id=9)       # VoiceSession with a stub voice_client/text_channel
    settings._guild_values[9] = {"voice_event_comment_chance": 0.0}
    with patch("idiot.voice.session.ask_claude_voice_event") as ask:
        await session.maybe_comment_on_voice_event("joined", "sam")
    ask.assert_not_called()
```

Add `publish(channel, data)` to `FakeRedis`, appending to `self.published`.

- [ ] **Step 2: Run, watch them fail.** `python -m unittest tests.test_voice_settings`.

- [ ] **Step 3: Implement.** The two chance rolls read `voice_event_comment_chance` / `text_spillover_chance` for `self.guild_id`; the three `synthesize_speech` calls in `session.py` pass `settings.guild_get(self.guild_id, "tts_voice")`; when `voice_replies_enabled` is off, `_finish_capture` drops the capture before transcription and the two `maybe_comment_*` methods return. `stage.py` keeps the default voice.

- [ ] **Step 4: Run.** `python -m unittest tests.test_voice_settings` → OK.

- [ ] **Step 5: Commit** `Read voice behaviour from per-server settings`.

---

### Task 4: idiot-voice refuses /joincall when voice is off

**Files:**
- Create: `idiot-voice/src/settings.ts`
- Modify: `idiot-voice/src/index.ts` (the `joincall` branch of `interactionCreate`)

**Interfaces:**
- Produces: `voiceEnabled(redis: Redis, guildId: string): Promise<boolean>` — `HGET dashboard:settings:{guildId} voice_enabled`; `"false"` → false; missing, unparsable or a Redis error → true. One shared `Redis` made in `index.ts` with `maxRetriesPerRequest: 1`, `commandTimeout: 1000`, and an `error` listener.

- [ ] **Step 1: Write the check script.** `idiot-voice` has no test runner, so the check lives in the scratchpad, not the repo: a `tsx` script that imports `voiceEnabled` and prints the result for a missing key, `"false"`, `"true"`, and a Redis URL that refuses connections. Run it before implementing → fails to import.

- [ ] **Step 2: Implement** `settings.ts`, and in the `joincall` branch, before `deferReply`: if `!(await voiceEnabled(...))` reply `{ content: "Voice is turned off on this server.", ephemeral: true }` and return.

- [ ] **Step 3: Verify.** `cd idiot-voice && npx tsc --noEmit` → no errors. Check script against local Redis → `true, false, true, true` (the last within ~1 s).

- [ ] **Step 4: Commit** `Refuse /joincall when voice is turned off on the dashboard`.

---

### Task 5: Moderation reads per-server settings, and indexes recent cases

**Files:**
- Modify: `idiot/moderation/engine.py`
- Test: `tests/test_moderation_settings.py`

**Interfaces:**
- Consumes: `settings.guild_get`.
- Produces:
  - `engine.pick_action(confidence: float, guild_id: int | None) -> str` — `"quarantine" | "delete" | "flag" | "allow"` from that server's thresholds; used by `evaluate_message`.
  - `engine.recent_key(guild_id: int) -> str` returns `f"moderation:recent:{guild_id}"`; `_save_decision` also `lpush`es the decision id there and `ltrim`s to 200, when `data` has `guild_id`.
  - Decision records saved by `handle_message` gain `"guild_id"` and `"thresholds": {"flag", "delete", "quarantine"}`; `_format_explanation` uses `data["thresholds"]` when present.
  - `async engine.recent_decisions(guild_id: int, limit: int = 50) -> list[dict]` — ids from `recent_key`, records via `mget`, each with `"id"` added; `[]` when Redis is unavailable.

- [ ] **Step 1: Write the failing tests:**

```python
def test_pick_action_uses_server_thresholds(self):
    settings._guild_values[3] = {"mod_flag_threshold": 10, "mod_delete_threshold": 30, "quarantine_threshold": 50}
    self.assertEqual(engine.pick_action(35, 3), "delete")
    self.assertEqual(engine.pick_action(35, 4), "flag")   # defaults 20/70/95

async def test_moderation_off_skips_the_server(self):
    settings._guild_values[3] = {"moderation_enabled": False}
    with patch.object(engine, "evaluate_message") as evaluate:
        await engine.handle_message(client_stub, make_message(guild_id=3, content="hi"))
    evaluate.assert_not_called()

async def test_saved_decision_is_indexed_per_server(self):
    redis = FakeRedis()
    with patch.object(engine, "_get_redis", AsyncMock(return_value=redis)):
        await engine._save_decision("abc123abc123", {"guild_id": 3, "action": "flag"})
        records = await engine.recent_decisions(3)
    self.assertEqual([r["id"] for r in records], ["abc123abc123"])
```

Add `lpush`, `lrange` and `mget` to `FakeRedis`.

- [ ] **Step 2: Run, watch them fail.** `python -m unittest tests.test_moderation_settings`.

- [ ] **Step 3: Implement.** In `handle_message`, the `MODERATION_ENABLED`, `IMAGE_MODERATION_ENABLED`, `SHADOW_MODE_ENABLED` and `QUARANTINE_ENABLED` checks read the message's server. In `evaluate_message`, the enabled check and the raid content/velocity bonuses read `guild_id`'s `moderation_enabled` / `raid_detection_enabled`. `evaluate_image` drops its two enabled checks (its only caller already made them). The `/modlogchannel` channel stays one setting for all servers (ruling: per-server log channels would change every alert call site in a 3,100-line file; the dashboard edits the same value through `set_log_channel`).

- [ ] **Step 4: Run.** `python -m unittest tests.test_moderation_settings tests.test_settings` → OK.

- [ ] **Step 5: Commit** `Read moderation settings per server and keep a list of recent cases`.

---

### Task 6: Lockdown as a function the dashboard can call

**Files:**
- Create: `idiot/moderation/lockdown.py`
- Modify: `idiot/moderation/commands.py` (`/lockdown` uses it)
- Test: `tests/test_lockdown.py`

**Interfaces:**
- Produces:
  - `async lockdown.set_locked(guild, locking: bool, reason: str) -> tuple[int, int]` — (changed, failed), same overwrite rule as today (`False` when locking, `None` when unlocking).
  - `lockdown.locked_channels(guild) -> int` — text channels where `@everyone` has `send_messages` set to `False`.

- [ ] **Step 1: Write the failing tests** with stub channels whose `set_permissions` is an `AsyncMock`, one raising `discord.Forbidden`:

```python
async def test_lock_counts_failures_without_raising(self):
    guild = make_guild([ok_channel(), ok_channel(), forbidden_channel()])
    self.assertEqual(await lockdown.set_locked(guild, True, "test"), (2, 1))

def test_locked_channels_counts_send_false(self):
    guild = make_guild([channel_with(send_messages=False), channel_with(send_messages=None)])
    self.assertEqual(lockdown.locked_channels(guild), 1)
```

- [ ] **Step 2: Run, watch them fail.** `python -m unittest tests.test_lockdown`.
- [ ] **Step 3: Implement**, and make `/lockdown` call `set_locked` with its existing reply and mod-log notice.
- [ ] **Step 4: Run.** `python -m unittest tests.test_lockdown` → OK.
- [ ] **Step 5: Commit** `Move lockdown into a function the dashboard can share`.

---

### Task 7: Dashboard API for per-server settings and voice

**Files:**
- Create: `idiot/dashboard/guild_settings.py`
- Modify: `idiot/dashboard/server.py` (add routes), `idiot/dashboard/spending.py` (move `_json_body` to `idiot/dashboard/api.py` as `json_body` so both files share it)
- Test: `tests/test_dashboard_guild_settings.py`

**Interfaces:**
- Consumes: `settings.guild_current`, `settings.save_guild`, `settings.TTS_VOICES`, `bridge.request_leave`, `bridge.redis_voice_sessions`, `api.CLIENT_KEY`, `api.REDIS_KEY`, `api.VOICE_SESSIONS_KEY`.
- Produces:
  - `GET /api/guild-settings?guild=<id>` → `{"settings": {...}, "tts_voices": [...], "groups": [...], "voice": {"in_call": bool, "channel": str | None}}`
  - `POST /api/guild-settings` body `{"guild": "<id>", "values": {...}}` → 200 `{"settings"}`, 400 `{"errors"}`, 503 `{"error"}`. Saving `voice_enabled: false` while in a call also calls `request_leave`.
  - `POST /api/voice/leave` body `{"guild": "<id>"}` → 200 `{"ok": true}`; 409 `{"error": "Not in a call"}`.
  - `api.guild_from(request, raw) -> int` — raises 400 unless `raw` is a digit string in the session's guild list and the bot is still in that server.

- [ ] **Step 1: Write the failing tests** (`AioHTTPTestCase` built like `tests/test_dashboard_spending.py`):
  - `test_get_returns_defaults_and_voices` — `settings["chat_enabled"] is True`, `"en-US-GuyNeural" in tts_voices`.
  - `test_save_and_read_back` — POST `{"group_pets": false}` → 200, GET shows it false.
  - `test_bad_value_is_400_with_field_errors` — `{"mod_flag_threshold": "lots"}` → 400, `"mod_flag_threshold" in errors`.
  - `test_unknown_guild_is_400` — a guild not in the session → 400 and nothing in FakeRedis.
  - `test_save_with_redis_down_is_503` — `DeadRedis` → 503.
  - `test_turning_voice_off_in_a_call_asks_it_to_leave` — a voice session for the guild exists; saving `voice_enabled: false` publishes on `voice:<id>:control`.
  - `test_leave_when_not_in_call_is_409`.
- [ ] **Step 2: Run, watch them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** `python -m unittest tests.test_dashboard_guild_settings tests.test_dashboard_spending` → OK.
- [ ] **Step 5: Commit** `Add the per-server settings API`.

---

### Task 8: Dashboard API for moderation

**Files:**
- Create: `idiot/dashboard/moderation.py`
- Modify: `idiot/dashboard/server.py`
- Test: `tests/test_dashboard_moderation.py`

**Interfaces:**
- Consumes: `engine.MODERATION_LOG_CHANNEL_ID`, `engine.set_log_channel`, `engine.recent_decisions`, `engine._label_decision`, `engine.post_mod_alert`, `lockdown.set_locked`, `lockdown.locked_channels`, `api.guild_from`, `api.json_body`.
- Produces:
  - `GET /api/moderation?guild=<id>` → `{"log_channel": {"id": str | None, "name": str | None}, "channels": [{"id", "name"}], "lockdown": {"locked": int, "total": int}, "cases": [{"id", "action", "confidence", "category", "reasoning", "author_name", "channel_name", "content", "created_at", "outcome"}]}` (cases newest first, at most 50).
  - `POST /api/moderation/log-channel` `{"guild", "channel_id"}` → 200; 400 if the channel isn't a text channel in that server.
  - `POST /api/moderation/lockdown` `{"guild", "action": "lock" | "unlock"}` → 200 `{"changed", "failed"}`; posts the mod-log notice "Server locked from the dashboard (N channels)".
  - `POST /api/moderation/feedback` `{"decision_id", "outcome": "confirmed" | "false_positive"}` → 200 `{"ok"}`; 404 if the record is gone; 400 for any other outcome.

- [ ] **Step 1: Write the failing tests:** `test_cases_only_from_this_server`, `test_feedback_labels_the_decision` (record's `outcome` becomes `"false_positive"`), `test_feedback_rejects_other_outcomes`, `test_log_channel_must_be_in_the_server`, `test_lockdown_reports_changed_and_failed`. Engine functions and the guild are stubbed with `patch`; decisions live in FakeRedis.
- [ ] **Step 2: Run, watch them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** `python -m unittest tests.test_dashboard_moderation` → OK.
- [ ] **Step 5: Commit** `Add the moderation API`.

---

### Task 9: Features and Voice pages, and the Overview summary

**Files:**
- Create: `idiot/dashboard/static/switches.js` (Features and Voice pages)
- Modify: `index.html`, `app.js`, `app.css`, `icons.svg` (Lucide `toggle-right`, `mic`)

**Interfaces:**
- Consumes: Task 7 endpoints, `postJSON` and the server picker from `app.js`.
- Produces: `window.Switches = {init(postJSON), show(data, guildId)}`; views `#features` and `#voice`.

- [ ] **Step 1: Build the pages.** Features: rows of label + switch (`<input type="checkbox" role="switch">` styled as a switch) for chat replies, random reactions, voice, moderation, and the eight groups. Changing one posts just that value; on failure the switch goes back and the row shows the error. Voice: switch for replies; two percentage inputs (shown 0–100, sent 0–1) and a voice `<select>` with a Save button and per-field errors like the Limits form; "In call: <channel>" with a "Leave call" button, or "Not in a call". Overview gains a "Turned off here" card listing what's off in the selected server, or "Nothing".
- [ ] **Step 2: Check in the browser** with the throwaway preview (puppeteer-core + headless Edge): toggling a switch survives a reload; a bad percentage shows its error; Leave call hides when not in a call; 1400px and 1024px layouts fit; no console errors except deliberate 4xx.
- [ ] **Step 3: Commit** `Add the Features and Voice pages`.

---

### Task 10: Moderation page

**Files:**
- Create: `idiot/dashboard/static/moderation.js`
- Modify: `index.html`, `app.js`, `app.css`, `icons.svg` (Lucide `shield`)

**Interfaces:**
- Consumes: Task 7 and 8 endpoints.
- Produces: `window.Moderation = {init(postJSON), show(settingsData, moderationData, guildId)}`; view `#moderation`.

- [ ] **Step 1: Build the page.** Cards: switches (moderation, quarantine, image moderation, raid detection, shadow mode); thresholds form (flag, delete, quarantine) with per-field errors; mod-log channel `<select>` labelled "Mod-log channel (all servers)"; lockdown card showing "N of M channels locked" with Lock / Unlock buttons behind a `confirm()`; recent cases list (time, action, confidence, author, channel, message text, reasoning in a `<details>`), each with "Correct" and "False positive" buttons that disappear once labelled.
- [ ] **Step 2: Check in the browser** as in Task 9, plus: a threshold out of order shows the error under that field; lockdown asks first; labelling a case updates it on the next poll.
- [ ] **Step 3: Commit** `Add the Moderation page`.

---

## Final steps

- Full suite: `python -m unittest` minus `tests.test_transcription` (machine lacks memory to load the speech model), and `cd idiot-voice && npx tsc --noEmit`.
- README: one paragraph on the new pages, and that the voice switch needs `idiot-voice` restarted once to pick up the check.
