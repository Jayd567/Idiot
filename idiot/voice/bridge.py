"""Connects idiot-voice's live calls to the bot over Redis.

    Discord <-> idiot-voice (Node.js) <-Redis-> this module <-> Claude, Parakeet, TTS

idiot-voice holds the actual voice connection, because regular voice channels
need DAVE encryption and discord.py can't do that. It sends us raw audio per
speaker and plays back whatever we send.

Wire format (must match idiot-voice/src/protocol.ts):
    [4-byte little-endian header length][JSON header][binary payload]

Channels:
    voice:{guildId}:in       mic audio, from Node
    voice:{guildId}:events   joins, leaves and mutes, from Node
    voice:{guildId}:out      spoken replies, to Node
    voice:{guildId}:control  control messages, to Node
"""

import asyncio
import json
import logging
import struct
import subprocess

import discord

from idiot.config import VOICE_CHANNELS, VOICE_SAMPLE_RATE, VOICE_SAMPLE_WIDTH
from idiot.voice.session import VoiceSession

try:
    import redis.asyncio as aioredis
except ImportError:
    aioredis = None  # checked in start()

log = logging.getLogger("claude-bot")

REDIS_URL = "redis://localhost:6379"


def _encode_frame(header: dict, payload: bytes = b"") -> bytes:
    header_bytes = json.dumps(header).encode("utf-8")
    return struct.pack("<I", len(header_bytes)) + header_bytes + payload


def _decode_frame(data: bytes) -> tuple[dict, bytes]:
    (header_len,) = struct.unpack_from("<I", data, 0)
    header = json.loads(data[4 : 4 + header_len].decode("utf-8"))
    payload = data[4 + header_len :]
    return header, payload


async def request_leave(redis_client, guild_id: int) -> None:
    frame = _encode_frame({"type": "leave", "guildId": str(guild_id)})
    await redis_client.publish(f"voice:{guild_id}:control", frame)


def _mp3_to_pcm(mp3_bytes: bytes) -> bytes | None:
    """Decode mp3 (what Edge TTS gives us) to raw PCM matching what the
    Node side expects to just hand straight to @discordjs/voice: 16-bit
    signed little-endian, 48kHz, stereo. Shells out to ffmpeg (already a
    required dependency for the existing /joincall's FFmpegPCMAudio), so
    no new binary dependency."""
    try:
        proc = subprocess.run(
            [
                "ffmpeg", "-loglevel", "error", "-i", "pipe:0",
                "-f", "s16le", "-ar", str(VOICE_SAMPLE_RATE),
                "-ac", str(VOICE_CHANNELS), "pipe:1",
            ],
            input=mp3_bytes,
            capture_output=True,
            check=True,
        )
        return proc.stdout or None
    except Exception:
        log.exception("ffmpeg mp3->PCM conversion failed (redis voice worker)")
        return None


class _FakeVoiceClient:
    """Just enough of discord.VoiceClient's surface for VoiceSession's
    non-playback code (member/channel lookups, is_connected()) to work
    without an actual discord.py voice connection -- the real connection
    lives in the Node process now. `channel` is the real discord.py
    VoiceChannel object (fetched from the gateway cache), so
    channel.members / channel.guild / guild.get_member all work exactly
    like they do for the existing /joincall."""

    def __init__(self, channel: discord.VoiceChannel):
        self.channel = channel
        self.guild = channel.guild
        self._connected = True

    def is_connected(self) -> bool:
        return self._connected

    def is_playing(self) -> bool:
        return False  # playback happens on the Node side, not here

    def stop(self) -> None:
        pass


class RedisVoiceSession(VoiceSession):
    """VoiceSession subclass that plays audio out over Redis (to the Node
    process) instead of a real discord.py voice connection. Barge-in is
    NOT reimplemented here -- it's already disabled in the base bot per
    the "if it doesn't work well it'll go" call made earlier, and there's
    no cheap way to watch for it without a playback-progress signal
    round-tripping from Node, which isn't worth building for a feature
    that's off anyway."""

    def __init__(self, channel: discord.VoiceChannel, text_channel, redis_client):
        super().__init__(_FakeVoiceClient(channel), text_channel)
        self._redis = redis_client
        self._guild_id = channel.guild.id

    async def _speak(self, mp3_bytes: bytes, target_user_id: int | None = None) -> bool:
        pcm = await asyncio.to_thread(_mp3_to_pcm, mp3_bytes)
        if not pcm:
            return False
        header = {
            "type": "audio_out",
            "guildId": str(self._guild_id),
            "format": "pcm_s16le",
            "sampleRate": VOICE_SAMPLE_RATE,
            "channels": VOICE_CHANNELS,
        }
        await self._redis.publish(f"voice:{self._guild_id}:out", _encode_frame(header, pcm))
        # No playback-finished signal comes back from Node in this first
        # version, so approximate "done speaking" by sleeping for the
        # audio's actual duration -- close enough to correctly time when
        # the post-reply conversation-follow-up window opens (see
        # CONVERSATION_FOLLOWUP_SECONDS usage in the base class).
        bytes_per_second = VOICE_SAMPLE_RATE * VOICE_CHANNELS * VOICE_SAMPLE_WIDTH
        await asyncio.sleep(len(pcm) / bytes_per_second)
        return False  # never "interrupted" -- barge-in path is unreachable here


# guild_id (int) -> RedisVoiceSession, separate from session.py's
# voice_sessions dict (Stage-channel /joincall) so the two never collide.
redis_voice_sessions: dict[int, RedisVoiceSession] = {}


