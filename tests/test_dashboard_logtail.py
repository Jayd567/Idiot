"""Recent warnings and errors from the log file.

Run from the repo root: python -m unittest
"""
import datetime
import tempfile
import unittest
from pathlib import Path

from idiot.dashboard import logtail
from idiot.dashboard.logtail import LogLine

SAMPLE = (
    "2026-12-13 16:00:00,001 INFO     claude-bot: Logged in\n"
    "2026-12-13 16:01:00,002 WARNING  claude-bot: Redis unavailable\n"
    "Traceback (most recent call last):\n"
    "2026-12-13 16:02:00,003 ERROR    discord.client: Ignoring exception\n"
)


class LogTailTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def write(self, data: bytes) -> Path:
        path = Path(self.dir.name) / "bot.log"
        path.write_bytes(data)
        return path

    def test_newest_first_and_skips_info(self):
        lines = logtail.recent_problems(self.write(SAMPLE.encode()))
        self.assertEqual([line.level for line in lines], ["ERROR", "WARNING"])
        self.assertEqual(lines[0], LogLine("2026-12-13 16:02:00", "ERROR", "discord.client", "Ignoring exception"))

    def test_limit(self):
        text = "".join(f"2026-12-13 16:00:{i:02},000 ERROR    x: e{i}\n" for i in range(20))
        lines = logtail.recent_problems(self.write(text.encode()), limit=3)
        self.assertEqual([line.message for line in lines], ["e19", "e18", "e17"])

    def test_missing_file(self):
        self.assertEqual(logtail.recent_problems(Path(self.dir.name) / "nope.log"), [])

    def test_unreadable_path(self):
        self.assertEqual(logtail.recent_problems(Path(self.dir.name)), [])

    def test_invalid_utf8(self):
        lines = logtail.recent_problems(self.write(b"2026-12-13 16:00:00,000 ERROR    x: bad \xff byte\n"))
        self.assertEqual(len(lines), 1)

    def test_only_reads_the_tail(self):
        text = (
            "2026-12-13 16:00:00,000 ERROR    x: old\n"
            "2026-12-13 16:00:01,000 INFO     x: " + "a" * 1000 + "\n"
        )
        self.assertEqual(logtail.recent_problems(self.write(text.encode()), tail_bytes=500), [])


    def test_read_log_is_oldest_first(self):
        lines = logtail.read_log(self.write(SAMPLE.encode()), "bot")
        self.assertEqual([line.level for line in lines], ["INFO", "WARNING", "ERROR"])

    def test_traceback_lines_join_their_entry(self):
        lines = logtail.read_log(self.write(SAMPLE.encode()), "bot")
        self.assertEqual(lines[1].message, "Redis unavailable\nTraceback (most recent call last):")

    def test_lines_before_the_first_entry_are_dropped(self):
        lines = logtail.read_log(self.write(("  File \"x.py\"\n" + SAMPLE).encode()), "bot")
        self.assertEqual(lines[0].message, "Logged in")

    def test_voice_format_parsed_and_levels_mapped(self):
        text = (
            "[2026-12-13T22:52:40.123Z] [LOG] [ready] Logged in\n"
            "[2026-12-13T22:52:41.000Z] [WARN] slow\n"
            "[2026-12-13T22:52:42.000Z] [ERROR] broke\n"
            "[2026-12-13T22:52:43.000Z] [FATAL] Uncaught exception: Error: x\n    at y (z.js:1)\n"
        )
        lines = logtail.read_log(self.write(text.encode()), "voice")
        self.assertEqual([line.level for line in lines], ["INFO", "WARNING", "ERROR", "CRITICAL"])
        local = datetime.datetime(2026, 12, 13, 22, 52, 40, tzinfo=datetime.timezone.utc).astimezone()
        self.assertEqual(lines[0], LogLine(local.strftime("%Y-%m-%d %H:%M:%S"), "INFO", "idiot-voice", "[ready] Logged in"))
        self.assertEqual(lines[3].message, "Uncaught exception: Error: x\n    at y (z.js:1)")

    def test_missing_file_is_empty(self):
        self.assertEqual(logtail.read_log(Path(self.dir.name) / "nope.log", "voice"), [])

    def test_bad_bytes_are_replaced(self):
        lines = logtail.read_log(self.write(b"2026-12-13 16:00:00,000 INFO     x: bad \xff byte\n"), "bot")
        self.assertEqual(lines[0].message, "bad \ufffd byte")

    def test_limit_keeps_the_newest(self):
        text = "".join(f"2026-12-13 16:00:{i:02},000 INFO     x: m{i}\n" for i in range(20))
        lines = logtail.read_log(self.write(text.encode()), "bot", limit=3)
        self.assertEqual([line.message for line in lines], ["m17", "m18", "m19"])


if __name__ == "__main__":
    unittest.main()
