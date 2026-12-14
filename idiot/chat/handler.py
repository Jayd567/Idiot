"""Entry point for every message the bot sees."""

import asyncio
import datetime
import logging
import time

import discord

from idiot import notify, rowdy, settings, spend
from idiot.chat.budget import check_spam, mention_bucket, spam_lockout_minutes_left
from idiot.chat.context import build_context, get_profile_context, strip_mentions
from idiot.chat.links import fetch_link_summary
from idiot.chat.media import collect_embed_context, collect_images, fetch_youtube_info
from idiot.chat.reactions import maybe_react
from idiot.chat.replies import CAP_REPLIES, ask_claude
from idiot.client import client
from idiot.config import (
    MAX_IMAGES_PER_REQUEST,
    URL_RE,
    YOUTUBE_RE,
)
from idiot.voice.session import voice_sessions
from idiot.voice.transcription import collect_audio_transcripts

log = logging.getLogger("claude-bot")

# (period, server, day or week start) already told about a spend cap.
_cap_replied: set[tuple] = set()


async def _reply_once_capped(message: discord.Message, guild_id: int | None, period: str) -> None:
    now = time.time()
    since = spend.week_start(now) if period == "week" else datetime.date.fromtimestamp(now).isoformat()
    key = (period, guild_id, since)
    if key in _cap_replied:
        return
    _cap_replied.add(key)
    try:
        await message.reply(CAP_REPLIES[period], mention_author=False)
    except discord.HTTPException:
        pass


