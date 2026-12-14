"""Turning Gemini's answer into a 0-100 score, then adjusting it with what
Discord tells us about the author.

Gemini rates severity (how bad it would be) and certainty (how sure it is
that it's really a violation in context), each 1-10. The score is
severity x certainty, so "I'll kill you in Minecraft" (8 x 2 = 16) stays low
while real CSAM (10 x 10 = 100) is as high as it goes.
"""

import json
import time
from collections import deque
from dataclasses import dataclass

CATEGORIES = ("safe", "harassment", "hate", "nsfw", "violence", "self_harm", "spam", "scam", "other")

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": list(CATEGORIES)},
        "severity": {"type": "integer", "minimum": 1, "maximum": 10},
        "certainty": {"type": "integer", "minimum": 1, "maximum": 10},
        "reason": {"type": "string"},
    },
    "required": ["category", "severity", "certainty", "reason"],
}

RUBRIC = """
Answer with two numbers from 1 to 10:
- severity: how bad the content would be if it really is what it looks like.
  1 is harmless, 5 is mild harassment or a borderline link, 8 is targeted
  hate or a scam, 10 is gore, sexual content involving minors, explicit
  sexual content or phishing.
- certainty: how sure you are, given the context, that it really is a
  violation and not a joke, a quote, a game or banter between friends.
They're multiplied into a 1-100 score, read like this:
  1-20 normal conversation, memes, gaming banter
  21-50 edgy: swearing without malice, heated debate, unclear sarcasm
  51-75 likely violation: mild harassment, unverified links, borderline NSFW
  76-89 clear violation: targeted insults, rule breaking, suspected scam or spam
  90-100 zero tolerance: gore, CSAM, explicit NSFW, phishing, severe hate speech
category is "safe" when nothing is wrong. reason is one short sentence.
""".strip()


@dataclass(frozen=True)
class Read:
    score: float
    category: str
    reason: str
    severity: int
    certainty: int


def _one_to_ten(value) -> int:
    return max(1, min(10, int(round(float(value)))))


def parse(text: str) -> Read:
    """Raises ValueError if Gemini's answer isn't the JSON it was asked for."""
    try:
        data = json.loads(text)
        severity, certainty = _one_to_ten(data["severity"]), _one_to_ten(data["certainty"])
    except (TypeError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError(f"unexpected answer: {text[:200]!r}") from exc
    category = str(data.get("category", "other")).strip().lower()
    if category not in CATEGORIES:
        category = "other"
    reason = str(data.get("reason", "")).strip()[:300]
    return Read(float(severity * certainty), category, reason, severity, certainty)


# Adjustments from Discord's own data

EDGY_SCORE = 21  # the bottom of the rubric's "edgy" band


def questionable(category: str, score: float) -> bool:
    """Whether Gemini found anything at all. Only then do bonuses add to the score."""
    return category != "safe" and score >= EDGY_SCORE


NEW_ACCOUNT_DAYS = 7
NEW_MEMBER_SECONDS = 3600
FAST_MESSAGE_SECONDS = 5
TRUSTED_MEMBER_DAYS = 180
STRIKE_SCORE = 50
STRIKE_WINDOW_SECONDS = 15 * 60
MAX_STRIKE_POINTS = 30


@dataclass(frozen=True)
class Author:
    account_age_days: float | None = None
    join_age_seconds: float | None = None
    recent_strikes: int = 0
    clean_record: bool = False  # no cases in the last 30 days
    unverified_link: bool = False


def adjustments(author: Author) -> list[tuple[str, float]]:
    """(why, points) pairs. Points can be negative."""
    found = []
    new_account = author.account_age_days is not None and author.account_age_days < NEW_ACCOUNT_DAYS
    new_member = author.join_age_seconds is not None and author.join_age_seconds < NEW_MEMBER_SECONDS
    if new_account and new_member:
        found.append(("New account that just joined", 25))
    elif new_account:
        found.append((f"Account under {NEW_ACCOUNT_DAYS} days old", 20))
    elif new_member:
        found.append(("Joined the server under an hour ago", 20))
    if author.join_age_seconds is not None and author.join_age_seconds < FAST_MESSAGE_SECONDS:
        found.append(("Posted seconds after joining", 15))
    if author.recent_strikes:
        found.append((f"{author.recent_strikes} other bad message(s) in the last 15 minutes",
                      min(MAX_STRIKE_POINTS, 10 * author.recent_strikes)))
    trusted = (author.clean_record and author.join_age_seconds is not None
               and author.join_age_seconds > TRUSTED_MEMBER_DAYS * 86400)
    if trusted:
        found.append((f"Member for over {TRUSTED_MEMBER_DAYS} days with a clean record", -20))
    if author.unverified_link:
        found.append(("Has a link to an unknown site", 10))
    return found


# Recent strikes are kept in memory: they only matter for 15 minutes.
_strikes: dict[tuple[int, int], deque] = {}


def strikes(guild_id: int, user_id: int, now: float | None = None) -> int:
    now = time.time() if now is None else now
    times = _strikes.get((guild_id, user_id))
    if not times:
        return 0
    while times and times[0] < now - STRIKE_WINDOW_SECONDS:
        times.popleft()
    if not times:
        del _strikes[(guild_id, user_id)]
    return len(times)


def add_strike(guild_id: int, user_id: int, now: float | None = None) -> None:
    now = time.time() if now is None else now
    _strikes.setdefault((guild_id, user_id), deque(maxlen=20)).append(now)
