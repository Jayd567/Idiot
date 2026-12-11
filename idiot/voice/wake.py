"""Wake-phrase matching and working out who is being spoken to."""

import re

from idiot.config import (
    SPEAKER_AWARENESS_LOOKBACK,
    WAKE_GREETING_WORDS,
    WAKE_TARGET_WORDS,
)

_WAKE_GREETING_RE = re.compile(r"\b(?:" + "|".join(WAKE_GREETING_WORDS) + r")\b", re.IGNORECASE)

_WAKE_TARGET_RE = re.compile(r"\b(?:" + "|".join(WAKE_TARGET_WORDS) + r")\b", re.IGNORECASE)


def matches_wake_phrase(text: str) -> bool:
    """True if `text` has both a greeting-ish word and an idiot-ish word
    in it somewhere (not necessarily adjacent or in a fixed phrase) --
    catches "hey idiot", "okay idiot", "yo, hey idiot", etc. Word-boundary
    matched so short words like "ok"/"hi"/"yo" don't false-positive on
    substrings inside unrelated words ("smoke", "this", "young", ...)."""
    return bool(_WAKE_GREETING_RE.search(text) and _WAKE_TARGET_RE.search(text))


# During a live multi-turn conversation window, someone can keep talking to
# Idiot without re-saying the wake phrase -- but if somewhere in what they
# say they greet or address somebody/something else entirely ("hey taco,
# what's good", "thanks, what's good Taco?"), that's not a continuation of
# the conversation with him, it's them moving on. Catches that so he
# doesn't butt into a line that wasn't for him. Broader than the wake-word
# greeting set on purpose -- real address cues in speech aren't limited to
# "hey"/"yo"/etc, things like "what's good"/"what's up" show up constantly.
_ADDRESS_GREETING_PHRASES = WAKE_GREETING_WORDS + (
    "what's good", "whats good", "what's up", "whats up", "wassup",
)

_ADDRESS_GREETING_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(p) for p in _ADDRESS_GREETING_PHRASES) + r")\b",
    re.IGNORECASE,
)

# Fallback for when we can't (or don't) know the actual other participants:
# a greeting-word immediately followed by some other name-shaped word right
# at the start of the utterance, e.g. "hey taco, ...".
_ADDRESSED_ELSEWHERE_AT_START_RE = re.compile(
    r"^\s*(?:" + "|".join(WAKE_GREETING_WORDS) + r")[,\s]+([a-z][a-z']{1,20})\b",
    re.IGNORECASE,
)


def addressed_to_someone_else(text: str, other_names: list[str] | None = None) -> bool:
    """True if `text` looks like it's greeting/addressing somebody other
    than Idiot -- either a greeting-word right at the start followed by
    some other name ("hey taco, ..."), or (when we know who's actually in
    the call) a greeting phrase anywhere in the line alongside one of their
    actual names ("thanks, what's good Taco?"). Checking the whole line
    against real participant names catches the mid-sentence pivot the
    start-only check misses, without needing every possible greeting to be
    the very first word."""
    match = _ADDRESSED_ELSEWHERE_AT_START_RE.match(text)
    if match and match.group(1).lower() not in WAKE_TARGET_WORDS:
        return True

    if other_names and _ADDRESS_GREETING_RE.search(text):
        lower = text.lower()
        for name in other_names:
            first_token = name.strip().split()[0] if name.strip() else ""
            if not first_token:
                continue
            if re.search(r"\b" + re.escape(first_token.lower()) + r"\b", lower):
                return True

    return False


def build_speaker_awareness_note(
    recent: list[tuple[int, str]], current_user_id: int, current_display_name: str
) -> str:
    """Optional context note about the pattern of who's actually been
    talking to him lately -- either the same person going back-to-back
    several times, or several different people rotating through one after
    another -- so a reply can acknowledge that instead of treating every
    turn like it's happening in a vacuum. `recent` is his speaker history
    from BEFORE this current turn. Returns "" when there's nothing
    notable to point out."""
    if not recent:
        return ""

    # Count how many turns in a row (most recent first) were this same
    # person, before this one.
    streak = 0
    for uid, _name in reversed(recent):
        if uid == current_user_id:
            streak += 1
        else:
            break

    if streak >= 2:
        return (
            f"\n\nFor context: {current_display_name} has now talked to "
            f"you {streak + 1} times in a row without anyone else jumping "
            f"in. Feel free to point that out if it's funny, but don't "
            f"force it."
        )

    # Otherwise, check whether multiple different people have been
    # rotating through recently -- a "tag team" pattern.
    last_few = recent[-SPEAKER_AWARENESS_LOOKBACK:]
    distinct_others = {uid for uid, _name in last_few if uid != current_user_id}
    if len(distinct_others) >= 2:
        names_seen = []
        for uid, name in last_few:
            if uid in distinct_others and name not in names_seen:
                names_seen.append(name)
        return (
            f"\n\nFor context: multiple different people have been taking "
            f"turns talking to you recently (including {', '.join(names_seen)}), "
            f"not just {current_display_name} alone. Feel free to call out "
            f"the tag team if it's funny, but don't force it."
        )

    return ""
