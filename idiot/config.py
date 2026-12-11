"""Settings, read from the environment (see .env.example) where they vary."""

import os
import re

DISCORD_TOKEN = os.environ["DISCORD_TOKEN"]
ANTHROPIC_API_KEY = os.environ["ANTHROPIC_API_KEY"]

# Pin an exact model id. Check https://docs.claude.com/en/docs/about-claude/models
# for the current list if you want to change it.
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-4-5")

# How many prior channel messages to pull in as context.
CONTEXT_MESSAGE_COUNT = 10

# Image handling limits.
SUPPORTED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # Claude's per-image base64 upload limit
MAX_IMAGES_PER_REQUEST = 6

# Claude only ever looks at a GIF's first frame if sent as-is (no video
# support), so an animated GIF is instead decoded and split into several
# frames sampled evenly across its length, sent as separate still images
# in order — the closest approximation of "seeing" the whole thing.
MAX_GIF_FRAMES = 4

# Unprompted reactions: he'll occasionally drop an emoji on a message he
# wasn't mentioned in, but this has to stay RARE or it reads as begging for
# attention. Two independent brakes: a low per-message roll, and a cooldown
# so hits can't cluster even on a bad luck streak.
REACT_CHANCE = float(os.environ.get("REACT_CHANCE", "0.015"))  # ~1.5% of messages
REACT_COOLDOWN_SECONDS = int(os.environ.get("REACT_COOLDOWN_SECONDS", "900"))  # 15 min
REACT_EMOJI_POOL = ["💀", "🤡", "😭", "🚩", "📉", "😐", "🫡", "💅", "🗿", "☠️"]

# Per-user @mention budget, measured in actual Claude API spend (from each
# response's reported token usage), resetting at the top of every clock
# hour. Lets someone send lots of short pings but cuts off anyone burning
# money with huge contexts / images / rapid-fire spam. Prices default to
# Claude Haiku 4.5 ($/million tokens) -- update them if CLAUDE_MODEL changes.
MENTION_HOURLY_BUDGET_USD = float(os.environ.get("MENTION_HOURLY_BUDGET_USD", "0.05"))
MENTION_BUDGET_EXEMPT_USER_IDS = {
    int(x) for x in os.environ.get("MENTION_BUDGET_EXEMPT_USER_IDS", "").replace(" ", "").split(",") if x
}

PRICE_INPUT_PER_MTOK = float(os.environ.get("CLAUDE_PRICE_INPUT_PER_MTOK", "1.00"))
PRICE_OUTPUT_PER_MTOK = float(os.environ.get("CLAUDE_PRICE_OUTPUT_PER_MTOK", "5.00"))
PRICE_CACHE_WRITE_PER_MTOK = float(os.environ.get("CLAUDE_PRICE_CACHE_WRITE_PER_MTOK", "1.25"))
PRICE_CACHE_READ_PER_MTOK = float(os.environ.get("CLAUDE_PRICE_CACHE_READ_PER_MTOK", "0.10"))

# Server profile lookups (roles, join date, etc.) only run when the
# question actually asks for them — never automatically — to avoid
# spending extra API/Discord calls on every mention.
PROFILE_KEYWORDS = {
    "role", "roles", "bio", "profile", "about", "joined", "join date",
    "account age", "server info", "when did", "how long",
}

# On-demand link reading: only fetches a URL when one actually appears in
# the question or the message being replied to — never proactively.
URL_RE = re.compile(r"https?://\S+")
MAX_LINK_BYTES = 300_000
LINK_FETCH_TIMEOUT_SECONDS = 8
MAX_LINK_TEXT_CHARS = 3000

# YouTube links get special handling (title/channel/thumbnail via the
# public oEmbed endpoint) instead of the generic link fetch, since the raw
# watch page is a useless pile of JS.
YOUTUBE_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:m\.)?"
    r"(?:youtube\.com/(?:watch\?v=|shorts/|live/)|youtu\.be/)([\w-]{6,})",
    re.IGNORECASE,
)

