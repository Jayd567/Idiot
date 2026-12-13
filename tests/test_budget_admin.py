"""Spend and lockout helpers the dashboard uses.

Run from the repo root: python -m unittest
"""
import unittest
from unittest import mock

from idiot import settings
from idiot.chat import budget


class BudgetAdminTest(unittest.TestCase):
    def setUp(self):
        for state in (budget._mention_spend, budget._recent_mentions, budget._spam_lockout_until):
            state.clear()
            self.addCleanup(state.clear)

    def test_spend_this_hour_ignores_old_hours(self):
        with mock.patch("time.time", return_value=7200.0):
            budget.record_mention_spend(1, 0.03)
        with mock.patch("time.time", return_value=3 * 3600.0):
            budget.record_mention_spend(2, 0.01)
            self.assertEqual(budget.mention_spend_this_hour(), {2: 0.01})

    def test_reset(self):
        budget.record_mention_spend(1, 0.05)
        budget.mention_bucket(1)[2] = True
        budget.reset_mention_spend(1)
        self.assertEqual(budget.mention_bucket(1)[1:], [0.0, False])

    def test_reset_unknown_user(self):
        budget.reset_mention_spend(999)
        self.assertEqual(budget.mention_spend_this_hour(), {})

    def test_lockouts_and_unlock(self):
        spam_max = settings.get("mention_spam_max")
        for i in range(spam_max):
            budget.check_spam(1, now=i)
        locked_until = spam_max - 1 + settings.get("mention_spam_lockout_seconds")
        self.assertEqual(budget.active_lockouts(now=100), {1: locked_until - 100})
        budget.unlock(1)
        self.assertEqual(budget.active_lockouts(now=100), {})
        self.assertEqual(budget.check_spam(1, now=101), (False, False))

    def test_unlock_unknown_user(self):
        budget.unlock(999)
        self.assertEqual(budget.active_lockouts(now=0), {})

    def test_expired_lockout_disappears(self):
        budget._spam_lockout_until[1] = 50.0
        self.assertEqual(budget.active_lockouts(now=100), {})
        self.assertNotIn(1, budget._spam_lockout_until)


if __name__ == "__main__":
    unittest.main()
