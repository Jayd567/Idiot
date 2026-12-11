"""Reacts to people joining, leaving, muting or deafening in a call."""

import asyncio

import discord

from idiot.voice.session import voice_sessions


async def on_voice_state_update(
    member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
) -> None:
    """Fires on every voice-state change in every guild -- joins, leaves,
    mutes, server-deafens, all of it. Only cares about someone actually
    entering or leaving the specific channel Idiot is currently in, and
    ignores bots (including himself) entirely."""
    if member.bot:
        return

    session = voice_sessions.get(member.guild.id)
    if session is None or session.voice_client is None:
        return

    call_channel = session.voice_client.channel
    was_in_call = before.channel is not None and before.channel.id == call_channel.id
    now_in_call = after.channel is not None and after.channel.id == call_channel.id

    if now_in_call and not was_in_call:
        asyncio.create_task(
            session.maybe_comment_on_voice_event("joined the call", member.display_name)
        )
        return
    if was_in_call and not now_in_call:
        asyncio.create_task(
            session.maybe_comment_on_voice_event("left the call", member.display_name)
        )
        return

    # Not a join/leave -- if they're already in the call, check for a
    # mute/deafen toggle (self-applied, e.g. they hit their own mute
    # button, not a server mod muting someone). Not something you'd expect
    # him to notice if he wasn't already paying attention to that person.
    if now_in_call:
        if before.self_mute != after.self_mute:
            event_description = "muted themselves" if after.self_mute else "unmuted themselves"
            asyncio.create_task(
                session.maybe_comment_on_voice_event(event_description, member.display_name)
            )
        elif before.self_deaf != after.self_deaf:
            event_description = "deafened themselves" if after.self_deaf else "undeafened themselves"
            asyncio.create_task(
                session.maybe_comment_on_voice_event(event_description, member.display_name)
            )