# Discord embeds (link previews, other bots' rich embeds) — only read from
# the current message and whatever it's replying to, same scope as
# collect_images, so ordinary text-only messages pay nothing extra.
MAX_EMBED_TEXT_CHARS = 800

# Voice message / audio attachment transcription. Runs fully locally via
# faster-whisper — no API key, no per-use cost. "base" was the pick back
# when this only ran on CPU; bumped to "small" now that GPU transcription
# is working, since "base" was misreading enough of what people actually
# said in live calls (garbled/half-missing command transcriptions) to
# visibly throw off replies. "medium" is an option too if "small" still
# isn't accurate enough, just slower per-transcription.
WHISPER_MODEL_SIZE = os.environ.get("WHISPER_MODEL_SIZE", "small")

# Without a language hint, whisper auto-detects the language per clip --
# and on a short/quiet/ambiguous snippet it can guess wrong and transcribe
# it as something like Japanese instead of English (e.g. someone saying
# "nether" coming out as the Japanese word for it). The server's English,
# so just pin it instead of letting every short clip re-gamble on language.
WHISPER_LANGUAGE = os.environ.get("WHISPER_LANGUAGE", "en")

# Default to GPU now that one's available -- much faster than CPU for
# the /joincall live-transcription pipeline. _get_whisper_model() below
# falls back to CPU automatically if CUDA init fails for any reason
# (missing runtime libs, an unsupported/too-new GPU architecture, etc.)
# so this is safe to leave on even on a machine that turns out not to
# support it. Override with env vars to force a specific device/type.
WHISPER_DEVICE = os.environ.get("WHISPER_DEVICE", "cuda")
WHISPER_COMPUTE_TYPE = os.environ.get("WHISPER_COMPUTE_TYPE", "float16")
MAX_AUDIO_BYTES = 15 * 1024 * 1024
MAX_AUDIO_SECONDS = 120  # skip anything longer — CPU transcription isn't instant

# Voice call listening (/joincall). Raw audio Discord hands us over voice
# receive: 16-bit PCM, stereo, 48kHz.
VOICE_SAMPLE_RATE = 48000
VOICE_CHANNELS = 2
VOICE_SAMPLE_WIDTH = 2  # bytes per sample (16-bit)

# He's always listening for this phrase from everyone in a call he's
# joined (see the "Listening scope" choice this was built with) — said
# out loud, then whatever follows is the actual question/roast target.
# The actual match logic (see matches_wake_phrase below) is more
# flexible than this one literal string: any common greeting word plus
# any close-enough version of "idiot" triggers it, so "okay idiot",
# "yo idiot", etc. all work too. This constant is just what gets shown
# to people in chat (e.g. "Say 'hey idiot' and then...").
WAKE_PHRASE = "hey idiot"

# "idiot" is phonetically close enough to a few other short words/sounds
# that whisper's base model occasionally mishears it, especially over a
# noisy/quiet mic -- "hey Eddie", "hey idjit", even "hey 88" (whisper
# hearing "idiot" as a number). hotwords=WAKE_HOTWORDS below biases the
# transcription itself toward "idiot" in the first place; the alias list
# is the safety net for when it still guesses wrong.
WAKE_GREETING_WORDS = ("hey", "hi", "yo", "ok", "okay", "sup", "hello")
WAKE_TARGET_WORDS = ("idiot", "eddie", "idjit", "idiat", "88", "eighty eight")
WAKE_HOTWORDS = "idiot"

# How many of the most recent speakers to look at when checking for a
# "multiple different people tag-teaming him" pattern (see
# build_speaker_awareness_note below).
SPEAKER_AWARENESS_LOOKBACK = 3

# How often (seconds) the background watcher re-checks each speaker's
# rolling buffer for the wake phrase, and how much trailing audio it
# checks each time. Checking too often wastes CPU re-transcribing mostly
# the same audio; checking too rarely makes the wake word feel laggy.
WAKE_CHECK_INTERVAL_SECONDS = 1.0
WAKE_WINDOW_SECONDS = 3.0

