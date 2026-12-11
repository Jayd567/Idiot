"""Gathers the conversation and server-profile context for a reply."""

import re

import discord

from idiot.client import client
from idiot.config import CONTEXT_MESSAGE_COUNT, PROFILE_KEYWORDS, SUPPORTED_IMAGE_TYPES

MENTION_RE = re.compile(r"<@!?(\d+)>")


def strip_mentions(text: str) -> str:
    """Remove the raw <@123456> mention tokens Discord embeds in content."""
    return MENTION_RE.sub("", text).strip()


async def resolve_reply_target(message: discord.Message) -> discord.Message | None:
    """If `message` is a reply, return the message it replies to (fetching
    it if it wasn't already cached on the reference)."""
    ref = message.reference
    if ref is None:
        return None
    resolved = ref.resolved
    if isinstance(resolved, discord.Message):
        return resolved
    try:
        return await message.channel.fetch_message(ref.message_id)
    except (discord.NotFound, discord.HTTPException):
        return None


async def build_context(
    message: discord.Message,
) -> tuple[str, str, discord.Message | None]:
    """
    Build (transcript, reply_target_line, reply_target):
    - transcript: the last CONTEXT_MESSAGE_COUNT channel messages
      (oldest first, current message last), each tagged with who sent it.
    - reply_target_line: an unambiguous statement of what `message` is a
      reply to, if anything, so Claude never has to guess who "he"/"this
      man" refers to.
    - reply_target: the actual discord.Message being replied to (or None),
      so the caller can also pull its image attachments.
    """
    history = [
        m
        async for m in message.channel.history(
            limit=CONTEXT_MESSAGE_COUNT, before=message
        )
    ]
    history.reverse()  # oldest first

    reply_target = await resolve_reply_target(message)

    # If the reply target fell outside the last N messages, make sure it's
    # still included so it's visible in the transcript.
    if reply_target is not None and all(m.id != reply_target.id for m in history):
        history.insert(0, reply_target)

    history.append(message)

    lines = []
    for m in history:
        text = strip_mentions(m.content) or "(no text)"
        image_note = ""
        if any(
            a.content_type in SUPPORTED_IMAGE_TYPES
            for a in m.attachments
            if a.content_type
        ):
            image_note = " [has image attached]"
        tag = "  <-- REPLYING TO THIS ONE" if (
            reply_target is not None and m.id == reply_target.id
        ) else ""
        lines.append(f"{m.author.display_name}: {text}{image_note}{tag}")
    transcript = "\n".join(lines)

    if reply_target is not None:
        target_text = strip_mentions(reply_target.content) or "(no text)"
        reply_target_line = (
            f'This message is a reply to {reply_target.author.display_name}\'s '
            f'message: "{target_text}"'
        )
    else:
        reply_target_line = (
            "This message is NOT a reply to anything — it's a fresh message "
            "in the channel."
        )

    return transcript, reply_target_line, reply_target


def wants_profile_info(text: str) -> bool:
    """True if the question is actually asking about someone's server
    profile (roles, join date, etc.) — this gates the lookup so it only
    runs when asked, not on every mention."""
    lower = text.lower()
    return any(keyword in lower for keyword in PROFILE_KEYWORDS)


async def get_profile_context(
    message: discord.Message,
    reply_target: discord.Message | None,
    question: str,
) -> str | None:
    """
    If the question is asking about someone's server profile, fetch their
    roles/join date/account age and return it as a text block for Claude.
    Returns None if not asked, not in a server, or the lookup fails —
    keeping this a no-op (no extra Discord calls) on ordinary questions.
    """
    if message.guild is None or not wants_profile_info(question):
        return None

    target_member: discord.Member | None = None

    # Prefer an explicitly @-mentioned user (other than the bot itself).
    for user in message.mentions:
        if user.id == client.user.id:
            continue
        target_member = message.guild.get_member(user.id)
        if target_member is None:
            try:
                target_member = await message.guild.fetch_member(user.id)
            except (discord.NotFound, discord.HTTPException):
                target_member = None
        break

    # Otherwise, whoever wrote the message being replied to.
    if target_member is None and reply_target is not None:
        target_member = message.guild.get_member(reply_target.author.id)
        if target_member is None:
            try:
                target_member = await message.guild.fetch_member(
                    reply_target.author.id
                )
            except (discord.NotFound, discord.HTTPException):
                target_member = None

    # Otherwise, fall back to whoever asked.
    if target_member is None:
        target_member = message.guild.get_member(message.author.id)

    if target_member is None:
        return None

    roles = [r.name for r in target_member.roles if r.name != "@everyone"]
    roles_str = ", ".join(roles) if roles else "no roles"
    joined = (
        target_member.joined_at.strftime("%Y-%m-%d")
        if target_member.joined_at
        else "unknown"
    )
    created = target_member.created_at.strftime("%Y-%m-%d")

    return (
        f"Server profile for {target_member.display_name}:\n"
        f"- Roles: {roles_str}\n"
        f"- Joined this server: {joined}\n"
        f"- Account created: {created}\n"
        "(Discord doesn't expose an 'About Me' bio to bots — this is the "
        "closest real info available, so use it if bio/profile was asked "
        "about instead of saying you don't know.)"
    )
