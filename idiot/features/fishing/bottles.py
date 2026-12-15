"""Messages in bottles: notes players write for someone else in their
server to fish up. Notes are anonymous to the finder, checked before they
go in, and reportable once found. No discord.py."""
import json
import logging
import re
import uuid

from idiot import settings
from idiot.features.economy import atomic
from idiot.moderation import engine, prechecks

from .config import NOTE_DAYS, NOTE_MAX, NOTES_PER_PLAYER

log = logging.getLogger("claude-bot")

FOUND_KEEP_SECONDS = 14 * 86400  # how long a found note can still be reported
MAX_LINES = 5
_LINK = re.compile(r"https?://|www\.|discord\.gg|\.(?:com|net|org|gg|io)\b", re.I)


class Refused(Exception):
    pass


def _pool_key(guild_id: int) -> str:
    return f"fishing:bottles:{guild_id}"


def _found_key(guild_id: int, note_id: str) -> str:
    return f"fishing:found:{guild_id}:{note_id}"


async def check_note(text: str, guild_id: int) -> tuple[str | None, str | None]:
    """Returns (the cleaned note, None), or (None, why it was refused)."""
    text = text.strip()
    if not text:
        return None, "The note's empty."
    if len(text) > NOTE_MAX:
        return None, f"Keep it to {NOTE_MAX} characters."
    if text.count("\n") >= MAX_LINES:
        return None, f"Keep it to {MAX_LINES} lines."
    if "@" in text or "<" in text or _LINK.search(text):
        return None, "Notes can't have links or mentions."
    if prechecks.blocked_word(text, tuple(settings.guild_get(guild_id, "blocked_words"))):
        return None, "That note isn't allowed here."
    if settings.guild_get(guild_id, "moderation_enabled") and engine.GEMINI_API_KEY:
        try:
            result = await engine.evaluate_message(text, guild_id=guild_id)
        except Exception:
            # Same as factory names: a found note can still be reported.
            log.warning("Couldn't check bottle note %r, allowing it", text, exc_info=True)
            return text, None
        if result.action in ("delete", "flag"):
            return None, "That note isn't allowed here."
    return text, None


async def _notes(redis, guild_id: int, now: float) -> dict[str, dict]:
    """The pool, with notes past NOTE_DAYS dropped."""
    key = _pool_key(guild_id)
    notes, expired = {}, []
    for note_id, raw in (await redis.hgetall(key)).items():
        note_id, note = atomic.to_str(note_id), json.loads(atomic.to_str(raw))
        if now - note["at"] > NOTE_DAYS * 86400:
            expired.append(note_id)
        else:
            notes[note_id] = {"id": note_id, **note}
    if expired:
        await redis.hdel(key, *expired)
    return notes


async def waiting(redis, guild_id: int, author_id: int, now: float) -> int:
    return sum(1 for note in (await _notes(redis, guild_id, now)).values() if note["author"] == author_id)


async def add_note(redis, guild_id: int, author_id: int, text: str, now: float) -> str:
    if await waiting(redis, guild_id, author_id, now) >= NOTES_PER_PLAYER:
        raise Refused(f"You already have {NOTES_PER_PLAYER} notes out there. Wait for someone to find one.")
    note_id = uuid.uuid4().hex[:10]
    await redis.hset(_pool_key(guild_id), note_id, json.dumps({"author": author_id, "text": text, "at": now}))
    return note_id


async def take_note(redis, guild_id: int, finder_id: int, now: float, rng) -> dict | None:
    """A random note someone else wrote, taken out of the pool."""
    others = [note for note in (await _notes(redis, guild_id, now)).values() if note["author"] != finder_id]
    if not others:
        return None
    note = rng.choice(sorted(others, key=lambda n: n["id"]))
    if not await redis.hdel(_pool_key(guild_id), note["id"]):
        return None  # someone else fished it up first
    return note


async def remember_found(redis, guild_id: int, note: dict) -> None:
    await redis.set(_found_key(guild_id, note["id"]), json.dumps(note), ex=FOUND_KEEP_SECONDS)


async def report_target(redis, guild_id: int, note_id: str) -> dict | None:
    """The found note to report, once. None if it's gone or already reported."""
    raw = await redis.getdel(_found_key(guild_id, note_id))
    return json.loads(atomic.to_str(raw)) if raw else None