# Below this energy level a buffer is treated as silence and skipped
# without even bothering to transcribe it (16-bit PCM sample scale).
# Raised from 300 -- that was low enough that background noise/room
# chatter kept counting as "still talking" and reset the capture's
# silence timer, making it listen far longer than anyone intended
# (one real capture ran 10s of audio over 24s of wall-clock time).
VOICE_MIN_RMS = 450

# Once the wake phrase fires, keep capturing that person's speech until
# either a silence gap this long passes (they finished talking) or the
# hard cap is hit (so one person can't monopolize him forever). Both
# tightened from 1.2s/15s: with the noisier RMS floor above, captures
# were dragging on way longer than any real follow-up question needs.
VOICE_SILENCE_GAP_SECONDS = 0.9
VOICE_MAX_COMMAND_SECONDS = 7

# Multi-turn conversations: once Idiot replies to someone, they get this
# many seconds to just keep talking -- no need to say "hey idiot" again --
# before the window closes and they're back to needing the wake phrase.
# Keeps a real back-and-forth from feeling like re-summoning him every line.
CONVERSATION_FOLLOWUP_SECONDS = 12

# How many prior (said, reply) turns of a live conversation get fed back
# to Claude as context, so replies read as a continuing exchange instead
# of Idiot forgetting what he just said two seconds ago.
CONVERSATION_HISTORY_TURNS = 6

# Barge-in: while Idiot is talking, if the person he's replying to starts
# talking loudly over him, cut his line short and start listening instead
# of finishing the whole reply into dead air. Only watches that one
# person (not the whole call) to cut down on false triggers from
# unrelated noise. Threshold is higher than VOICE_MIN_RMS on purpose --
# this should catch someone clearly talking over him, not a cough or his
# own TTS bleeding faintly back into their mic.
# Raised from 650/3 checks after a real false-trigger: it cut playback on
# what turned out to be a burst of noise, not speech (the "interruption"
# it captured afterward was 0.0s of actual audio -- basically silence).
# Needs clearer, more sustained audio before it decides it's being talked
# over, at the cost of being slightly less hair-trigger on a real one.
BARGE_IN_RMS = 900

# Skip this many seconds right as playback starts before watching for a
# barge-in, so the start of his own line (and any brief pop/click from
# the audio pipeline spinning up) can't immediately "interrupt" itself.
BARGE_IN_GRACE_SECONDS = 0.6
BARGE_IN_CHECK_INTERVAL_SECONDS = 0.15

# Require this many consecutive loud checks (~BARGE_IN_CHECK_INTERVAL_SECONDS
# apart) before treating it as a real interruption instead of a blip.
BARGE_IN_STREAK_CHECKS = 5

# Unprompted join/leave commentary: when someone joins or leaves a call
# he's in, he *sometimes* reacts out loud on his own, nobody has to say
# anything to him. Deliberately not every single time -- constant
# commentary on every join/leave would get old fast and stop feeling like
# a reaction. A short cooldown keeps a burst of people joining/leaving at
# once (e.g. right when the call starts) from triggering several of these
# back to back.
VOICE_EVENT_COMMENT_CHANCE = float(os.environ.get("VOICE_EVENT_COMMENT_CHANCE", "0.35"))
VOICE_EVENT_COMMENT_COOLDOWN_SECONDS = 20

# Text-channel spillover: while he's in a call, he's also still watching
# that call's text channel, and sometimes reacts out loud in the call to
# a message nobody actually said to him. Lower chance than join/leave --
# a busy text channel posts way more often than people join/leave a call,
# so this needs to stay rarer to avoid becoming the dominant thing he
# does. Longer cooldown for the same reason.
TEXT_SPILLOVER_CHANCE = float(os.environ.get("TEXT_SPILLOVER_CHANCE", "0.1"))
TEXT_SPILLOVER_COOLDOWN_SECONDS = 45

# Edge TTS: free, no API key, natural-sounding voices. Needs internet per
# line spoken (it's a request to Microsoft's service each time), unlike
# the fully-local Whisper transcription above. See
# https://github.com/rany2/edge-tts#voice for the full voice list if you
# want a different one.
EDGE_TTS_VOICE = os.environ.get("EDGE_TTS_VOICE", "en-US-GuyNeural")
