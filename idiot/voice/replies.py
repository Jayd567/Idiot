"""Claude calls for spoken replies."""

import asyncio
import logging

import discord

from idiot.chat.context import strip_mentions
from idiot.claude import create_message
from idiot.spend import CapReached
from idiot.config import CLAUDE_MODEL, CONTEXT_MESSAGE_COUNT
from idiot.prompt import SYSTEM_PROMPT, current_time_note

log = logging.getLogger("claude-bot")


async def build_voice_channel_context(
    text_channel: discord.abc.Messageable, limit: int = CONTEXT_MESSAGE_COUNT
) -> str:
    """Grab the last `limit` messages from the call's associated text
    channel, so voice replies can react to what's actually been going on
    in chat instead of only the one line someone just said out loud.
    Best-effort: returns "" on any failure (missing permissions, a weird
    channel type, etc.) rather than blocking a voice reply over it."""
    try:
        history = [m async for m in text_channel.history(limit=limit)]
    except Exception:
        log.exception("Failed to fetch text channel history for voice context")
        return ""
    history.reverse()  # oldest first
    lines = [
        f"{m.author.display_name}: {strip_mentions(m.content) or '(no text)'}"
        for m in history
    ]
    return "\n".join(lines)


def build_voice_participants_line(voice_client: discord.VoiceClient) -> str:
    """One-line summary of who's actually in the call right now (besides
    Idiot himself), so a roast can reference the room size or call out
    who's present/absent if it's relevant ('only two of you in here and
    you still said that'). Best-effort: a bad/stale voice_client just
    means this comes back empty, never worth blocking a reply over."""
    try:
        channel = voice_client.channel
        others = [m for m in channel.members if not m.bot]
        if not others:
            return "Nobody else is currently in the call with you."
        names = ", ".join(m.display_name for m in others)
        return f"Currently in the call with you ({len(others)} besides you): {names}."
    except Exception:
        log.exception("Failed to build voice participants line")
        return ""


def _call_claude_voice(
    guild_id: int,
    user_display_name: str,
    said: str,
    channel_context: str = "",
    participants_line: str = "",
    conversation_history: list[tuple[str, str]] | None = None,
    was_interrupted: bool = False,
    speaker_awareness_note: str = "",
) -> str:
    """Blocking call: get Idiot's spoken comeback to something said out
    loud in a voice call. Reuses SYSTEM_PROMPT (same personality/rules,
    including no em dashes) plus a note that this reply gets spoken via
    TTS, so it should stay clean of markdown/emojis that don't read aloud."""
    if conversation_history:
        # Mid-conversation: he already said their name on the first reply,
        # repeating it to open literally every single follow-up line reads
        # robotic ("Taco, ... Taco, ... Taco, ...") instead of like a real
        # back-and-forth. Only bring the name back in if it actually fits
        # the line (calling them out specifically, a new insult, etc), not
        # as a reflexive opener.
        naming_instruction = (
            "You already addressed them by name earlier in this "
            "conversation (see the history below), so do NOT open this "
            "reply with their name again out of habit, that gets "
            "repetitive fast in a back-and-forth. Only say their name here "
            "if it actually fits naturally into this specific line."
        )
    else:
        naming_instruction = (
            "Since there's no username shown on screen like in text chat, "
            "open your reply by addressing them by name so whoever's "
            "listening knows who you're talking to, e.g. 'Wafflz, you are "
            "stupid...' or 'Taco, die.' Then continue straight into the "
            "roast/response, same tone as always."
        )
    interrupt_note = ""
    if was_interrupted:
        interrupt_note = (
            " One more thing: last time, they actually cut you off "
            "mid-sentence by talking over you before you finished. You can "
            "call that out or react to getting interrupted if it fits "
            "naturally (mock them for it, act annoyed, whatever), but "
            "don't force it in if the line works better without it."
        )
    voice_note = (
        "\n\nOne more thing: this reply is going to be spoken out loud by "
        "a text-to-speech voice in a Discord call, not shown as text. "
        "Never use markdown, emojis, or asterisks/stage directions, just "
        f"plain spoken sentences a voice could actually say. {naming_instruction} "
        "Keep it VERY short, one short sentence, maybe one short clause "
        "after it, that's it. There's a hard length limit on this reply "
        "and anything longer gets CUT OFF mid-sentence before it finishes "
        "playing, which sounds broken, so do not ramble or stack multiple "
        f"jokes, land one line and stop.{interrupt_note}"
    )
    context_block = (
        f"\n\nHere's the recent text chat in this call's channel for "
        f"context (oldest first, may or may not be relevant):\n"
        f"{channel_context}\n"
        if channel_context else ""
    )
    participants_block = f"\n\n{participants_line}" if participants_line else ""
    history_block = ""
    if conversation_history:
        turn_lines = []
        for prev_said, prev_reply in conversation_history:
            turn_lines.append(f"{user_display_name}: {prev_said}")
            turn_lines.append(f"Idiot (you): {prev_reply}")
        history_block = (
            f"\n\nYou're already in the middle of a live back-and-forth "
            f"with {user_display_name} in this call -- they kept talking "
            f"to you after your last reply instead of leaving, so this is "
            f"a follow-up, not a fresh interaction. Here's the exchange so "
            f"far (oldest first):\n"
            + "\n".join(turn_lines)
            + "\n\nJust keep the conversation going like a real "
            "back-and-forth, same tone as always."
        )
    prompt = (
        f'{user_display_name} just said, out loud in the call'
        f'{" as a follow-up" if conversation_history else ", after the wake phrase"}: '
        f'"{said}"'
        f'{context_block}'
        f'{participants_block}'
        f'{history_block}'
        f'{speaker_awareness_note}\n\nRoast it / respond in character.'
    )
    response = create_message(
        "voice",
        guild_id,
        model=CLAUDE_MODEL,
        max_tokens=70,
        temperature=0.9,
        system=SYSTEM_PROMPT + voice_note + current_time_note(),
        messages=[{"role": "user", "content": prompt}],
    )
    text = "".join(
        block.text for block in response.content if getattr(block, "type", None) == "text"
    ).strip()

    # Belt and suspenders: the prompt above asks for something short enough
    # to fit, but models don't always listen, and a reply that hits the
    # token cap mid-word/mid-clause sounds broken read aloud. If it got cut
    # off, back it up to the last complete sentence instead of playing a
    # half-finished one.
    if response.stop_reason == "max_tokens" and text:
        cut = max(text.rfind("."), text.rfind("!"), text.rfind("?"))
        if cut != -1:
            text = text[: cut + 1]
        log.info("Voice reply hit the length cap, trimmed to a full sentence: %r", text)

    return text


