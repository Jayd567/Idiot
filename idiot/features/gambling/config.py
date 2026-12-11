"""Bet limits and the payout tables that define each game's house edge.
All overridable via env var except the payout tables themselves (those
are structural, not simple numbers -- retune SLOTS_SYMBOLS directly in
this file if you ever want different odds, and re-verify the house edge
with a Monte Carlo check like the one used while building this, since a
badly tuned table can flip from a house edge into free money).
"""
import os


def _int_env(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)))


def _float_env(name: str, default: float) -> float:
    return float(os.environ.get(name, str(default)))


# Same bet-size cap applies to every game in this package -- not a
# cooldown, just a sanity rail so one single bet can't be an absurd
# fraction of the treasury.
MIN_BET = _int_env("GAMBLING_MIN_BET", 1)
MAX_BET = _int_env("GAMBLING_MAX_BET", 100_000)


# --- Coinflip: a deliberately fair 50/50 double-or-nothing. The coin
# itself is always a true random 50/50 -- the only thing tunable is the
# payout multiplier, since "rigging" the coin's actual result away from
# 50/50 while still calling it heads/tails would be deceptive rather
# than a house edge.
COINFLIP_PAYOUT_MULTIPLIER = _float_env("GAMBLING_COINFLIP_PAYOUT_MULTIPLIER", 2.0)


# --- Slots: three independent weighted reels. Three matching pays that
# symbol's "three_kind_payout" (a TOTAL RETURN multiplier -- "4" means
# you get 4x your bet back, not a 4x profit on top of it). Exactly two
# matching (any symbol) is a push at SLOTS_PAIR_PAYOUT. Everything else
# loses the bet. These weights/payouts were sized with a one-off Monte
# Carlo script (deleted after the run, matching this repo's usual
# test_*.py convention) to land around a ~10% house edge -- a real,
# typical-for-a-fun-bot slots edge, not left to chance.
SLOTS_SYMBOLS = {
    "🍒": {"weight": 35, "three_kind_payout": 4},
    "🍋": {"weight": 25, "three_kind_payout": 6},
    "🍇": {"weight": 20, "three_kind_payout": 9},
    "🔔": {"weight": 12, "three_kind_payout": 15},
    "💎": {"weight": 6, "three_kind_payout": 30},
    "7️⃣": {"weight": 2, "three_kind_payout": 75},
}
SLOTS_PAIR_PAYOUT = _float_env("GAMBLING_SLOTS_PAIR_PAYOUT", 1.0)


# --- Roulette: European single-zero wheel (37 pockets, 0-36). This is
# real, standard roulette math -- a straight number pays 35:1 (36x total
# return) and every even-money bet (red/black/even/odd) pays 1:1 (2x
# total return); the lone 0 belongs to neither color nor parity, which
# is exactly where roulette's real ~2.7% house edge comes from. Nothing
# here was hand-tuned, it's the actual rules.
ROULETTE_STRAIGHT_PAYOUT = _int_env("GAMBLING_ROULETTE_STRAIGHT_PAYOUT", 35)
ROULETTE_EVEN_MONEY_PAYOUT = _int_env("GAMBLING_ROULETTE_EVEN_MONEY_PAYOUT", 1)


# --- Blackjack: standard rules, single 52-card deck per hand, dealer
# stands on 17 (hard or soft), natural blackjack pays 3:2. No splits, no
# insurance, no surrender -- Double Down is the one extra option beyond
# plain Hit/Stand. The house edge here isn't a tunable number, it falls
# out of the real rules (the dealer acting last is what favors the
# house) -- what matters is implementing the rules correctly, not hitting
# a target percentage.
BLACKJACK_BLACKJACK_PAYOUT_MULTIPLIER = _float_env("GAMBLING_BLACKJACK_PAYOUT_MULTIPLIER", 1.5)
BLACKJACK_DEALER_STAND_ON = _int_env("GAMBLING_BLACKJACK_DEALER_STAND_ON", 17)
BLACKJACK_VIEW_TIMEOUT_SECONDS = _int_env("GAMBLING_BLACKJACK_TIMEOUT_SECONDS", 3 * 60)


