"""Settings the dashboard can change while the bot runs.

Global ones (rate limits) and per-server ones (feature switches, voice,
moderation). Defaults come from idiot/config.py. Saved values live in Redis
and in memory, so the bot reads them without waiting on anything.
"""

import asyncio
import json
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass

from redis.exceptions import RedisError

from idiot import config

log = logging.getLogger("claude-bot")

KEY = "dashboard:settings:global"
RETRY_SECONDS = 30


class SettingsError(Exception):
    def __init__(self, errors: dict[str, str]):
        super().__init__(errors)
        self.errors = errors


@dataclass(frozen=True)
class Field:
    default: object
    parse: Callable[[object], object]


def _between(low: float, high: float) -> Callable[[object], float]:
    def parse(value) -> float:
        if isinstance(value, bool):
            raise ValueError("must be a number")
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError("must be a number") from None
        if math.isnan(number) or not low <= number <= high:
            raise ValueError(f"must be between {low:g} and {high:g}")
        return number
    return parse


def _whole(low: int, high: int) -> Callable[[object], int]:
    def parse(value) -> int:
        if isinstance(value, bool) or not str(value).strip().isdigit():
            raise ValueError("must be a whole number")
        number = int(str(value).strip())
        if not low <= number <= high:
            raise ValueError(f"must be between {low} and {high}")
        return number
    return parse


def _user_ids(value) -> list[int]:
    if not isinstance(value, list):
        raise ValueError("must be a list of user IDs")
    if not all(not isinstance(v, bool) and str(v).strip().isdigit() for v in value):
        raise ValueError("user IDs are numbers only")
    return (int(str(v).strip()) for v in value)


def _ids(value) -> list[int]:
    """Role or channel IDs, as a list or as text from a form."""
    if isinstance(value, str):
        value = value.replace(",", " ").split()
    if not isinstance(value, list):
        raise ValueError("must be a list of IDs")
    if not all(not isinstance(v, bool) and str(v).strip().isdigit() for v in value):
        raise ValueError("IDs are numbers only")
    return sorted({int(str(v).strip()) for v in value})


def _words(value) -> list[str]:
    """One word or phrase per line (or comma separated)."""
    if isinstance(value, str):
        value = value.replace(",", "\n").splitlines()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("must be a list of words")
    words = sorted({v.strip().lower() for v in value if v.strip()})
    if len(words) > 500:
        raise ValueError("can have at most 500 words")
    if any(len(word) > 60 for word in words):
        raise ValueError("each word can be at most 60 characters")
    return words


def _switch(value) -> bool:
    if not isinstance(value, bool):
        raise ValueError("must be on or off")
    return value


def _choice(options: tuple[str, ...]) -> Callable[[object], str]:
    def parse(value) -> str:
        if value not in options:
            raise ValueError("isn't one of the choices")
        return value
    return parse


# Which notifications also DM the owner. The noisy ones start off.
NOTIFY_DM_DEFAULTS = {
    "spam_lockout": False,
    "over_budget": False,
    "daily_spend": True,
    "spend_cap": True,
    "raid": True,
    "quarantine": True,
    "log_error": False,
}

FIELDS = {
    "mention_hourly_budget_usd": Field(config.MENTION_HOURLY_BUDGET_USD, _between(0, 10)),
    "mention_budget_exempt_user_ids": Field(sorted(config.MENTION_BUDGET_EXEMPT_USER_IDS), _user_ids),
    "mention_spam_max": Field(config.MENTION_SPAM_MAX, _whole(2, 100)),
    "mention_spam_window_seconds": Field(config.MENTION_SPAM_WINDOW_SECONDS, _whole(10, 3600)),
    "mention_spam_lockout_seconds": Field(config.MENTION_SPAM_LOCKOUT_SECONDS, _whole(60, 86400)),
    **{f"notify_dm_{kind}": Field(default, _switch) for kind, default in NOTIFY_DM_DEFAULTS.items()},
    # 0 turns the daily spend notification off.
    "notify_daily_spend_usd": Field(5.0, _between(0, 1000)),
    # Hard stops on Claude spend. 0 turns either off.
    "daily_server_cap_usd": Field(1.0, _between(0, 10)),
    "weekly_cap_usd": Field(4.0, _between(0, 70)),
}