async def ask_claude_voice(
    guild_id: int,
    user_display_name: str,
    said: str,
    channel_context: str = "",
    participants_line: str = "",
    conversation_history: list[tuple[str, str]] | None = None,
    was_interrupted: bool = False,
    speaker_awareness_note: str = "",
) -> str | None:
    """Async wrapper for _call_claude_voice, run off the event loop."""
    try:
        return await asyncio.to_thread(
            _call_claude_voice,
            guild_id,
            user_display_name,
            said,
            channel_context,
            participants_line,
            conversation_history,
            was_interrupted,
            speaker_awareness_note,
        )
    except CapReached:
        return None
    except Exception:
        log.exception("Claude voice call failed")
        return None


def _trim_to_full_sentence(text: str, stop_reason: str | None) -> str:
    """Shared belt-and-suspenders trim: if a response got cut off at the
    token cap, back it up to the last complete sentence instead of
    returning something that ends mid-word/mid-clause -- used by every
    short unprompted voice line (join/leave/farewell), same as the main
    roast reply."""
    if stop_reason == "max_tokens" and text:
        cut = max(text.rfind("."), text.rfind("!"), text.rfind("?"))
        if cut != -1:
            text = text[: cut + 1]
    return text


def _call_claude_voice_event(
    guild_id: int, event_description: str, member_display_name: str, participants_line: str
) -> str:
    """Blocking call: a short unprompted reaction to something happening
    in the call he's in -- someone joining/leaving, muting/deafening
    themselves, etc. Nobody asked him anything here -- this is what makes
    him feel like he's actually paying attention to the call instead of
    only ever speaking when spoken to. `event_description` is a plain
    phrase completing "{name} just ___", e.g. "joined the call" or "muted
    themselves"."""
    voice_note = (
        "\n\nOne more thing: this reply is going to be spoken out loud by "
        "a text-to-speech voice in a Discord call, not shown as text. "
        "Never use markdown, emojis, or asterisks/stage directions, just "
        "plain spoken sentences a voice could actually say. Nobody asked "
        "you anything here, you're just noticing and reacting out loud, "
        "unprompted, to something that just happened in the call. Since "
        "there's no username shown on screen, open by naming them "
        "directly. Keep it VERY short, one sentence, maybe a short clause "
        "after it, that's it."
    )
    participants_block = f"\n\n{participants_line}" if participants_line else ""
    prompt = (
        f"{member_display_name} just {event_description}. Nobody said "
        f"anything to you, react to it out loud, in character."
        f"{participants_block}"
    )
    response = create_message(
        "voice",
        guild_id,
        model=CLAUDE_MODEL,
        max_tokens=60,
        temperature=0.9,
        system=SYSTEM_PROMPT + voice_note + current_time_note(),
        messages=[{"role": "user", "content": prompt}],
    )
    text = "".join(
        block.text for block in response.content if getattr(block, "type", None) == "text"
    ).strip()
    return _trim_to_full_sentence(text, response.stop_reason)


