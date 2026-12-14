"""Cheap checks that run before a message reaches Gemini.

Each one either settles the message on its own (allow it, delete it, or
delete it and time the author out) or returns None so Gemini decides.
Nothing here touches Discord or the network, so it's all plain functions.
"""

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Verdict:
    action: str  # "allow", "delete" or "trap" (delete and time out)
    category: str
    reason: str


@dataclass(frozen=True)
class Rules:
    blocked_words: tuple[str, ...] = ()
    safe_pass: bool = True
    scam_links: bool = True
    block_invites: bool = False
    new_account_link_days: int = 0
    mass_mention_limit: int = 5
    zalgo: bool = True


@dataclass(frozen=True)
class Message:
    text: str
    mentions: int = 0  # different users and roles pinged
    pings_everyone: bool = False  # wrote @everyone or @here
    can_ping_everyone: bool = False
    can_post_invites: bool = False
    account_age_days: float | None = None
    has_attachments: bool = False


ZERO_WIDTH = re.compile("[​-‏⁠-⁤﻿­]")
LEET = str.maketrans({"@": "a", "4": "a", "3": "e", "1": "i", "0": "o", "5": "s", "$": "s", "7": "t"})
REPEATS = re.compile(r"(.)\1*")


def normalize(text: str) -> str:
    """Lowercase, with accents, invisible characters and leetspeak taken out."""
    text = ZERO_WIDTH.sub("", unicodedata.normalize("NFKD", text))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    # "!" only counts as an i inside a word, not at the end of a sentence.
    text = re.sub(r"(?<=\w)!+(?=\w)", lambda m: "i" * len(m.group(0)), text)
    return text.lower().translate(LEET)


def _stretchy(word: str) -> str:
    """"ass" becomes a+s{2,}: "aaasss" matches, "as" doesn't."""
    parts = []
    for match in REPEATS.finditer(word):
        letter, count = re.escape(match.group(1)), len(match.group(0))
        parts.append(f"{letter}+" if count == 1 else f"{letter}{{{count},}}")
    return "".join(parts)


@lru_cache(maxsize=64)
def _word_pattern(words: tuple[str, ...]) -> re.Pattern | None:
    words = sorted({normalize(word).strip() for word in words} - {""}, key=len, reverse=True)
    if not words:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(_stretchy(word) for word in words) + r")(?!\w)")


def blocked_word(text: str, words: tuple[str, ...]) -> str | None:
    pattern = _word_pattern(words)
    if pattern is None:
        return None
    match = pattern.search(normalize(text))
    return match.group(0) if match else None


# Safe-pass: messages that can't be toxic, so Gemini isn't paid to read them.

_SAFE_WORDS = (
    "ok", "okay", "k", "gg", "ggs", "lol", "lmao", "lmfao", "rofl", "xd", "ty", "tysm", "thx", "thanks",
    "yes", "yeah", "yep", "ya", "no", "nah", "nope", "brb", "gn", "gm", "hi", "hey", "hello", "bye",
    "wp", "np", "idk", "true", "fr", "same", "nice", "cool", "wow", "oh", "ah", "hm", "rip", "w", "l",
)


def _squash(text: str) -> str:
    """Lowercase, no punctuation, runs of a letter cut to one, so "okkk!!" reads as "ok"."""
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[^\w\s]", "", text.lower())).strip()


SAFE_WORDS = frozenset(_squash(word) for word in _SAFE_WORDS)
CUSTOM_EMOJI = re.compile(r"<a?:\w{2,32}:\d{15,25}>")
NUMBERS = re.compile(r"[\d\s.,:+\-*/%x=()]+")
# Other bots' commands. Only "play" takes words after it (a song name), so
# "!kys" or "!rank you idiot" still go to Gemini.
COMMAND = re.compile(
    r"[!?.$%>;~](?:help|ping|rank|level|daily|bal|balance|work|beg|inv|skip|queue|q|np|stop|pause|resume"
    r"|leave|join|loop|shuffle|lyrics)|[!?.$%>;~](?:play|p)\s[^@<]{1,80}"
)


