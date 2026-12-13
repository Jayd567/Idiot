"""@mention spam lockout.

Run from the repo root: python -m unittest
"""
import unittest

from idiot.chat import budget
from idiot.config import (
    MENTION_SPAM_LOCKOUT_SECONDS,
    MENTION_SPAM_MAX,
    MENTION_SPAM_WINDOW_SECONDS,
)

USER = 1


class SpamLockoutTest(unittest.TestCase):
    def setUp(self):
        budget._recent_mentions.clear()
        budget._spam_lockout_until.clear()

    def test_normal_use_is_fine(self):
        # One mention every 30s never trips it.
        for i in range(20):
            self.assertEqual(budget.check_spam(USER, now=i * 30), (False, False))

    def test_burst_locks_out_and_reports_once(self):
        for i in range(MENTION_SPAM_MAX - 1):
            self.assertEqual(budget.check_spam(USER, now=i), (False, False))
        self.assertEqual(budget.check_spam(USER, now=10), (True, True))
        self.assertEqual(budget.check_spam(USER, now=11), (True, False))
        self.assertEqual(budget.spam_lockout_minutes_left(USER, now=10), 25)

    def test_lockout_expires(self):
        for i in range(MENTION_SPAM_MAX):
            budget.check_spam(USER, now=i)
        after = MENTION_SPAM_MAX + MENTION_SPAM_LOCKOUT_SECONDS
        self.assertEqual(budget.check_spam(USER, now=after), (False, False))

    def test_old_mentions_fall_out_of_window(self):
        for i in range(MENTION_SPAM_MAX - 1):
            budget.check_spam(USER, now=i)
        later = MENTION_SPAM_WINDOW_SECONDS + 100
        self.assertEqual(budget.check_spam(USER, now=later), (False, False))

    def test_users_are_separate(self):
        for i in range(MENTION_SPAM_MAX):
            budget.check_spam(USER, now=i)
        self.assertEqual(budget.check_spam(2, now=10), (False, False))


if __name__ == "__main__":
    unittest.main()