class _FakeUser:
    """Fallback stand-in for feed()/display-name lookups when the real
    discord.py member cache misses (e.g. briefly right as someone joins).
    Mirrors just the attributes VoiceSession.feed()/_finish_capture read."""

    def __init__(self, user_id: int, display_name: str):
        self.id = user_id
        self.display_name = display_name
        self.bot = False


async def _handle_events(client: discord.Client, redis_client) -> None:
    """Listens on every currently-relevant guild's :events channel for
    bot_joined (create a session) and bot_left (tear one down). A single
    psubscribe across all guilds, rather than one subscription per guild,
    since sessions come and go and pattern-subscribing once is simpler
    than managing per-guild subscribe/unsubscribe lifecycles."""
    async with redis_client.pubsub() as pubsub:
        await _listen_events(client, redis_client, pubsub)


async def _listen_events(client: discord.Client, redis_client, pubsub) -> None:
    await pubsub.psubscribe("voice:*:events")
    log.info("[redis-voice] Listening for voice events on voice:*:events")
    async for message in pubsub.listen():
        if message["type"] != "pmessage":
            continue
        try:
            header, _payload = _decode_frame(message["data"])
        except Exception:
            log.exception("[redis-voice] Failed to decode an events-channel frame")
            continue

        event_type = header.get("type")
        guild_id = int(header["guildId"])

        if event_type == "bot_joined":
            channel = client.get_channel(int(header["channelId"]))
            if channel is None:
                log.warning("[redis-voice] bot_joined for unknown channel %s", header["channelId"])
                continue
            text_channel = channel.guild.system_channel or channel
            session = RedisVoiceSession(channel, text_channel, redis_client)
            redis_voice_sessions[guild_id] = session
            session.start()
            log.info("[redis-voice] Session started for guild %s (channel %s)", guild_id, channel.name)

        elif event_type == "bot_left":
            session = redis_voice_sessions.pop(guild_id, None)
            if session is not None:
                session.stop()
                log.info("[redis-voice] Session stopped for guild %s", guild_id)

        elif event_type in ("user_joined", "user_left", "mute_changed", "deaf_changed"):
            session = redis_voice_sessions.get(guild_id)
            if session is None:
                continue
            description = {
                "user_joined": "joined the call",
                "user_left": "left the call",
                "mute_changed": "muted themselves" if header.get("muted") else "unmuted themselves",
                "deaf_changed": "deafened themselves" if header.get("deafened") else "undeafened themselves",
            }[event_type]
            asyncio.create_task(
                session.maybe_comment_on_voice_event(description, header.get("displayName", "someone"))
            )


async def _handle_audio_in(redis_client) -> None:
    """Listens on every guild's :in channel and feeds decoded PCM straight
    into that guild's RedisVoiceSession -- the same feed() the existing
    WakeWordSink calls for the Stage-channel path, unchanged."""
    async with redis_client.pubsub() as pubsub:
        await _listen_audio_in(redis_client, pubsub)


async def _listen_audio_in(redis_client, pubsub) -> None:
    await pubsub.psubscribe("voice:*:in")
    log.info("[redis-voice] Listening for mic audio on voice:*:in")
    async for message in pubsub.listen():
        if message["type"] != "pmessage":
            continue
        try:
            header, pcm = _decode_frame(message["data"])
        except Exception:
            log.exception("[redis-voice] Failed to decode an audio-in frame")
            continue

        guild_id = int(header["guildId"])
        session = redis_voice_sessions.get(guild_id)
        if session is None:
            continue  # audio arriving before/after a session is tracked -- drop it

        user_id = int(header["userId"])
        member = session.voice_client.guild.get_member(user_id)
        user = member if member is not None else _FakeUser(user_id, header.get("displayName", "someone"))
        session.feed(user, pcm)


async def start(client: discord.Client) -> None:
    """Runs the bridge forever, reconnecting whenever Redis goes away."""
    if aioredis is None:
        log.warning(
            "[redis-voice] 'redis' package not installed -- voice calls "
            "disabled (pip install redis to enable them)."
        )
        return

    redis_client = aioredis.from_url(REDIS_URL)
    max_retry_delay_seconds = 30

    # Outer loop: if Redis drops mid-run (e.g. WSL idles out and kills
    # redis-server), tear the listeners down, wait for Redis to come back,
    # and start them again -- instead of the task dying with an unretrieved
    # ConnectionError and the bridge staying dead until a restart.
    while True:
        retry_delay_seconds = 3
        warned_once = False
        while True:
            try:
                await redis_client.ping()
                break
            except Exception:
                if not warned_once:
                    log.warning(
                        "[redis-voice] Couldn't reach Redis at %s, so voice calls won't work yet. Retrying...",
                        REDIS_URL,
                    )
                    warned_once = True
                await asyncio.sleep(retry_delay_seconds)
                retry_delay_seconds = min(retry_delay_seconds * 2, max_retry_delay_seconds)

        log.info("[redis-voice] Connected to Redis at %s, starting listeners", REDIS_URL)
        tasks = [
            asyncio.create_task(_handle_events(client, redis_client)),
            asyncio.create_task(_handle_audio_in(redis_client)),
        ]
        try:
            done, _pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
            for task in done:
                exc = task.exception()
                if exc is not None:
                    log.warning("[redis-voice] Listener stopped (%s: %s) -- reconnecting", type(exc).__name__, exc)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.sleep(3)
