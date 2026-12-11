"""Tunables for the button/embed mini-games. Reward amounts pay out
through the same treasury/quota/tax machinery /work uses (see
economy/payout.py) -- these are just each game's own base reward and
cooldown, scaled by economy's dynamic economy scalar at payout time
like everything else that earns coins.
"""
import os


def _int_env(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)))


def _float_env(name: str, default: float) -> float:
    return float(os.environ.get(name, str(default)))


# --- Minesweeper -----------------------------------------------------------

MINESWEEPER_COOLDOWN_SECONDS = _int_env("GAMES_MINESWEEPER_COOLDOWN_SECONDS", 20 * 60)
MINESWEEPER_VIEW_TIMEOUT_SECONDS = _int_env("GAMES_MINESWEEPER_TIMEOUT_SECONDS", 5 * 60)

# 5 wide x 4 tall = 20 cells, leaving one full row of the 5-rows-of-5
# Discord gives a message for the flag-mode/give-up controls.
MINESWEEPER_GRID_WIDTH = 5
MINESWEEPER_GRID_HEIGHT = 4

MINESWEEPER_DIFFICULTIES = {
    "easy": {"mines": 3, "reward": _int_env("GAMES_MINESWEEPER_EASY_REWARD", 40)},
    "medium": {"mines": 4, "reward": _int_env("GAMES_MINESWEEPER_MEDIUM_REWARD", 70)},
    "hard": {"mines": 5, "reward": _int_env("GAMES_MINESWEEPER_HARD_REWARD", 120)},
}


# --- Sokoban -----------------------------------------------------------

SOKOBAN_COOLDOWN_SECONDS = _int_env("GAMES_SOKOBAN_COOLDOWN_SECONDS", 20 * 60)
SOKOBAN_VIEW_TIMEOUT_SECONDS = _int_env("GAMES_SOKOBAN_TIMEOUT_SECONDS", 10 * 60)

# Reward per level index (0-based, easiest first) -- later levels pay
# more since they take more moves/thought. Index clamps to the last
# entry if there are ever more levels than reward entries.
SOKOBAN_LEVEL_REWARDS = [
    _int_env("GAMES_SOKOBAN_REWARD_LEVEL_1", 30),
    _int_env("GAMES_SOKOBAN_REWARD_LEVEL_2", 50),
    _int_env("GAMES_SOKOBAN_REWARD_LEVEL_3", 80),
    _int_env("GAMES_SOKOBAN_REWARD_LEVEL_4", 130),
]


# --- Memory Match --------------------------------------------------------

MEMORY_COOLDOWN_SECONDS = _int_env("GAMES_MEMORY_COOLDOWN_SECONDS", 20 * 60)
MEMORY_VIEW_TIMEOUT_SECONDS = _int_env("GAMES_MEMORY_TIMEOUT_SECONDS", 5 * 60)

# 4x4 grid = 8 pairs. A pool bigger than 8 symbols means two different
# playthroughs won't always use the same 8 -- picked fresh each game.
MEMORY_GRID_WIDTH = 4
MEMORY_GRID_HEIGHT = 4
MEMORY_SYMBOL_POOL = ["🍎", "🍌", "🍇", "🍉", "🍒", "🍋", "🥝", "🍑", "🍍", "🥥", "🍈", "🍐"]

# Perfect play on an 8-pair board takes at minimum 8 attempts (one per
# pair, in theory) -- reward starts at the base and steps down for every
# attempt beyond a generous par, floored so a long grind still earns
# something.
MEMORY_BASE_REWARD = _int_env("GAMES_MEMORY_BASE_REWARD", 90)
MEMORY_PAR_ATTEMPTS = _int_env("GAMES_MEMORY_PAR_ATTEMPTS", 10)
MEMORY_PENALTY_PER_EXTRA_ATTEMPT = _int_env("GAMES_MEMORY_PENALTY_PER_EXTRA_ATTEMPT", 6)
MEMORY_MIN_REWARD = _int_env("GAMES_MEMORY_MIN_REWARD", 20)


# --- Trivia --------------------------------------------------------------

TRIVIA_COOLDOWN_SECONDS = _int_env("GAMES_TRIVIA_COOLDOWN_SECONDS", 10 * 60)
TRIVIA_VIEW_TIMEOUT_SECONDS = _int_env("GAMES_TRIVIA_TIMEOUT_SECONDS", 30)

# Reward by each question's own difficulty tag -- see trivia.py's
# TRIVIA_QUESTIONS for the question bank itself (structural content, not
# a simple tunable number, so it lives in code rather than env vars).
TRIVIA_REWARD_BY_DIFFICULTY = {
    "easy": _int_env("GAMES_TRIVIA_EASY_REWARD", 25),
    "medium": _int_env("GAMES_TRIVIA_MEDIUM_REWARD", 45),
    "hard": _int_env("GAMES_TRIVIA_HARD_REWARD", 70),
}


# --- Simon Says ------------------------------------------------------------

SIMON_COOLDOWN_SECONDS = _int_env("GAMES_SIMON_COOLDOWN_SECONDS", 20 * 60)

SIMON_START_LENGTH = _int_env("GAMES_SIMON_START_LENGTH", 3)
SIMON_MAX_LENGTH = _int_env("GAMES_SIMON_MAX_LENGTH", 10)
SIMON_FLASH_SECONDS = _float_env("GAMES_SIMON_FLASH_SECONDS", 0.8)
SIMON_REWARD_PER_ROUND = _int_env("GAMES_SIMON_REWARD_PER_ROUND", 12)
# A small bonus on top of the per-round total for surviving every round
# up to SIMON_MAX_LENGTH, rather than being caught out early.
SIMON_PERFECT_BONUS = _int_env("GAMES_SIMON_PERFECT_BONUS", 50)

SIMON_COLORS = ["🟥", "🟦", "🟩", "🟨"]


# --- Wordle ----------------------------------------------------------------

WORDLE_COOLDOWN_SECONDS = _int_env("GAMES_WORDLE_COOLDOWN_SECONDS", 30 * 60)
WORDLE_MAX_GUESSES = 6

# Reward by number of guesses actually used to win (1-indexed) -- the
# word list itself lives in wordle.py (structural content). Winning on
# guess 6 still pays WORDLE_MIN_WIN_REWARD; losing (never guessing it)
# pays nothing.
WORDLE_REWARD_BY_GUESS_COUNT = {
    1: _int_env("GAMES_WORDLE_REWARD_GUESS_1", 200),
    2: _int_env("GAMES_WORDLE_REWARD_GUESS_2", 140),
    3: _int_env("GAMES_WORDLE_REWARD_GUESS_3", 100),
    4: _int_env("GAMES_WORDLE_REWARD_GUESS_4", 70),
    5: _int_env("GAMES_WORDLE_REWARD_GUESS_5", 50),
    6: _int_env("GAMES_WORDLE_REWARD_GUESS_6", 35),
}
