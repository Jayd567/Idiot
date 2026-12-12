"""Speech-to-text. Tests that need the Parakeet model are skipped until it's downloaded."""
import subprocess
import unittest

import numpy as np

from idiot.voice import transcription as t

RATE = 16_000


def ffmpeg(args, data=b""):
    return subprocess.run(["ffmpeg", "-loglevel", "error", *args], input=data, capture_output=True, check=True).stdout


class AudioPrepTest(unittest.TestCase):
    def test_short_audio_is_one_chunk(self):
        self.assertEqual(len(t.split_at_silence(np.ones(RATE * 5, np.float32))), 1)

    def test_long_audio_is_cut_at_the_silence(self):
        audio = np.ones(RATE * 20, np.float32)
        audio[RATE * 12 : RATE * 12 + RATE // 2] = 0
        chunks = t.split_at_silence(audio)
        self.assertEqual(len(chunks), 2)
        self.assertTrue(12 <= len(chunks[0]) / RATE <= 12.5)

    def test_splitting_loses_nothing_and_stays_short(self):
        audio = np.random.default_rng(1).normal(0, 0.1, RATE * 120).astype(np.float32)
        chunks = t.split_at_silence(audio)
        np.testing.assert_array_equal(np.concatenate(chunks), audio)
        self.assertLessEqual(max(map(len, chunks)), RATE * 15)

    def test_quiet_audio_is_boosted(self):
        boosted = t.boost_if_quiet(np.full(100, 0.02, np.float32))
        self.assertGreater(boosted.max(), 0.2)

    def test_loud_audio_is_left_alone(self):
        audio = np.full(100, 0.8, np.float32)
        np.testing.assert_array_equal(t.boost_if_quiet(audio), audio)

    def test_discord_voice_message_is_decoded(self):
        ogg = ffmpeg(["-f", "lavfi", "-i", "sine=duration=2", "-ac", "2", "-ar", "48000", "-c:a", "libopus", "-f", "ogg", "-"])
        self.assertAlmostEqual(len(t.decode_audio_file(ogg)) / RATE, 2, delta=0.1)

    def test_call_audio_is_converted_to_16khz_mono(self):
        stereo = np.array([[16384, 0]] * 48000, "<i2").tobytes()
        audio = t.call_audio_to_mono(stereo)
        self.assertEqual(len(audio), RATE)
        self.assertAlmostEqual(float(audio[RATE // 2]), 0.25, places=3)

    def test_converting_call_audio_keeps_speech_and_removes_squeaks(self):
        def loudness_after(hertz):
            tone = 16384 * np.sin(2 * np.pi * hertz * np.arange(48000) / 48000)
            audio = t.call_audio_to_mono(np.stack([tone, tone], axis=1).astype("<i2").tobytes())
            return float(np.abs(audio[100:-100]).max())

        self.assertAlmostEqual(loudness_after(1000), 0.5, delta=0.02)
        self.assertLess(loudness_after(12000), 0.01)  # would turn into a fake 4 kHz tone

    def test_cut_off_call_audio_does_not_crash(self):
        self.assertEqual(len(t.call_audio_to_mono(b"\0" * 4801)), 400)

    def test_silence_and_junk_return_nothing(self):
        self.assertIsNone(t.transcribe_pcm(b"\0" * 192000))
        with self.assertLogs("claude-bot", "ERROR"):
            self.assertIsNone(t._transcribe_file(b"not audio"))


@unittest.skipUnless(t.model_downloaded(), "Parakeet model not downloaded")
class ParakeetTest(unittest.TestCase):
    def setUp(self):
        self.wav = sorted((t.MODEL_DIR / "test_wavs").glob("*.wav"))[0].read_bytes()

    def test_hears_the_same_words_from_a_file_and_a_call(self):
        from_file = t._transcribe_file(self.wav)
        self.assertGreater(len(from_file.split()), 3)
        pcm = ffmpeg(["-i", "pipe:0", "-f", "s16le", "-ar", "48000", "-ac", "2", "-"], self.wav)
        words = lambda s: set(s.lower().replace(",", "").replace(".", "").split())
        from_call = t.transcribe_pcm(pcm)
        self.assertGreater(len(words(from_file) & words(from_call)) / len(words(from_file)), 0.8)


if __name__ == "__main__":
    unittest.main()