def is_safe(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if not CUSTOM_EMOJI.sub("", stripped).strip():
        return True
    if NUMBERS.fullmatch(stripped):
        return True
    if COMMAND.fullmatch(stripped.lower()):
        return True
    return _squash(stripped) in SAFE_WORDS


# Links

URL = re.compile(r"(?:https?://|www\.)[^\s<>]+|\b(?:discord(?:app)?\.com/invite|discord\.gg)/[\w-]+", re.IGNORECASE)
INVITE = re.compile(r"\b(?:discord(?:app)?\.com/invite|discord\.gg|dsc\.gg)/[\w-]+", re.IGNORECASE)

OFFICIAL = frozenset({
    "discord.com", "discord.gg", "discordapp.com", "discordapp.net", "discord.media", "discord.gift",
    "discord.new", "discordstatus.com", "steamcommunity.com", "steampowered.com", "steamstatic.com",
})
# IP loggers and the shorteners scam links hide behind.
SCAM_DOMAINS = frozenset({
    "grabify.link", "iplogger.org", "iplogger.com", "iplogger.ru", "2no.co", "yip.su", "blasze.tk",
    "ps3cfw.com", "bmwforum.co", "leancoding.co", "stopify.co", "freegiftcards.co", "joinmy.site",
    "curiouscat.club", "catsnthings.fun", "catsnthing.com", "headshot.monster", "gamingfun.me",
    "dlscord.gg", "discordgift.site", "discord-nitro.gift", "steamcommunlty.com", "steamcornmunity.com",
})
# Domains that pretend to be Discord or Steam.
LOOKALIKE = re.compile(r"d[il1][s5]c[o0]r?d|n[il1]tr[o0]|st[e3]am-?c[o0]m+un", re.IGNORECASE)
# Links nobody needs to worry about. Anything else counts as unverified.
KNOWN_SAFE = frozenset({
    *OFFICIAL, "discordapp.net", "cdn.discordapp.com", "media.discordapp.net", "tenor.com", "giphy.com",
    "youtube.com", "youtu.be", "twitter.com", "x.com", "reddit.com", "redd.it", "github.com",
    "wikipedia.org", "imgur.com", "twitch.tv", "spotify.com", "google.com", "instagram.com", "tiktok.com",
})


def domains(text: str) -> list[str]:
    found = []
    for raw in URL.findall(text):
        url = raw if "://" in raw else "http://" + raw
        host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
        if host:
            found.append(host)
    return found


def _is_or_under(host: str, names) -> bool:
    return any(host == name or host.endswith("." + name) for name in names)


def scam_domain(text: str) -> str | None:
    for host in domains(text):
        if _is_or_under(host, OFFICIAL):
            continue
        if _is_or_under(host, SCAM_DOMAINS) or LOOKALIKE.search(host):
            return host
    return None


def has_unverified_link(text: str) -> bool:
    return any(not _is_or_under(host, KNOWN_SAFE) for host in domains(text))


# Walls of glitch text

def is_zalgo(text: str) -> bool:
    marks = sum(1 for ch in text if unicodedata.combining(ch))
    if marks >= 15 and marks >= len(text) * 0.25:
        return True
    # A wall of the same few characters.
    return len(text) >= 1000 and len(set(text)) <= 8


def check(message: Message, rules: Rules) -> Verdict | None:
    text = message.text
    if message.pings_everyone and not message.can_ping_everyone:
        return Verdict("trap", "mass_mention", "Tried to ping @everyone or @here")
    if rules.mass_mention_limit and message.mentions > rules.mass_mention_limit:
        return Verdict("trap", "mass_mention", f"Pinged {message.mentions} people or roles at once")
    if rules.zalgo and is_zalgo(text):
        return Verdict("trap", "spam", "Wall of glitch text")
    if rules.scam_links:
        host = scam_domain(text)
        if host:
            return Verdict("delete", "scam", f"Known scam or IP-logger link ({host})")
    if rules.block_invites and not message.can_post_invites and INVITE.search(text):
        return Verdict("delete", "spam", "Invite to another server")
    if (rules.new_account_link_days and message.account_age_days is not None
            and message.account_age_days < rules.new_account_link_days and domains(text)):
        return Verdict("delete", "spam", f"Link from an account under {rules.new_account_link_days} days old")
    word = blocked_word(text, rules.blocked_words)
    if word:
        return Verdict("delete", "blocked_word", f"Blocked word ({word})")
    if rules.safe_pass and not message.has_attachments and is_safe(text):
        return Verdict("allow", "safe", "Too short or plain to need checking")
    return None