async def on_message(message: discord.Message):
    if message.author.bot:
        return

    # Content moderation: runs on EVERY message (not just ones that
    # mention the bot), as an independent background task -- see
    # idiot/moderation. A no-op if GEMINI_API_KEY isn't set or
    # MODERATION_ENABLED=false, and any internal failure there is caught
    # and logged rather than affecting anything below this line.
    try:
        from idiot.moderation import engine
        engine.hook_on_message(client, message)
    except Exception:
        log.exception("Failed to hook moderation for a message (non-fatal)")

    if client.user not in message.mentions:
        await maybe_react(message)
        # Text-channel spillover: if he's currently in a call whose text
        # channel is this one, he's "listening" to both -- sometimes react
        # out loud in the call to a message nobody actually said to him.
        session = voice_sessions.get(message.guild.id) if message.guild else None
        if session is not None and session.text_channel.id == message.channel.id:
            asyncio.create_task(session.maybe_comment_on_text_message(message))
        return

    guild_id = message.guild.id if message.guild else None
    if not settings.guild_get(guild_id, "chat_enabled"):
        return

    period = spend.cap_reached(guild_id, time.time())
    if period:
        await _reply_once_capped(message, guild_id, period)
        return

    # Spam lockout, then hourly spend limit -- both checked before any
    # context gathering, so a rate-limited user costs nothing at all.
    if message.author.id not in settings.get("mention_budget_exempt_user_ids"):
        locked_out, just_locked = check_spam(message.author.id)
        if locked_out:
            if just_locked:
                if message.guild:
                    rowdy.record_soon(rowdy.record_lockout(rowdy.client(), message.guild.id, message.author.id, time.time()))
                    rowdy.record_soon(rowdy.remember_name(
                        rowdy.client(), message.guild.id, message.author.id, message.author.display_name,
                    ))
                    notify.send(
                        "spam_lockout",
                        f"{message.author.display_name} was locked out for spamming @Idiot in {message.guild.name}",
                    )
                minutes_left = spam_lockout_minutes_left(message.author.id)
                try:
                    await message.reply(
                        f"stop spamming me. i'm ignoring you for {minutes_left} min",
                        mention_author=False,
                    )
                except discord.HTTPException:
                    pass
            return

        bucket = mention_bucket(message.author.id)
        if bucket[1] >= settings.get("mention_hourly_budget_usd"):
            if not bucket[2]:
                bucket[2] = True
                if message.guild:
                    notify.send(
                        "over_budget",
                        f"{message.author.display_name} used up their hourly budget in {message.guild.name}",
                    )
                minutes_left = max(1, int((3600 - time.time() % 3600) // 60))
                try:
                    await message.reply(
                        f"you've used up your hourly brain cells. try again in {minutes_left} min",
                        mention_author=False,
                    )
                except discord.HTTPException:
                    pass
            else:
                try:
                    await message.add_reaction("⏳")
                except discord.HTTPException:
                    pass
            return

    question = strip_mentions(message.content) or "say something"
    transcript, reply_target_line, reply_target = await build_context(message)
    images, had_animated_gif = await collect_images(reply_target, message)

    # All of these are no-ops unless actually triggered by the message
    # content, so ordinary questions don't pay for extra Discord/HTTP calls.
    extra_parts = []

    # GIFs sent via Discord's built-in GIF picker (Tenor/Klipy) or pasted
    # as a bare link arrive as an embed, not a file attachment, so they're
    # only caught here — combine with the attachment flag below so the
    # "these are GIF frames" note fires either way.
    embed_text, embed_images, embed_had_gif = await collect_embed_context(
        reply_target, message, max_images=MAX_IMAGES_PER_REQUEST - len(images)
    )
    had_animated_gif = had_animated_gif or embed_had_gif
    if embed_text:
        extra_parts.append(embed_text + "\n\n")
    images.extend(embed_images)

    if had_animated_gif:
        extra_parts.append(
            "The images below include several frames sampled in order "
            "across an animated GIF (not separate pictures) — read them as "
            "the GIF's motion/sequence, not as unrelated images.\n\n"
        )

    audio_text = await collect_audio_transcripts(reply_target, message)
    if audio_text:
        extra_parts.append(audio_text + "\n\n")

    profile_context = await get_profile_context(message, reply_target, question)
    if profile_context:
        extra_parts.append(profile_context + "\n\n")

    search_text = question + " " + (reply_target.content if reply_target else "")
    yt_match = YOUTUBE_RE.search(search_text)
    if yt_match:
        yt_url = yt_match.group(0)
        if not yt_url.lower().startswith("http"):
            yt_url = "https://" + yt_url
        yt_text, yt_thumb = await fetch_youtube_info(yt_url)
        if yt_text:
            extra_parts.append(yt_text + "\n\n")
        if yt_thumb and len(images) < MAX_IMAGES_PER_REQUEST:
            images.append(yt_thumb)
    else:
        url_match = URL_RE.search(search_text)
        if url_match:
            url = url_match.group(0).rstrip(").,>\"'")
            link_text = await fetch_link_summary(url)
            if link_text:
                extra_parts.append(f"Content fetched from {url}:\n{link_text}\n\n")

    extra_context = "".join(extra_parts)

    async with message.channel.typing():
        reply = await ask_claude(
            transcript, reply_target_line, question, images, extra_context,
            user_id=message.author.id, guild_id=guild_id,
        )

    try:
        await message.reply(reply, mention_author=False)
    except discord.HTTPException:
        # The message being replied to can vanish between being read and
        # being replied to -- most commonly now because moderation.py
        # deleted it out from under this slower path (Claude's roast call
        # takes a lot longer than a Gemini moderation check, so a message
        # that mentions the bot AND also gets auto-deleted loses this
        # race almost every time). Deliberately NOT falling back to a
        # plain send here: `reply` was built FROM the deleted message's
        # exact wording, so if it just got removed for something like a
        # slur, the roast reply itself could easily echo that same
        # content right back into the channel a few seconds later --
        # defeating the point of deleting it. Better to just drop this
        # one reply than risk re-posting what moderation just removed.
        log.info(
            "Couldn't reply to a message that's since disappeared (likely "
            "deleted by moderation) -- dropping this reply rather than "
            "risk re-posting removed content via a plain send."
        )
