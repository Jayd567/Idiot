"""Every tunable number for the meme coin market, all overridable via env
vars -- same convention as crypto/config.py. The prefix/suffix name lists
are structural (retune directly in this file, not via env), same
reasoning as crypto/config.py's CRYPTO_COINS.
"""
import math
import os


def _int_env(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)))


def _float_env(name: str, default: float) -> float:
    return float(os.environ.get(name, str(default)))


# --- Name generator -------------------------------------------------------

MEME_PREFIXES = [
    "Ron", "Big", "Sad", "Moon", "Based", "Giga", "Mega", "Diamond", "Ape",
    "Chad", "Degen", "Turbo", "Lil", "Cosmic", "Feral", "Unc", "Goblin", "Vibe",
]
MEME_SUFFIXES = [
    "Thought", "Coin", "Doge", "Frog", "Chad", "Moon", "Bro", "Inu", "Wojak",
    "Pepe", "Stonk", "Chungus", "Rug", "Yolo", "Zoomer", "Nugget", "Guy", "Energy",
]

# --- Roster / lifecycle -----------------------------------------------------

ROSTER_SIZE = _int_env("MEME_ROSTER_SIZE", 5)
LAUNCHPAD_DURATION_SECONDS = _int_env("MEME_LAUNCHPAD_DURATION_SECONDS", 60 * 60)
LAUNCHPAD_DISCOUNT_PRICE = _float_env("MEME_LAUNCHPAD_DISCOUNT_PRICE", 0.20)
MONTHLY_RESET_INTERVAL_SECONDS = _int_env("MEME_MONTHLY_RESET_INTERVAL_SECONDS", 30 * 24 * 60 * 60)

# Rolled per new coin, uniformly within these ranges -- much wider than
# crypto/config.py's fixed 0.03-0.15 range, since meme coins are supposed
# to be unhinged.
MEME_START_PRICE_MIN = _float_env("MEME_START_PRICE_MIN", 0.50)
MEME_START_PRICE_MAX = _float_env("MEME_START_PRICE_MAX", 100.0)
MEME_SUPPLY_MIN = _int_env("MEME_SUPPLY_MIN", 100_000)
MEME_SUPPLY_MAX = _int_env("MEME_SUPPLY_MAX", 10_000_000)
MEME_VOLATILITY_MIN = _float_env("MEME_VOLATILITY_MIN", 0.25)
MEME_VOLATILITY_MAX = _float_env("MEME_VOLATILITY_MAX", 0.60)

HONEYPOT_CHANCE = _float_env("MEME_HONEYPOT_CHANCE", 0.03)

# --- Price ticking -----------------------------------------------------

PRICE_TICK_INTERVAL_SECONDS = _int_env("MEME_PRICE_TICK_INTERVAL_SECONDS", 90)
PRICE_FLOOR = _float_env("MEME_PRICE_FLOOR", 0.01)

# --- Per-tick risk mechanics (checked once per live coin per tick) ------

RUG_PULL_CHANCE = _float_env("MEME_RUG_PULL_CHANCE", 0.005)
PUMP_DUMP_CHANCE = _float_env("MEME_PUMP_DUMP_CHANCE", 0.003)
PUMP_MULTIPLIER_MIN = _float_env("MEME_PUMP_MULTIPLIER_MIN", 1.5)
PUMP_MULTIPLIER_MAX = _float_env("MEME_PUMP_MULTIPLIER_MAX", 3.0)
WASH_TRADING_CHANCE = _float_env("MEME_WASH_TRADING_CHANCE", 0.05)
WASH_TRADING_BIAS = _float_env("MEME_WASH_TRADING_BIAS", 0.15)  # extra one-directional shock magnitude

# --- Supply and demand (see economy/price_impact.py) ---------------------

# Coins of trading it takes to move a price by a factor of e.
MARKET_DEPTH = _int_env("MEME_MARKET_DEPTH", 250_000)
PRESSURE_HALF_LIFE_SECONDS = _int_env("MEME_PRESSURE_HALF_LIFE_SECONDS", 30 * 60)
# How far one player can push one coin per hour: 3 = triple it (or back down).
HOURLY_IMPACT_LIMIT = math.log(_float_env("MEME_HOURLY_IMPACT_LIMIT", 3.0))

# --- Slippage / priority gas ---------------------------------------------

SLIPPAGE_THRESHOLD = _float_env("MEME_SLIPPAGE_THRESHOLD", 0.20)
SLIPPAGE_MIN_FEE_PCT = _float_env("MEME_SLIPPAGE_MIN_FEE_PCT", 0.01)
SLIPPAGE_MAX_FEE_PCT = _float_env("MEME_SLIPPAGE_MAX_FEE_PCT", 0.10)
# A move this many points past the threshold maxes out the fee at
# SLIPPAGE_MAX_FEE_PCT -- e.g. threshold 0.20 + 0.30 = a 50%+ move tick
# always charges the max fee.
SLIPPAGE_FEE_SCALE_RANGE = _float_env("MEME_SLIPPAGE_FEE_SCALE_RANGE", 0.30)

PRIORITY_GAS_FEE_PCT = _float_env("MEME_PRIORITY_GAS_FEE_PCT", 0.05)
PRIORITY_GAS_FAILURE_CHANCE = _float_env("MEME_PRIORITY_GAS_FAILURE_CHANCE", 0.30)
NETWORK_CONGESTION_MESSAGE = (
    "Network congestion is extreme. Your transaction failed. Priority Gas "
    "can reduce failure risk during high-volatility periods."
)

# --- Index -----------------------------------------------------------------

INDEX_SYMBOL = "MP500"
INDEX_NAME = "M&P 500"

# --- Trade limits (same "sanity rail on one trade" role as crypto's) -----

MIN_TRADE_COINS = _int_env("MEME_MIN_TRADE_COINS", 1)
MAX_TRADE_COINS = _int_env("MEME_MAX_TRADE_COINS", 500_000)
