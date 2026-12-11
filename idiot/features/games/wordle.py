"""Pure logic for Wordle -- guess a 5-letter secret word in 6 tries, with
green/yellow/black per-letter feedback. No discord.py, no Redis; views.py
wires this into a WordleView with a Modal for guess input.
"""
import random

from .config import WORDLE_MAX_GUESSES

# Structural content (the word list itself) -- lives here, not config.py.
WORDLE_WORDS = [
    "ABOUT", "ABOVE", "ACTOR", "ADMIT", "ADOPT", "AFTER", "AGAIN", "AGENT",
    "ALARM", "ALIEN", "ALIVE", "ALLOW", "ALONE", "ALONG", "ANGEL", "ANGER",
    "ANGRY", "APPLE", "APPLY", "ARENA", "ARGUE", "ARISE", "ARMOR", "ARROW",
    "ASIDE", "ASSET", "AUDIO", "AWARD", "AWAKE", "BADGE", "BAKER", "BEACH",
    "BEGIN", "BLACK", "BLADE", "BLAME", "BLANK", "BLAST", "BLEND", "BLIND",
    "BLOCK", "BLOOD", "BOARD", "BOAST", "BONUS", "BOOST", "BRAIN", "BRAVE",
    "BREAD", "BREAK", "BRICK", "BRIEF", "BRING", "BROAD", "BROWN", "BRUSH",
    "BUILD", "BUYER", "CABIN", "CANDY", "CARGO", "CARRY", "CATCH", "CAUSE",
    "CHAIN", "CHAIR", "CHALK", "CHARM", "CHART", "CHASE", "CHEAP", "CHECK",
    "CHESS", "CHEST", "CHIEF", "CHILD", "CLAIM", "CLASS", "CLEAN", "CLEAR",
    "CLICK", "CLIFF", "CLIMB", "CLOCK", "CLOSE", "CLOUD", "COACH", "COAST",
    "CRANE", "CRASH", "CRAZY", "CREAM", "CRIME", "CROSS", "CROWD", "CROWN",
    "DAILY", "DANCE", "DEPTH", "DOUBT", "DOUGH", "DRAFT", "DRAMA", "DREAM",
    "DRESS", "DRINK", "DRIVE", "EAGER", "EARLY", "EARTH", "EIGHT", "ELDER",
    "EMPTY", "ENJOY", "ENTER", "ENTRY", "EQUAL", "ERROR", "EVENT", "EVERY",
    "EXACT", "EXIST", "EXTRA", "FAITH", "FALSE", "FAULT", "FIBER", "FIELD",
    "FIFTH", "FIGHT", "FINAL", "FIRST", "FLAME", "FLASH", "FLEET", "FLOOR",
    "FOCUS", "FORCE", "FORTH", "FRAME", "FRESH", "FRONT", "FROST", "FRUIT",
    "GHOST", "GIANT", "GLASS", "GLOBE", "GLORY", "GRACE", "GRADE", "GRAIN",
    "GRAND", "GRANT", "GRAPE", "GRASS", "GREAT", "GREEN", "GRIEF", "GRILL",
    "GROUP", "GROWN", "GUARD", "GUESS", "GUEST", "GUIDE", "HAPPY", "HEART",
    "HEAVY", "HONEY", "HORSE", "HOTEL", "HOUSE", "HUMAN", "IMAGE", "INDEX",
    "INNER", "INPUT", "ISSUE", "IVORY", "JOINT", "JUDGE", "JUICE", "KNIFE",
    "KNOCK", "KNOWN", "LABEL", "LARGE", "LASER", "LAUGH", "LAYER", "LEARN",
    "LEAST", "LEAVE", "LEMON", "LEVEL", "LIGHT", "LIMIT", "LOGIC", "LOOSE",
    "LOWER", "LUCKY", "LUNCH", "MAGIC", "MAJOR", "MAKER", "MARCH", "MATCH",
    "MAYOR", "MEDIA", "METAL", "MIGHT", "MINOR", "MODEL", "MONEY", "MONTH",
    "MOTOR", "MOUNT", "MOUSE", "MOUTH", "MOVIE", "MUSIC", "NERVE", "NEVER",
    "NIGHT", "NOISE", "NORTH", "NOVEL", "NURSE", "OCEAN", "OFFER", "OFTEN",
    "ORDER", "OTHER", "OUTER", "OWNER", "PANEL", "PAPER", "PARTY", "PEACE",
    "PANIC", "PHASE", "PHONE", "PHOTO", "PIANO", "PIECE", "PILOT", "PITCH",
    "PLACE", "PLAIN", "PLANE", "PLANT", "PLATE", "POINT", "POUND", "POWER",
    "PRESS", "PRICE", "PRIDE", "PRIME", "PRINT", "PRIOR", "PRIZE", "PROOF",
    "PROUD", "PROVE", "QUEEN", "QUICK", "QUIET", "QUITE", "RADIO", "RAISE",
    "RANGE", "RAPID", "RATIO", "REACH", "READY", "REALM", "REBEL", "REFER",
    "RELAX", "REPLY", "RIGHT", "RIVAL", "RIVER", "ROBOT", "ROUND", "ROUTE",
    "ROYAL", "RURAL", "SCALE", "SCENE", "SCOPE", "SCORE", "SENSE", "SERVE",
    "SEVEN", "SHADE", "SHAKE", "SHALL", "SHAPE", "SHARE", "SHARP", "SHEET",
    "SHELF", "SHELL", "SHIFT", "SHINE", "SHIRT", "SHOCK", "SHOOT", "SHORT",
    "SHOWN", "SIGHT", "SILLY", "SINCE", "SIXTH", "SIXTY", "SKILL", "SLEEP",
    "SLIDE", "SMALL", "SMART", "SMILE", "SMOKE", "SOLAR", "SOLID", "SOLVE",
    "SORRY", "SOUND", "SOUTH", "SPACE", "SPARE", "SPEAK", "SPEED", "SPEND",
    "SPLIT", "SPORT", "STAFF", "STAGE", "STAKE", "STAND", "START", "STATE",
    "STEAM", "STEEL", "STICK", "STOCK", "STONE", "STORE", "STORM", "STORY",
    "STRIP", "STUCK", "STUDY", "STUFF", "STYLE", "SUGAR", "SUITE", "SUPER",
    "SWEET", "TABLE", "TASTE", "TEACH", "THANK", "THEME", "THICK", "THING",
    "THINK", "THIRD", "THOSE", "THREE", "THROW", "TIGHT", "TIMES", "TIRED",
    "TITLE", "TODAY", "TOPIC", "TOTAL", "TOUCH", "TOWER", "TRACK", "TRADE",
    "TRAIN", "TREAT", "TREND", "TRIAL", "TRIBE", "TRICK", "TRUCK", "TRULY",
    "TRUST", "TRUTH", "TWICE", "UNDER", "UNION", "UNITY", "UNTIL", "UPPER",
    "URBAN", "USAGE", "USUAL", "VALID", "VALUE", "VIDEO", "VISIT", "VITAL",
    "VOICE", "WASTE", "WATCH", "WATER", "WHEEL", "WHERE", "WHICH", "WHILE",
    "WHITE", "WHOLE", "WOMAN", "WORLD", "WORRY", "WORSE", "WORTH", "WOULD",
    "WOUND", "WRITE", "WRONG", "YIELD", "YOUNG", "YOUTH",
]


