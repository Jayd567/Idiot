"""Stage-channel voice. Dormant: nothing imports this module.

The live /joincall and /leavecall belong to idiot-voice, which can't join
Stage channels. This discord.py version can, so it's kept for reference. To
revive it, register joincall/leavecall under names idiot-voice doesn't use."""

import logging
from typing import Union

import discord
from discord.ext import voice_recv
from discord.ext.voice_recv import opus as _voice_recv_opus

from idiot.voice.replies import ask_claude_voice_farewell, build_voice_participants_line
from idiot.voice.session import VoiceSession, voice_sessions
from idiot.voice.speech import synthesize_speech

log = logging.getLogger("claude-bot")

# --- Workaround for a discord-ext-voice-recv robustness bug -----------------
# PacketDecoder.pop_data() raises straight out of the library's own
# PacketRouter.run() the moment ONE Opus packet fails to decode (a dropped
# or reordered UDP packet, which happens routinely over real voice — this
# isn't specific to anything wrong on our end). PacketRouter.run()'s finally
# block unconditionally calls voice_client.stop_listening() whenever
# _do_run() raises at all, so a single bad packet permanently ends audio
# delivery for the whole call, even though the voice connection itself
# stays up. That makes the library unusable as shipped for a long-lived
# listening session. Patched here (rather than editing the installed
# package) at the actual failure point: catch the decode error inside
# pop_data() itself and return None (which PacketRouter._do_run() already
# treats as "nothing to deliver this cycle" and just moves on), and reset
# this speaker's decoder since Opus decoding is stateful (each frame
# predicts from the last) — once one frame desyncs it, further frames can
# keep failing until the decoder is replaced.
_original_pop_data = _voice_recv_opus.PacketDecoder.pop_data


def _resilient_pop_data(self, *, timeout=0):
    try:
        return _original_pop_data(self, timeout=timeout)
    except discord.opus.OpusError:
        log.info(
            "Skipped a voice packet that failed to decode (corrupted "
            "stream) — resetting this speaker's decoder and continuing."
        )
        self._decoder = None if self.sink.wants_opus() else discord.opus.Decoder()
        return None
    except Exception:
        log.exception("Unexpected error decoding a voice packet, skipping it")
        return None


class WakeWordSink(voice_recv.AudioSink):
    """Receives decoded PCM for every speaker in the call and hands each
    chunk off to that speaker's rolling buffer on the VoiceSession. Doesn't
    do any wake-word/silence logic itself, just plumbing — the actual
    detection happens in VoiceSession.watch_loop() so it isn't blocking
    whatever thread Discord calls write() from."""

    def __init__(self, session: "VoiceSession"):
        super().__init__()
        self.session = session

    def wants_opus(self) -> bool:
        return False  # we want decoded PCM, not raw Opus frames

    def write(self, user, data) -> None:
        if user is None or user.bot:
            return
        try:
            pcm = data.pcm
        except Exception:
            log.exception("Voice sink got a data object with no .pcm (got %r)", type(data))
            return
        if pcm is None:
            return
        self.session.feed(user, pcm)

    def cleanup(self) -> None:
        pass


async def joincall(
    interaction: discord.Interaction,
    channel: Union[discord.VoiceChannel, discord.StageChannel],
):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True)

    existing = voice_sessions.get(interaction.guild.id)
    if existing is not None:
        existing.stop()
        try:
            await existing.voice_client.disconnect(force=True)
        except Exception:
            pass
        del voice_sessions[interaction.guild.id]

    try:
        voice_client = await channel.connect(cls=voice_recv.VoiceRecvClient)
        if isinstance(channel, discord.StageChannel):
            # Bots join stages as audience by default and can't be heard/
            # can't hear speaking state changes properly until they're
            # promoted to speaker -- request/become a speaker immediately.
            try:
                await interaction.guild.me.edit(suppress=False)
            except Exception:
                log.exception("Couldn't un-suppress in stage channel (may need Manage Channels)")
    except Exception:
        log.exception("Failed to join voice channel")
        await interaction.followup.send("Couldn't join that channel.", ephemeral=True)
        return

    session = VoiceSession(voice_client, interaction.channel)
    try:
        voice_client.listen(WakeWordSink(session))
    except Exception:
        log.exception("Failed to attach voice sink")
        await interaction.followup.send("Joined, but couldn't start listening.", ephemeral=True)
        return
    session.start()
    voice_sessions[interaction.guild.id] = session
    log.info("Joined %s and attached wake-word sink", channel.name)

    await interaction.followup.send(
        f"Joined {channel.mention}. Say \"hey idiot\" and then whatever you want roasted.",
        ephemeral=True,
    )


async def leavecall(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("This only works in a server.", ephemeral=True)
        return

    session = voice_sessions.pop(interaction.guild.id, None)
    if session is None:
        await interaction.response.send_message("I'm not in a call.", ephemeral=True)
        return

    # Saying a farewell line (Claude + TTS + playback) can easily take
    # longer than Discord's 3-second interaction window, which would show
    # the user "This application did not respond" even though everything
    # actually worked -- defer immediately so that can't happen.
    await interaction.response.defer(ephemeral=True)

    session.stop()

    # Give him an actual exit instead of just silently vanishing -- best
    # effort, so a farewell-line failure never gets him stuck in the call.
    try:
        if session.voice_client.is_connected():
            participants_line = build_voice_participants_line(session.voice_client)
            line = await ask_claude_voice_farewell(session.guild_id, participants_line)
            log.info("Voice farewell line: %r", line)
            if line:
                audio = await synthesize_speech(line)
                if audio:
                    await session._speak(audio)
                try:
                    await session.text_channel.send(f"🎙️ **Idiot** (leaving): {line}")
                except discord.HTTPException:
                    pass
    except Exception:
        log.exception("Failed to say a farewell line before leaving the call")

    try:
        await session.voice_client.disconnect(force=True)
    except Exception:
        pass

    await interaction.followup.send("Left the call.", ephemeral=True)


_voice_recv_opus.PacketDecoder.pop_data = _resilient_pop_data