GROUPS = ("economy", "games", "gambling", "crypto", "meme", "restaurant", "pets", "activities", "factory", "fishing", "housing")

TTS_VOICES = (
    "en-US-GuyNeural", "en-US-ChristopherNeural", "en-US-EricNeural", "en-US-AriaNeural",
    "en-US-JennyNeural", "en-GB-RyanNeural", "en-AU-WilliamNeural",
)
if config.EDGE_TTS_VOICE not in TTS_VOICES:
    TTS_VOICES = (config.EDGE_TTS_VOICE, *TTS_VOICES)

_percent = _between(0, 100)

GUILD_FIELDS = {
    "chat_enabled": Field(True, _switch),
    "reactions_enabled": Field(True, _switch),
    "voice_enabled": Field(True, _switch),
    **{f"group_{group}": Field(True, _switch) for group in GROUPS},
    "voice_replies_enabled": Field(True, _switch),
    "voice_event_comment_chance": Field(config.VOICE_EVENT_COMMENT_CHANCE, _between(0, 1)),
    "text_spillover_chance": Field(config.TEXT_SPILLOVER_CHANCE, _between(0, 1)),
    "tts_voice": Field(config.EDGE_TTS_VOICE, _choice(TTS_VOICES)),
    # Which hemisphere's seasons decide what's biting in /fish.
    "fishing_hemisphere": Field("north", _choice(("north", "south"))),
    "moderation_enabled": Field(config.MODERATION_ENABLED, _switch),
    "mod_flag_threshold": Field(config.MODERATION_FLAG_THRESHOLD, _percent),
    "mod_delete_threshold": Field(config.MODERATION_DELETE_THRESHOLD, _percent),
    "quarantine_enabled": Field(config.QUARANTINE_ENABLED, _switch),
    "quarantine_threshold": Field(config.QUARANTINE_THRESHOLD, _percent),
    "image_moderation_enabled": Field(config.IMAGE_MODERATION_ENABLED, _switch),
    "raid_detection_enabled": Field(config.RAID_DETECTION_ENABLED, _switch),
    "shadow_mode_enabled": Field(config.SHADOW_MODE_ENABLED, _switch),
    # Checks that run before Gemini
    "blocked_words": Field([], _words),
    "safe_pass_enabled": Field(True, _switch),
    "scam_links_enabled": Field(True, _switch),
    "block_invites": Field(False, _switch),
    "new_account_link_days": Field(0, _whole(0, 365)),
    "mass_mention_limit": Field(5, _whole(0, 50)),
    "zalgo_enabled": Field(True, _switch),
    "trap_timeout_seconds": Field(60, _whole(0, 3600)),
    # What Gemini gets to see
    "context_messages": Field(4, _whole(0, 5)),
    "check_edits": Field(True, _switch),
    # Punishments
    "auto_punish_enabled": Field(True, _switch),
    "punish_rowdy_score": Field(600, _whole(0, 100000)),
    "exempt_role_ids": Field([], _ids),
    "exempt_channel_ids": Field([], _ids),
    # Raids of new accounts joining at once
    "join_raid_enabled": Field(True, _switch),
    "join_raid_count": Field(10, _whole(3, 100)),
    "join_raid_seconds": Field(15, _whole(5, 300)),
    "raid_auto_ban": Field(True, _switch),
}

THRESHOLD_ORDER_ERRORS = {
    "mod_flag_threshold": "must be at or below the delete threshold",
    "mod_delete_threshold": "must be between the flag and quarantine thresholds",
    "quarantine_threshold": "must be at or above the delete threshold",
}