def pick_word() -> str:
    return random.choice(WORDLE_WORDS)


def evaluate(secret: str, guess: str) -> list[str]:
    """Returns a list of 5 feedback tags, one per letter of `guess`, each
    "green" (right letter, right spot), "yellow" (right letter, wrong
    spot), or "black" (not in the word, or already accounted for -- see
    the two-pass note below).

    Two-pass algorithm so duplicate letters are handled the way real
    Wordle does: e.g. secret="APPLE", guess="PAPER" -- the first P in
    guess (index 1) doesn't match secret[1]="P"... wait it does; the
    point is a letter that appears once in the secret can only ever
    match ONE letter in the guess as yellow, never two, which a naive
    single-pass `letter in secret` check would get wrong.
    """
    secret = secret.upper()
    guess = guess.upper()
    result = ["black"] * len(guess)
    remaining = list(secret)

    # Pass 1: greens first, consuming their letter from the remaining pool.
    for i, letter in enumerate(guess):
        if i < len(secret) and letter == secret[i]:
            result[i] = "green"
            remaining[i] = None

    # Pass 2: yellows, only consuming from what greens didn't already claim.
    for i, letter in enumerate(guess):
        if result[i] == "green":
            continue
        if letter in remaining:
            result[i] = "yellow"
            remaining[remaining.index(letter)] = None

    return result


def is_win(feedback: list[str]) -> bool:
    return all(tag == "green" for tag in feedback)
