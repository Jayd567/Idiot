"""A live call: buffers each speaker's audio, waits for the wake phrase, answers."""

import asyncio
import io
import logging
import random
import time

import discord

from idiot import settings
from idiot.chat.context import strip_mentions
from idiot.client import client
from idiot.config import (
    BARGE_IN_CHECK_INTERVAL_SECONDS,
    BARGE_IN_GRACE_SECONDS,
    BARGE_IN_RMS,
    BARGE_IN_STREAK_CHECKS,
    CONVERSATION_HISTORY_TURNS,
    TEXT_SPILLOVER_COOLDOWN_SECONDS,
    VOICE_CHANNELS,
    VOICE_EVENT_COMMENT_COOLDOWN_SECONDS,
    VOICE_MAX_COMMAND_SECONDS,
    VOICE_MIN_RMS,
    VOICE_SAMPLE_RATE,
    VOICE_SAMPLE_WIDTH,
    VOICE_SILENCE_GAP_SECONDS,
    WAKE_CHECK_INTERVAL_SECONDS,
    WAKE_WINDOW_SECONDS,
)
from idiot.voice.replies import (
    ask_claude_voice,
    ask_claude_voice_event,
    ask_claude_voice_text_spillover,
    build_voice_channel_context,
    build_voice_participants_line,
)
from idiot.voice.speech import synthesize_speech
from idiot.voice.transcription import pcm_rms, transcribe_pcm
from idiot.voice.wake import (
    addressed_to_someone_else,
    build_speaker_awareness_note,
    matches_wake_phrase,
)

log = logging.getLogger("claude-bot")

# Guild id -> session, for Stage calls only (see stage.py), so normally empty.
# Live /joincall sessions are in bridge.py's redis_voice_sessions.
voice_sessions: dict[int, "VoiceSession"] = {}


class _SpeakerState:
    """Per-speaker rolling state inside a VoiceSession: a small ring of
    recent PCM (for wake-word checking) and, once woken, the buffer of
    their actual command speech plus silence tracking."""

    def __init__(self):
        self.rolling = bytearray()
        self.capturing = False
        self.command_buf = bytearray()
        self.last_voice_at = 0.0
        self.woke_at = 0.0
        self.last_checked_at = 0.0
        self.bytes_received = 0
        self.last_feed_log_at = 0.0
        # Multi-turn: while now < conversation_until, this speaker can keep
        # talking without repeating the wake phrase, and conversation_history
        # holds the (said, reply) turns so far in this exchange.
        self.conversation_until = 0.0
        self.conversation_history: list[tuple[str, str]] = []
        # True while the capture in progress was started via the follow-up
        # window (no fresh wake phrase), so _finish_capture knows to check
        # whether it actually opens by addressing someone else instead.
        self.capture_is_followup = False
        # Last display name we successfully resolved for this speaker.
        # guild.get_member() can briefly miss (e.g. they're mid-leave from
        # the channel by the time a follow-up finishes processing), and
        # falling back to a generic "someone" mid-conversation reads as a
        # random stranger cutting in. Reuse the last known name instead.
        self.last_display_name: str | None = None
        # RMS of the single most recent PCM chunk fed in (not the rolling
        # window average) -- barge-in watches this so it reacts to someone
        # starting to talk right now, not a smoothed-out average.
        self.last_chunk_rms = 0.0
        # True if their last reply got cut short because they talked over
        # him -- consumed (and cleared) the next time a reply is generated
        # for them, so it can react to having been interrupted.
        self.was_interrupted = False