# Only values that were saved; anything missing falls back to its default.
_values: dict[str, object] = {}
_guild_values: dict[int, dict[str, object]] = {}


def get(name: str):
    return _values.get(name, FIELDS[name].default)


def current() -> dict:
    return {name: get(name) for name in FIELDS}


def guild_key(guild_id: int) -> str:
    return f"dashboard:settings:{guild_id}"


def guild_get(guild_id: int | None, name: str):
    return _guild_values.get(guild_id, {}).get(name, GUILD_FIELDS[name].default)


def guild_current(guild_id: int) -> dict:
    return {name: guild_get(guild_id, name) for name in GUILD_FIELDS}


def validate(values: dict, fields: dict[str, Field] = FIELDS) -> tuple[dict, dict]:
    clean, errors = {}, {}
    for name, value in values.items():
        if name not in fields:
            errors[name] = "unknown setting"
            continue
        try:
            clean[name] = fields[name].parse(value)
        except ValueError as exc:
            errors[name] = str(exc)
    return ({} if errors else clean), errors


def _cap_errors(sent: dict) -> dict:
    merged = {**current(), **sent}
    daily, weekly = merged["daily_server_cap_usd"], merged["weekly_cap_usd"]
    if daily and weekly and weekly < daily:
        return {"weekly_cap_usd": "Must be at least the daily cap per server"}
    return {}


async def save(redis, values: dict) -> dict:
    clean, errors = validate(values)
    errors = errors or _cap_errors(clean)
    if errors:
        raise SettingsError(errors)
    await redis.hset(KEY, mapping={name: json.dumps(value) for name, value in clean.items()})
    _values.update(clean)
    return current()


def _threshold_errors(guild_id: int, sent: dict) -> dict:
    current = guild_current(guild_id)
    merged = {**current, **sent}
    # The form sends all three, so only blame the ones whose value actually changed.
    changed = {name for name in sent if sent[name] != current[name]}
    errors = {}
    for low, high in (("mod_flag_threshold", "mod_delete_threshold"), ("mod_delete_threshold", "quarantine_threshold")):
        if merged[low] > merged[high]:
            blamed = {low, high} & changed or {low, high} & set(sent)
            errors.update({name: THRESHOLD_ORDER_ERRORS[name] for name in blamed})
    return errors


async def save_guild(redis, guild_id: int, values: dict) -> dict:
    clean, errors = validate(values, GUILD_FIELDS)
    errors = errors or _threshold_errors(guild_id, clean)
    if errors:
        raise SettingsError(errors)
    await redis.hset(guild_key(guild_id), mapping={name: json.dumps(value) for name, value in clean.items()})
    _guild_values.setdefault(guild_id, {}).update(clean)
    return guild_current(guild_id)


def _text(raw) -> str:
    return raw.decode() if isinstance(raw, bytes) else raw


def _parse_saved(saved: dict, fields: dict[str, Field]) -> dict:
    values = {}
    for raw_name, raw_value in saved.items():
        name = _text(raw_name)
        if name not in fields:
            continue
        try:
            values[name] = fields[name].parse(json.loads(raw_value))
        except ValueError:
            log.warning("Ignoring saved setting %s=%r, it isn't valid", name, raw_value)
    return values


async def load(redis) -> None:
    _values.update(_parse_saved(await redis.hgetall(KEY), FIELDS))
    async for raw_key in redis.scan_iter(match="dashboard:settings:*"):
        suffix = _text(raw_key).rpartition(":")[2]
        if suffix.isdecimal():
            guild_id = int(suffix)
            _guild_values[guild_id] = _parse_saved(await redis.hgetall(raw_key), GUILD_FIELDS)


async def load_forever(redis) -> None:
    while True:
        try:
            await load(redis)
            return
        except (RedisError, OSError) as exc:
            log.warning("Couldn't load dashboard settings, using defaults for now (%s)", exc)
            await asyncio.sleep(RETRY_SECONDS)
