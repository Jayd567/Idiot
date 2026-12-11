"""Coin definitions and trade limits. The coins themselves (name,
starting price, fictional circulating supply, volatility) are structural
-- like gambling/config.py's SLOTS_SYMBOLS, retune CRYPTO_COINS directly
in this file rather than via env vars, since these numbers define each
coin's whole personality, not a single tunable knob.
"""
import math
import os
from dataclasses import dataclass


def _int_env(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)))


def _float_env(name: str, default: float) -> float:
    return float(os.environ.get(name, str(default)))


@dataclass(frozen=True)
class CoinDefinition:
    name: str
    start_price: float
    # Fictional, fixed forever -- this package doesn't model minting or
    # burning, just price movement, so a coin's market cap only ever
    # moves because its price did (market_cap = price * supply).
    circulating_supply: int
    # Standard deviation of each price tick's percentage change (a
    # multiplicative random walk -- see prices.py's tick_prices()). Zero
    # mean on purpose: no coin is built to trend up or down on average,
    # same "don't rig the underlying odds" philosophy as gambling's
    # coinflip. Bigger volatility = more of a meme coin.
    volatility: float
    # How many coins of trading it takes to move the price by a factor of e
    # (see economy/price_impact.py). Lower = easier for players to pump.
    depth: int


# Five fake coins, deliberately spread across a "boring blue-chip" to
# "unhinged meme coin" volatility range so the market feels alive.
CRYPTO_COINS: dict[str, CoinDefinition] = {
    "IDIOTCOIN": CoinDefinition("IdiotCoin", start_price=10.00, circulating_supply=1_000_000, volatility=0.01, depth=1_200_000),
    "MORONCOIN": CoinDefinition("MoronCoin", start_price=2.00, circulating_supply=5_000_000, volatility=0.024, depth=400_000),
    "STONKCOIN": CoinDefinition("StonkCoin", start_price=50.00, circulating_supply=400_000, volatility=0.006, depth=2_500_000),
    "FAKECOIN": CoinDefinition("FakeCoin", start_price=1.00, circulating_supply=8_000_000, volatility=0.016, depth=500_000),
    "NEWBCOIN": CoinDefinition("NewbCoin", start_price=0.50, circulating_supply=4_000_000, volatility=0.03, depth=275_000),
}

# The synthetic index: not a coin (no price of its own to random-walk,
# no supply, and it never counts itself) -- its price is ALWAYS computed
# fresh from the five coins above, per prices.py's get_price():
#     S&P 500 Index Price = (sum of every coin's market cap) / INDEX_DIVISOR
# INDEX_DIVISOR is computed exactly once, at genesis, from the coins'
# starting market caps and INDEX_START_VALUE below, then stored in Redis
# forever -- same "compute once, never re-seed" pattern as
# economy/treasury.py's Day-One Split, so the divisor can't drift just
# because someone restarts the bot.
INDEX_SYMBOL = "SP500"
INDEX_NAME = "S&P 500"
INDEX_START_VALUE = _float_env("CRYPTO_INDEX_START_VALUE", 5000.0)

# How often the background loop moves every coin's price one tick.
PRICE_TICK_INTERVAL_SECONDS = _int_env("CRYPTO_PRICE_TICK_INTERVAL_SECONDS", 5 * 60)

# A player-made pump or crash loses half its effect every this many seconds.
PRESSURE_HALF_LIFE_SECONDS = _int_env("CRYPTO_PRESSURE_HALF_LIFE_SECONDS", 2 * 60 * 60)

# How far one player can push one coin per hour: 1.5 = up 50% (or back down).
HOURLY_IMPACT_LIMIT = math.log(_float_env("CRYPTO_HOURLY_IMPACT_LIMIT", 1.5))

# How many past prices /crypto graph remembers per coin -- one is added
# each tick and the oldest dropped. Keep it modest: the whole history has
# to fit in an embed image URL, which Discord caps at 2048 characters.
PRICE_HISTORY_LENGTH = 45

# A price can random-walk arbitrarily close to zero but never through it
# or negative -- floored here so a very unlucky coin doesn't divide by
# zero anywhere or go negative, it just becomes a very cheap penny stock.
PRICE_FLOOR = _float_env("CRYPTO_PRICE_FLOOR", 0.01)

# Same purpose as gambling's MIN_BET/MAX_BET -- not a cooldown, just a
# sanity rail on one single trade.
MIN_TRADE_COINS = _int_env("CRYPTO_MIN_TRADE_COINS", 1)
MAX_TRADE_COINS = _int_env("CRYPTO_MAX_TRADE_COINS", 500_000)