async def ask_claude_voice_event(
    guild_id: int, event_description: str, member_display_name: str, participants_line: str
) -> str | None:
    """Async wrapper for _call_claude_voice_event, run off the event loop."""
    try:
        return await asyncio.to_thread(
            _call_claude_voice_event, guild_id, event_description, member_display_name, participants_line
        )
    except CapReached:
        return None
    except Exception:
        log.exception("Claude voice event call failed")
        return None


def _call_claude_voice_farewell(guild_id: int, participants_line: str) -> str:
    """Blocking call: a short in-character exit line for when Idiot
    himself is about to leave a call, so leaving is an actual moment
    instead of him just silently vanishing mid-conversation."""
    voice_note = (
        "\n\nOne more thing: this reply is going to be spoken out loud by "
        "a text-to-speech voice in a Discord call, not shown as text. "
        "Never use markdown, emojis, or asterisks/stage directions, just "
        "plain spoken sentences a voice could actually say. You're about "
        "to leave this call. Say a short exit line in character, more "
        "like a parting shot or a mic drop than a generic goodbye. Keep "
        "it VERY short, one sentence, maybe a short clause after it, "
        "that's it."
    )
    participants_block = f"\n\n{participants_line}" if participants_line else ""
    prompt = f"You're about to leave this voice call.{participants_block}\n\nSay your exit line."
    response = create_message(
        "voice",
        guild_id,
        model=CLAUDE_MODEL,
        max_tokens=60,
        temperature=0.9,
        system=SYSTEM_PROMPT + voice_note + current_time_note(),
        messages=[{"role": "user", "content": prompt}],
    )
    text = "".join(
        block.text for block in response.content if getattr(block, "type", None) == "text"
    ).strip()
    return _trim_to_full_sentence(text, response.stop_reason)


async def ask_claude_voice_farewell(guild_id: int, participants_line: str) -> str | None:
    """Async wrapper for _call_claude_voice_farewell, run off the event loop."""
    try:
        return await asyncio.to_thread(_call_claude_voice_farewell, guild_id, participants_line)
    except CapReached:
        return None
    except Exception:
        log.exception("Claude voice farewell call failed")
        return None


def _call_claude_voice_text_spillover(
    guild_id: int, author_display_name: str, message_text: str, participants_line: str
) -> str:
    """Blocking call: a short unprompted OUT LOUD reaction, spoken into a
    call he's currently in, to a message someone posted in that call's
    text channel -- not spoken to him, just posted while he happens to be
    listening. This is what makes the call and the text channel feel like
    one shared space he's paying attention to, instead of two separate
    things."""
    voice_note = (
        "\n\nOne more thing: this reply is going to be spoken out loud by "
        "a text-to-speech voice in a Discord call, not shown as text. "
        "Never use markdown, emojis, or asterisks/stage directions, just "
        "plain spoken sentences a voice could actually say. Nobody said "
        "this to you and nobody's talking to you out loud right now -- "
        "you're in a voice call, and this is just a message someone typed "
        "in that call's text channel, which you happen to be keeping an "
        "eye on. React to it out loud, unprompted, like you're the kind "
        "of person in a call who comments on stuff happening in the group "
        "chat. Since there's no username shown on screen, open by naming "
        "them directly. Keep it VERY short, one sentence, maybe a short "
        "clause after it, that's it."
    )
    participants_block = f"\n\n{participants_line}" if participants_line else ""
    prompt = (
        f'{author_display_name} just posted this in the text channel: '
        f'"{message_text}". Nobody said anything to you out loud, react '
        f'to it out loud anyway, in character.'
        f'{participants_block}'
    )
    response = create_message(
        "voice",
        guild_id,
        model=CLAUDE_MODEL,
        max_tokens=60,
        temperature=0.9,
        system=SYSTEM_PROMPT + voice_note + current_time_note(),
        messages=[{"role": "user", "content": prompt}],
    )
    text = "".join(
        block.text for block in response.content if getattr(block, "type", None) == "text"
    ).strip()
    return _trim_to_full_sentence(text, response.stop_reason)


async def ask_claude_voice_text_spillover(
    guild_id: int, author_display_name: str, message_text: str, participants_line: str
) -> str | None:
    """Async wrapper for _call_claude_voice_text_spillover, run off the event loop."""
    try:
        return await asyncio.to_thread(
            _call_claude_voice_text_spillover, guild_id, author_display_name, message_text, participants_line
        )
    except CapReached:
        return None
    except Exception:
        log.exception("Claude voice text-spillover call failed")
        return None