class VoiceSession:
    """One active /joincall session for a guild: owns the voice connection,
    tracks every speaker's audio, and runs the background loop that listens
    for "hey idiot" and, once heard, captures + answers whatever follows."""

    def __init__(self, voice_client, text_channel: discord.abc.Messageable):
        self.voice_client = voice_client
        self.text_channel = text_channel
        self.speakers: dict[int, _SpeakerState] = {}
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._busy = False  # true while handling one command, to avoid overlap
        self.bytes_per_second = VOICE_SAMPLE_RATE * VOICE_CHANNELS * VOICE_SAMPLE_WIDTH
        self._last_event_comment_at = 0.0  # monotonic time of the last join/leave comment
        self._last_text_spillover_at = 0.0  # monotonic time of the last text-spillover comment
        # (user_id, display_name) for the last few people who actually got
        # a reply out of him, oldest first -- lets a reply notice patterns
        # like the same person going back-to-back or several different
        # people tag-teaming him one after another. Capped in _finish_capture.
        self.recent_speakers: list[tuple[int, str]] = []

    def feed(self, user: discord.User, pcm: bytes) -> None:
        state = self.speakers.setdefault(user.id, _SpeakerState())
        state.rolling.extend(pcm)
        state.bytes_received += len(pcm)
        chunk_rms = pcm_rms(pcm)
        # Tracked every call (not just the throttled log below) -- barge-in
        # watches this to react to someone starting to talk right now.
        state.last_chunk_rms = chunk_rms
        # Once-every-few-seconds proof-of-life log so we can tell whether
        # audio is actually arriving for this speaker at all, without
        # spamming a line per packet (packets arrive ~50/sec).
        now = time.monotonic()
        if now - state.last_feed_log_at >= 5.0:
            state.last_feed_log_at = now
            log.info(
                "Receiving audio from %s: %d bytes total, last chunk rms=%.0f",
                user.display_name, state.bytes_received, chunk_rms,
            )

        # Cap the rolling wake-word window so memory doesn't grow forever.
        max_rolling_bytes = int(self.bytes_per_second * WAKE_WINDOW_SECONDS)
        if len(state.rolling) > max_rolling_bytes:
            del state.rolling[: len(state.rolling) - max_rolling_bytes]

        if state.capturing:
            state.command_buf.extend(pcm)
            if chunk_rms >= VOICE_MIN_RMS:
                state.last_voice_at = time.monotonic()

    @property
    def guild_id(self) -> int:
        return self.voice_client.channel.guild.id

    def _setting(self, name: str):
        return settings.guild_get(self.guild_id, name)

    def _tts_voice(self) -> str:
        return self._setting("tts_voice")

    def start(self):
        self._task = asyncio.create_task(self.watch_loop())
        log.info("Voice watch loop started")

    def stop(self):
        if self._task:
            self._task.cancel()

    async def watch_loop(self):
        try:
            while True:
                await asyncio.sleep(WAKE_CHECK_INTERVAL_SECONDS)

                # Discord can kill the voice connection out from under us
                # (handshake terminated, kicked, channel deleted, etc.)
                # without us ever calling stop() ourselves. If we don't
                # notice, this loop just keeps re-checking whatever audio
                # is frozen in state.rolling forever, since feed() is no
                # longer being called to refresh it -- logged as the same
                # stale "Wake-word check" line repeating indefinitely.
                # Bail out and clean ourselves up as soon as we notice.
                if not self.voice_client.is_connected():
                    log.info("Voice client disconnected, stopping watch loop")
                    guild = getattr(self.voice_client, "guild", None)
                    if guild is not None and voice_sessions.get(guild.id) is self:
                        del voice_sessions[guild.id]
                    # He can't speak here (the connection's already gone by
                    # the time we notice), but at least leave a record he's
                    # actually gone rather than just vanishing with nothing
                    # to show for it -- this is the "got disconnected out
                    # from under him" path, not a normal /leavecall.
                    try:
                        await self.text_channel.send(
                            "🎙️ *(lost the voice connection, Idiot left the call)*"
                        )
                    except discord.HTTPException:
                        pass
                    return

                if self._busy:
                    continue
                now = time.monotonic()
                for user_id, state in list(self.speakers.items()):
                    if state.capturing:
                        silence_for = now - state.last_voice_at
                        too_long = (
                            len(state.command_buf) / self.bytes_per_second
                            >= VOICE_MAX_COMMAND_SECONDS
                        )
                        if silence_for >= VOICE_SILENCE_GAP_SECONDS or too_long:
                            log.info(
                                "Finishing capture for user %s (%.1fs of audio, silence_for=%.1fs)",
                                user_id, len(state.command_buf) / self.bytes_per_second, silence_for,
                            )
                            await self._finish_capture(user_id, state)
                        continue

                    # Multi-turn: this speaker already has a live conversation
                    # window open from a reply Idiot just gave them, so they
                    # can keep talking without saying "hey idiot" again --
                    # just watch for them speaking, no wake-phrase check needed.
                    if now < state.conversation_until:
                        if now - state.last_checked_at < WAKE_CHECK_INTERVAL_SECONDS:
                            continue
                        state.last_checked_at = now
                        rms = pcm_rms(bytes(state.rolling)) if state.rolling else 0.0
                        if not state.rolling or rms < VOICE_MIN_RMS:
                            continue
                        log.info(
                            "Follow-up speech detected for user %s (conversation window open), "
                            "starting capture", user_id,
                        )
                        state.capturing = True
                        state.capture_is_followup = True
                        state.command_buf = bytearray(state.rolling)
                        state.last_voice_at = now
                        state.woke_at = now
                        state.rolling = bytearray()
                        continue

                    if state.conversation_history and now >= state.conversation_until:
                        # Window lapsed with no follow-up -- conversation's over.
                        state.conversation_history = []

                    if now - state.last_checked_at < WAKE_CHECK_INTERVAL_SECONDS:
                        continue
                    state.last_checked_at = now
                    rms = pcm_rms(bytes(state.rolling)) if state.rolling else 0.0
                    if not state.rolling or rms < VOICE_MIN_RMS:
                        continue

                    snippet = bytes(state.rolling)
                    text = await asyncio.to_thread(transcribe_pcm, snippet)
                    log.info(
                        "Wake-word check for user %s (rms=%.0f): heard %r",
                        user_id, rms, text,
                    )
                    if text and matches_wake_phrase(text):
                        log.info("Wake phrase detected for user %s, starting capture", user_id)
                        state.capturing = True
                        state.capture_is_followup = False
                        # Fresh wake-up, not a follow-up -- don't drag an old
                        # conversation's history into an unrelated interaction.
                        state.conversation_history = []
                        state.conversation_until = 0.0
                        # People usually say the wake phrase and their actual
                        # question in one breath, so the question is often
                        # already sitting in this same rolling window by the
                        # time we confirm the wake phrase. Carry that
                        # audio into command_buf instead of discarding it --
                        # otherwise capture starts from silence and misses
                        # the question entirely (transcribing "hey idiot,
                        # what's up" and then wiping the buffer meant nothing
                        # was left to capture).
                        state.command_buf = bytearray(state.rolling)
                        state.last_voice_at = now
                        state.woke_at = now
                        state.rolling = bytearray()
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("Voice watch loop crashed")

    async def _finish_capture(self, user_id: int, state: "_SpeakerState"):
        state.capturing = False
        pcm = bytes(state.command_buf)
        state.command_buf = bytearray()
        if not self._setting("voice_replies_enabled"):
            return
        if len(pcm) / self.bytes_per_second < 0.3:
            log.info("Capture for user %s was basically silence, skipping", user_id)
            return  # basically nothing said after the wake phrase

        self._busy = True
        try:
            member = self.voice_client.channel.guild.get_member(user_id)
            if member:
                display_name = member.display_name
                state.last_display_name = display_name
            else:
                # Lookup miss -- most likely they're mid-leaving the channel
                # by the time this finished processing. Reuse whatever name
                # we last resolved for them rather than falling back to a
                # generic "someone" mid-conversation.
                display_name = state.last_display_name or "someone"

            said = await asyncio.to_thread(transcribe_pcm, pcm)
            log.info("Transcribed command from %s: %r", display_name, said)
            if not said:
                log.info("Nothing transcribed from %s's command audio, skipping", display_name)
                return

            other_names = self._other_participant_names(exclude_user_id=user_id)
            if state.capture_is_followup and addressed_to_someone_else(said, other_names):
                # They kept talking during the conversation window, but not
                # to him -- e.g. "hey taco, what's good" right after he
                # replied to them. Don't butt in, and close the window so
                # a real reply to him later starts clean rather than
                # dragging this unrelated line in as "history".
                log.info(
                    "Follow-up from %s looks addressed to someone else (%r), "
                    "not replying and closing the conversation window",
                    display_name, said,
                )
                state.conversation_history = []
                state.conversation_until = 0.0
                return

            # Consumed here -- whatever happens with this reply, it should
            # only reflect being cut off once, not every turn afterward.
            was_interrupted = state.was_interrupted
            state.was_interrupted = False

            # Built from who talked to him BEFORE this turn -- who's
            # actually been doing the talking lately (same person on a
            # streak, or several people tag-teaming), not just this one
            # isolated line.
            speaker_note = build_speaker_awareness_note(self.recent_speakers, user_id, display_name)

            channel_context = await build_voice_channel_context(self.text_channel)
            participants_line = build_voice_participants_line(self.voice_client)
            reply = await ask_claude_voice(
                self.guild_id, display_name, said, channel_context, participants_line,
                state.conversation_history, was_interrupted, speaker_note,
            )
            log.info("Claude voice reply: %r", reply)
            if not reply:
                log.info("No reply from Claude, skipping playback")
                return

            # Now that a reply actually happened, they're officially on
            # the record as having just talked to him.
            self.recent_speakers.append((user_id, display_name))
            self.recent_speakers = self.recent_speakers[-6:]

            # Remember this turn so a follow-up reads as a continuing
            # exchange rather than Idiot forgetting what he just said.
            state.conversation_history.append((said, reply))
            state.conversation_history = state.conversation_history[-CONVERSATION_HISTORY_TURNS:]

            audio = await synthesize_speech(reply, self._tts_voice())
            log.info("Synthesized %s bytes of audio", len(audio) if audio else 0)
            if not audio:
                log.info("TTS synthesis returned nothing, skipping playback")
                return

            # Barge-in disabled: tried it, and without real echo
            # cancellation his own TTS reliably bled back into the mic
            # loud/long enough to "interrupt" itself with nobody actually
            # talking -- every reply cut itself off and then went silent.
            # Not a threshold problem, so not worth chasing further right
            # now. Pass target_user_id=user_id below to turn it back on if
            # that setup ever changes (e.g. everyone's on headphones).
            interrupted = await self._speak(audio)
            log.info(
                "Finished playback for %s%s", display_name,
                " (cut short by a barge-in)" if interrupted else "",
            )

            if interrupted:
                # They started talking over him -- keep listening right
                # away instead of making them repeat the wake phrase, and
                # remember it happened so the next reply can react to
                # actually getting cut off instead of ignoring it.
                state.capturing = True
                state.capture_is_followup = True
                state.command_buf = bytearray(state.rolling)
                state.last_voice_at = time.monotonic()
                state.woke_at = state.last_voice_at
                state.rolling = bytearray()
                state.was_interrupted = True
            else:
                # Follow-up window disabled per user request: it kept
                # misfiring on ordinary chatter right after a reply (e.g.
                # someone saying a name/greeting to a DIFFERENT person in
                # the call got treated as still talking to Idiot,
                # producing replies like "my name ain't coolgamer" out of
                # nowhere). Every reply now requires a fresh wake phrase,
                # full stop -- leaving conversation_until at 0 means the
                # "now < state.conversation_until" check in watch_loop
                # above is never true, so that branch is simply never
                # taken. (state.conversation_until intentionally left
                # alone here instead of removed outright, so this is a
                # one-line revert if the follow-up window is ever wanted
                # back.)
                pass

            try:
                note = " *(cut off)*" if interrupted else ""
                await self.text_channel.send(f"🎙️ **{display_name}**: {said}\n**Idiot**: {reply}{note}")
            except discord.HTTPException:
                pass
        except Exception:
            log.exception("Failed handling a voice-call command")
        finally:
            self._busy = False

    def _other_participant_names(self, exclude_user_id: int) -> list[str]:
        """Display names of everyone else actually in the call right now
        (not the given speaker, not bots) -- used to tell whether a
        follow-up line is addressed to one of them by name instead of to
        Idiot. Best-effort: a stale/bad voice_client just means an empty
        list, which falls back to the generic start-of-sentence check."""
        try:
            return (
                m.display_name
                for m in self.voice_client.channel.members
                if not m.bot and m.id != exclude_user_id
            )
        except Exception:
            log.exception("Failed to list other call participants")
            return []

    async def maybe_comment_on_voice_event(
        self, event_description: str, member_display_name: str
    ) -> None:
        """Rolls the dice on an unprompted reaction to something happening
        in the call -- someone joining/leaving, muting/deafening
        themselves, etc. `event_description` is a plain phrase completing
        "{name} just ___". Stays quiet most of the time on purpose (see
        the server's voice_event_comment_chance) -- reacting to literally every single
        one of these would feel like a notification sound, not a person
        noticing."""
        if self._busy:
            return  # don't step on an in-progress reply/playback
        now = time.monotonic()
        if now - self._last_event_comment_at < VOICE_EVENT_COMMENT_COOLDOWN_SECONDS:
            return
        if not self._setting("voice_replies_enabled"):
            return
        if random.random() > self._setting("voice_event_comment_chance"):
            return

        self._last_event_comment_at = now
        self._busy = True
        try:
            if not self.voice_client.is_connected():
                return
            participants_line = build_voice_participants_line(self.voice_client)
            line = await ask_claude_voice_event(self.guild_id, event_description, member_display_name, participants_line)
            log.info("Voice event comment (%s, %s): %r", member_display_name, event_description, line)
            if not line:
                return

            audio = await synthesize_speech(line, self._tts_voice())
            if not audio:
                return

            await self._speak(audio)
            try:
                await self.text_channel.send(
                    f"🎙️ *({member_display_name} {event_description})* **Idiot**: {line}"
                )
            except discord.HTTPException:
                pass
        except Exception:
            log.exception("Failed to comment on a voice join/leave event")
        finally:
            self._busy = False

    async def maybe_comment_on_text_message(self, message: discord.Message) -> None:
        """Rolls the dice on an unprompted OUT LOUD reaction, spoken into
        the call, to a message posted in this call's text channel. Nobody
        said anything to him out loud -- this is what makes the call and
        its text channel feel like one shared space instead of two
        separate ones. Stays quiet most of the time on purpose (see
        the server's text_spillover_chance) -- a busy text channel posts way more often
        than people join/leave a call, so this has to be rarer or it
        becomes the dominant thing he does."""
        if self._busy:
            return  # don't step on an in-progress reply/playback
        now = time.monotonic()
        if now - self._last_text_spillover_at < TEXT_SPILLOVER_COOLDOWN_SECONDS:
            return
        if not self._setting("voice_replies_enabled"):
            return
        if random.random() > self._setting("text_spillover_chance"):
            return

        text = strip_mentions(message.content).strip()
        if not text:
            return  # nothing to react to (image-only, embed-only, etc)

        self._last_text_spillover_at = now
        self._busy = True
        try:
            if not self.voice_client.is_connected():
                return
            participants_line = build_voice_participants_line(self.voice_client)
            line = await ask_claude_voice_text_spillover(
                self.guild_id, message.author.display_name, text, participants_line
            )
            log.info("Text-spillover comment on %r from %s: %r", text, message.author.display_name, line)
            if not line:
                return

            audio = await synthesize_speech(line, self._tts_voice())
            if not audio:
                return

            await self._speak(audio)
            try:
                await self.text_channel.send(
                    f"🎙️ *(reacting to {message.author.display_name}'s message)* **Idiot**: {line}"
                )
            except discord.HTTPException:
                pass
        except Exception:
            log.exception("Failed to comment on a text-channel message from the call")
        finally:
            self._busy = False

    async def _speak(self, mp3_bytes: bytes, target_user_id: int | None = None) -> bool:
        """Plays audio into the call. If `target_user_id` is given, also
        watches that person for a barge-in (them talking loudly over him)
        and cuts playback short if it happens. Returns True if playback
        was cut short by a barge-in, False if it played out normally."""
        if self.voice_client.is_playing():
            self.voice_client.stop()
        source = discord.FFmpegPCMAudio(io.BytesIO(mp3_bytes), pipe=True)
        done = asyncio.Event()
        interrupted = {"flag": False}

        def _after(err):
            if err:
                log.error("Playback error: %s", err)
            client.loop.call_soon_threadsafe(done.set)

        self.voice_client.play(source, after=_after)

        monitor_task = None
        if target_user_id is not None:
            monitor_task = asyncio.create_task(
                self._watch_for_barge_in(target_user_id, done, interrupted)
            )

        await done.wait()
        if monitor_task is not None and not monitor_task.done():
            monitor_task.cancel()

        return interrupted["flag"]

    async def _watch_for_barge_in(
        self, user_id: int, done: asyncio.Event, interrupted: dict
    ) -> None:
        """While Idiot is talking, watch the person he's replying to for
        sustained loud speech and cut him off early if they clearly start
        talking over him -- a real back-and-forth doesn't wait for him to
        finish a whole paragraph before responding. Only watches the
        person he's actually replying to, not the whole call, to cut down
        on false triggers from unrelated noise or someone else's mic."""
        try:
            await asyncio.sleep(BARGE_IN_GRACE_SECONDS)
            loud_streak = 0
            while not done.is_set():
                state = self.speakers.get(user_id)
                if state is not None and state.last_chunk_rms >= BARGE_IN_RMS:
                    loud_streak += 1
                else:
                    loud_streak = 0
                if loud_streak >= BARGE_IN_STREAK_CHECKS:
                    log.info(
                        "Barge-in detected from user %s, cutting playback short",
                        user_id,
                    )
                    interrupted["flag"] = True
                    if self.voice_client.is_playing():
                        self.voice_client.stop()
                    return
                await asyncio.sleep(BARGE_IN_CHECK_INTERVAL_SECONDS)
        except asyncio.CancelledError:
            pass