# --- Scratch card: a hidden 3x3 grid, pick exactly 3 cells, match all
# three to win. Every cell is an independent weighted draw (same idea as
# a slot reel) -- since all 9 cells come from the same distribution,
# WHICH three you pick never matters, only what they turn out to be.
# "payout" is a TOTAL RETURN multiplier, same convention as
# SLOTS_SYMBOLS -- landing on a 5 means you get 5x your ticket price
# back, not a 5x profit on top of it. No partial-match payout at all
# (unlike slots' any-pair push) -- per the feature's own pitch, 3
# matching wins, anything else just loses the ticket. Weights/payouts
# were sized with a one-off Monte Carlo script (deleted after the run,
# same convention as this file's own SLOTS_SYMBOLS) to land around a
# ~14-15% house edge -- a bit steeper than slots since this is the
# jackpot-chasing game of the two, with a roughly 1-in-30,000 shot at
# the top prize.
SCRATCH_SYMBOLS = {
    "🪙": {"weight": 40, "payout": 5},
    "💵": {"weight": 25, "payout": 12},
    "💎": {"weight": 15, "payout": 29},
    "👑": {"weight": 10, "payout": 73},
    "🎰": {"weight": 3, "payout": 365},
}
SCRATCH_HIDDEN_EMOJI = "❓"
SCRATCH_PICKS_REQUIRED = 3
SCRATCH_VIEW_TIMEOUT_SECONDS = _int_env("GAMBLING_SCRATCH_TIMEOUT_SECONDS", 2 * 60)


# --- Horse racing: the one multiplayer game in this package -- one horse
# per bettor, "however many people, with a max" (see HORSE_RACE_MAX_HORSES).
# Everyone stakes the SAME fixed bet the host set when opening the lobby
# (not a variable per-player amount -- keeps the payout math simple: pot
# = bet x number of riders). Unlike the singleplayer games above, this
# ISN'T resolved through wagering.pay_winnings' usual house-edge-free
# design -- the house edge here is a real, explicit pari-mutuel-style
# rake (HORSE_RACE_RAKE_FRACTION) taken off the top of the pot before the
# winner is paid, same idea as a real track's takeout. Nothing needs to
# separately account for the raked coins: every entrant's bet already
# sank to the treasury via wagering.place_bet, and paying the winner only
# the NET pot (not the full pot) through wagering.pay_winnings leaves the
# difference sitting in the treasury automatically.
HORSE_RACE_MIN_HORSES = _int_env("GAMBLING_HORSE_RACE_MIN_HORSES", 2)
HORSE_RACE_MAX_HORSES = _int_env("GAMBLING_HORSE_RACE_MAX_HORSES", 8)
HORSE_RACE_LOBBY_SECONDS = _int_env("GAMBLING_HORSE_RACE_LOBBY_SECONDS", 45)
HORSE_RACE_TRACK_LENGTH = _int_env("GAMBLING_HORSE_RACE_TRACK_LENGTH", 24)
HORSE_RACE_TICK_SECONDS = _float_env("GAMBLING_HORSE_RACE_TICK_SECONDS", 1.5)
HORSE_RACE_RAKE_FRACTION = _float_env("GAMBLING_HORSE_RACE_RAKE_FRACTION", 0.15)

# Flavor only -- purely cosmetic horse names, randomly (and uniquely per
# race) assigned to each entrant. Needs to comfortably outnumber
# HORSE_RACE_MAX_HORSES so a race never has to repeat one.
HORSE_NAME_POOL = [
    "Hoofhearted", "Sir Trots-a-Lot", "Speedy Gonzalez", "Neigh Sayer",
    "Furlong Johnson", "Trotsky", "Mane Event", "Stable Genius",
    "Bolt Runnings", "Clip Clopper", "Dark Horse", "Seabiscuit Jr.",
    "Hay There", "Foal Play", "Withers Ashby", "Gallop Poll",
    "Prancer Prime", "Whinny the Pooh", "Saddle Sore", "Colt 45",
]
