"""Per-server voice settings, and asking idiot-voice to leave a call.

Run from the repo root: python -m unittest
"""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from idiot import settings
from idiot.voice import bridge
from idiot.voice.session import VoiceSession
from tests.fake_redis import FakeRedis


def make_session(guild_id):
    guild = SimpleNamespace(id=guild_id, get_member=lambda user_id: None)
    voice_client = SimpleNamespace(channel=SimpleNamespace(guild=guild, members=[]), is_connected=lambda: True)
    return VoiceSession(voice_client, SimpleNamespace(send=AsyncMock()))


class VoiceSettingsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        settings._guild_values.clear()
        self.addCleanup(settings._guild_values.clear)

    async def test_request_leave_publishes_control_frame(self):
        redis = FakeRedis()
        await bridge.request_leave(redis, 42)
        channel, data = redis.published[-1]
        self.assertEqual(channel, "voice:42:control")
        self.assertEqual(bridge._decode_frame(data)[0], {"type": "leave", "guildId": "42"})

    async def test_event_comment_uses_server_chance(self):
        session = make_session(9)
        settings._guild_values[9] = {"voice_event_comment_chance": 0.05}
        # 0.1 is under the default chance of 0.35, so only the server's 0.05 skips it.
        with patch("idiot.voice.session.random.random", return_value=0.1), \
             patch("idiot.voice.session.ask_claude_voice_event") as ask:
            await session.maybe_comment_on_voice_event("joined", "sam")
        ask.assert_not_called()

    async def test_replies_off_skips_the_event_comment(self):
        session = make_session(9)
        settings._guild_values[9] = {"voice_event_comment_chance": 1.0, "voice_replies_enabled": False}
        with patch("idiot.voice.session.ask_claude_voice_event") as ask:
            await session.maybe_comment_on_voice_event("joined", "sam")
        ask.assert_not_called()

    async def test_replies_off_drops_a_capture_before_transcribing(self):
        session = make_session(9)
        settings._guild_values[9] = {"voice_replies_enabled": False}
        state = SimpleNamespace(
            capturing=True, command_buf=bytearray(b"\x01" * session.bytes_per_second),
            last_display_name="sam", capture_is_followup=False,
        )
        with patch("idiot.voice.session.transcribe_pcm", return_value="") as transcribe:
            await session._finish_capture(1, state)
        transcribe.assert_not_called()

    async def test_speech_uses_server_voice(self):
        session = make_session(9)
        settings._guild_values[9] = {"voice_event_comment_chance": 1.0, "tts_voice": "en-GB-RyanNeural"}
        with patch("idiot.voice.session.ask_claude_voice_event", AsyncMock(return_value="hi")), \
             patch("idiot.voice.session.build_voice_participants_line", return_value=""), \
             patch("idiot.voice.session.synthesize_speech", AsyncMock(return_value=None)) as speak:
            await session.maybe_comment_on_voice_event("joined", "sam")
        speak.assert_awaited_once_with("hi", "en-GB-RyanNeural")
