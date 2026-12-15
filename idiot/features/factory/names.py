"""Checks a factory or monopoly name before it's saved. Names are permanent
and show up on leaderboards, so they go through the server's moderation
first."""
import logging

from idiot import settings
from idiot.moderation import engine, prechecks

from .config import NAME_MAX

log = logging.getLogger("claude-bot")


async def check_name(name: str, guild_id: int) -> tuple[str | None, str | None]:
    """Returns (the cleaned name, None), or (None, why it was refused)."""
    name = name.strip()
    if not name:
        return None, "The name can't be empty."
    if len(name) > NAME_MAX:
        return None, f"Keep the name to {NAME_MAX} characters."
    if "\n" in name or "@" in name or "<" in name:
        return None, "The name can't have line breaks or mentions."
    if prechecks.blocked_word(name, tuple(settings.guild_get(guild_id, "blocked_words"))):
        return None, "That name isn't allowed here."
    if settings.guild_get(guild_id, "moderation_enabled") and engine.GEMINI_API_KEY:
        try:
            result = await engine.evaluate_message(name, guild_id=guild_id)
        except Exception:
            log.warning("Couldn't check factory name %r, allowing it", name, exc_info=True)
            return name, None
        if result.action in ("delete", "flag"):
            return None, "That name isn't allowed here."
    return name, None
