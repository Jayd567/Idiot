"""Dashboard login cookie.

Run from the repo root: python -m unittest
"""
import tempfile
import unittest
from pathlib import Path

from idiot.dashboard import sessions
from idiot.dashboard.config import SESSION_SECONDS


class SessionTest(unittest.TestCase):
    SECRET = b"k" * 32

    def make(self, now=1000.0):
        return sessions.new_session(7, "jay", None, (1, 2), now=now)

    def test_round_trip(self):
        s = self.make()
        self.assertEqual(sessions.decode(sessions.encode(s, self.SECRET), self.SECRET, now=1001), s)

    def test_expired(self):
        s = self.make(now=0)
        value = sessions.encode(s, self.SECRET)
        self.assertIsNone(sessions.decode(value, self.SECRET, now=SESSION_SECONDS + 1))

    def test_tampered_payload(self):
        payload, sig = sessions.encode(self.make(), self.SECRET).split(".")
        self.assertIsNone(sessions.decode(payload[:-2] + "AA." + sig, self.SECRET, now=1001))

    def test_wrong_secret(self):
        value = sessions.encode(self.make(), self.SECRET)
        self.assertIsNone(sessions.decode(value, b"x" * 32, now=1001))

    def test_garbage(self):
        for value in ("", "abc", "a.b.c", "!!!.???"):
            self.assertIsNone(sessions.decode(value, self.SECRET, now=1001))

    def test_load_secret_creates_once(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "data" / "dashboard_secret"
            first = sessions.load_secret(path)
            self.assertEqual(len(first), 32)
            self.assertEqual(sessions.load_secret(path), first)


if __name__ == "__main__":
    unittest.main()
